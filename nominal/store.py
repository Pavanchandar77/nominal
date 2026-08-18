"""
The evidence store.  SQLite, one local file, no network.

This is the half of the loop that keeps the analysis honest.  A verification
run is a *prediction*; a build freezes that prediction; a measurement is
reality's answer; the residual is the difference; and enough residuals under
comparable conditions become an empirical correction.

Two disciplines are enforced here rather than left to the user:

FREEZING.  A measurement is paired against the prediction that was current
when the hardware was built, not against whatever the sheet says today.
Without that, editing the model after the fact silently rewrites history and
every residual becomes meaningless.  A build therefore stores a full snapshot
of its predictions along with the model, dataset and engine hashes that
produced them.

EVIDENCE.  A correction is applied only when the data supports one.  Three
measurements that happen to lean the same way are not a bias; they are three
measurements.  The store computes the standard error of the mean residual and
a t-based 95% confidence interval, and refuses to correct when that interval
contains zero, when the sample is too small, or when the conditions of the
history do not match the conditions being asked about.  Every refusal states
which test failed.

SCALE TYPE.  A residual is only meaningful as a percentage when the quantity
has a true zero.  Temperature in degC does not: predicting 75.9 degC and
measuring 78.2 degC is a 2.3 K error, not the 0.66% you get by dividing
absolute kelvin.  So every measurement stores both an absolute and a relative
residual, and calibration on an interval-scale quantity (anything declared in
an offset unit) works in absolute units and says so.
"""

import json
import math
import os
import sqlite3
import time

MIN_EVIDENCE = 5          # global correction needs at least this many pairs
MIN_CONDITIONAL = 4       # conditional correction needs at least this many
COND_REL_TOL = 0.15       # numeric conditions match within 15%

# Two-sided 95% critical values of Student's t by degrees of freedom.
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
       8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160,
       14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093,
       20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064, 25: 2.060,
       26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}


def t_crit(df):
    if df <= 0:
        return float("inf")
    if df in T95:
        return T95[df]
    return 1.960 if df > 120 else 2.000


SCHEMA = """
CREATE TABLE IF NOT EXISTS sheets(
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    source TEXT NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
    id INTEGER PRIMARY KEY,
    sheet_id INTEGER NOT NULL REFERENCES sheets(id),
    model_hash TEXT NOT NULL,
    dataset_hash TEXT NOT NULL,
    analysis_hash TEXT NOT NULL,
    seed INTEGER NOT NULL,
    engine TEXT NOT NULL,
    solver TEXT,
    revision TEXT,
    verdict TEXT NOT NULL,
    overall_yield REAL,
    n_pass INTEGER, n_fail INTEGER, n_unknown INTEGER,
    results_json TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS builds(
    id INTEGER PRIMARY KEY,
    sheet_id INTEGER NOT NULL REFERENCES sheets(id),
    run_id INTEGER REFERENCES runs(id),
    label TEXT NOT NULL,
    notes TEXT,
    revision TEXT,
    model_hash TEXT,
    dataset_hash TEXT,
    analysis_hash TEXT,
    engine TEXT,
    verdict TEXT,
    predictions_json TEXT,
    frozen INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL,
    UNIQUE(sheet_id, label)
);
CREATE TABLE IF NOT EXISTS measurements(
    id INTEGER PRIMARY KEY,
    sheet_id INTEGER NOT NULL REFERENCES sheets(id),
    build_id INTEGER REFERENCES builds(id),
    run_id INTEGER REFERENCES runs(id),
    symbol TEXT NOT NULL,
    value_si REAL NOT NULL,
    uncertainty_si REAL,
    residual_abs REAL,
    unit TEXT,
    display TEXT,
    instrument TEXT,
    cal_state TEXT,
    conditions TEXT,
    predicted_nominal REAL,
    predicted_lo REAL,
    predicted_hi REAL,
    residual REAL,
    within INTEGER,
    created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_sheet ON runs(sheet_id);
CREATE INDEX IF NOT EXISTS idx_builds_sheet ON builds(sheet_id);
CREATE INDEX IF NOT EXISTS idx_meas_sheet ON measurements(sheet_id, symbol);
"""

MIGRATIONS = {
    "runs": ["solver TEXT", "revision TEXT", "n_pass INTEGER",
             "n_fail INTEGER", "n_unknown INTEGER"],
    "builds": ["run_id INTEGER", "revision TEXT", "model_hash TEXT",
               "dataset_hash TEXT", "analysis_hash TEXT", "engine TEXT",
               "verdict TEXT", "predictions_json TEXT",
               "frozen INTEGER NOT NULL DEFAULT 0"],
    "measurements": ["uncertainty_si REAL", "cal_state TEXT",
                     "residual_abs REAL"],
}


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._migrate()
        self.db.commit()

    def close(self):
        """Close the underlying SQLite connection."""
        if self.db:
            self.db.close()
            self.db = None

    def _migrate(self):
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in
                    self.db.execute("PRAGMA table_info(%s)" % table)}
            for spec in cols:
                name = spec.split()[0]
                if name not in have:
                    try:
                        self.db.execute("ALTER TABLE %s ADD COLUMN %s"
                                        % (table, spec))
                    except sqlite3.OperationalError:
                        pass

    # ==================================================================
    # Sheets
    # ==================================================================
    def list_sheets(self):
        rows = self.db.execute(
            "SELECT s.id, s.name, s.updated,"
            " (SELECT COUNT(*) FROM runs r WHERE r.sheet_id=s.id) AS runs,"
            " (SELECT COUNT(*) FROM builds b WHERE b.sheet_id=s.id) AS builds,"
            " (SELECT COUNT(*) FROM measurements m WHERE m.sheet_id=s.id) AS meas,"
            " (SELECT verdict FROM runs r WHERE r.sheet_id=s.id"
            "  ORDER BY r.id DESC LIMIT 1) AS last_verdict"
            " FROM sheets s ORDER BY s.updated DESC").fetchall()
        return [dict(r) for r in rows]

    def get_sheet(self, sid):
        r = self.db.execute("SELECT * FROM sheets WHERE id=?", (sid,)).fetchone()
        return dict(r) if r else None

    def save_sheet(self, name, source, sid=None):
        t = now()
        if sid:
            self.db.execute(
                "UPDATE sheets SET name=?, source=?, updated=? WHERE id=?",
                (name, source, t, sid))
            self.db.commit()
            return sid
        row = self.db.execute("SELECT id FROM sheets WHERE name=?",
                              (name,)).fetchone()
        if row:
            self.db.execute("UPDATE sheets SET source=?, updated=? WHERE id=?",
                            (source, t, row["id"]))
            self.db.commit()
            return row["id"]
        cur = self.db.execute(
            "INSERT INTO sheets(name, source, created, updated) VALUES(?,?,?,?)",
            (name, source, t, t))
        self.db.commit()
        return cur.lastrowid

    def delete_sheet(self, sid):
        for tbl in ("measurements", "builds", "runs"):
            self.db.execute("DELETE FROM %s WHERE sheet_id=?" % tbl, (sid,))
        self.db.execute("DELETE FROM sheets WHERE id=?", (sid,))
        self.db.commit()

    # ==================================================================
    # Runs
    # ==================================================================
    def record_run(self, sheet_id, results):
        p = results["provenance"]
        c = results.get("counts") or {}
        cur = self.db.execute(
            "INSERT INTO runs(sheet_id, model_hash, dataset_hash, analysis_hash,"
            " seed, engine, solver, revision, verdict, overall_yield,"
            " n_pass, n_fail, n_unknown, results_json, created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sheet_id, p["model_hash"], p["dataset_hash"], p["analysis_hash"],
             p["seed"], p["engine"], p.get("solver"), p.get("revision"),
             results["verdict"], results.get("overall_yield"),
             c.get("pass"), c.get("fail"), c.get("unknown"),
             json.dumps(results), now()))
        self.db.commit()
        return cur.lastrowid

    def list_runs(self, sheet_id, limit=60):
        rows = self.db.execute(
            "SELECT id, verdict, overall_yield, model_hash, analysis_hash, seed,"
            " engine, solver, revision, n_pass, n_fail, n_unknown, created"
            " FROM runs WHERE sheet_id=? ORDER BY id DESC LIMIT ?",
            (sheet_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, run_id):
        r = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["results"] = json.loads(d.pop("results_json"))
        return d

    def latest_run(self, sheet_id):
        r = self.db.execute(
            "SELECT id FROM runs WHERE sheet_id=? ORDER BY id DESC LIMIT 1",
            (sheet_id,)).fetchone()
        return self.get_run(r["id"]) if r else None

    # ==================================================================
    # Builds - where a prediction stops being editable
    # ==================================================================
    def freeze_build(self, sheet_id, run_id, label, notes=None):
        """Freeze a run's predictions against a physical build.

        After this point the sheet may change freely; this build's residuals
        will still be computed against what the model actually said when the
        boards were ordered.
        """
        run = self.get_run(run_id)
        if not run or run["sheet_id"] != sheet_id:
            raise ValueError("run %s does not belong to this sheet" % run_id)
        from .engine import predictions_from_results
        res = run["results"]
        preds = predictions_from_results(res)
        p = res["provenance"]
        payload = json.dumps({
            "predictions": preds,
            "claims": [{"cid": c["cid"], "status": c["status"],
                        "src": c["src"], "margin": c["margin"],
                        "yield": c["yield"]} for c in res["claims"]],
            "overall_yield": res.get("overall_yield"),
            "frozen_at": now(),
        })
        existing = self.db.execute(
            "SELECT id FROM builds WHERE sheet_id=? AND label=?",
            (sheet_id, label)).fetchone()
        args = (run_id, notes, p.get("revision"), p["model_hash"],
                p["dataset_hash"], p["analysis_hash"], p["engine"],
                res["verdict"], payload, 1)
        if existing:
            self.db.execute(
                "UPDATE builds SET run_id=?, notes=?, revision=?, model_hash=?,"
                " dataset_hash=?, analysis_hash=?, engine=?, verdict=?,"
                " predictions_json=?, frozen=? WHERE id=?",
                args + (existing["id"],))
            self.db.commit()
            return existing["id"]
        cur = self.db.execute(
            "INSERT INTO builds(sheet_id, label, run_id, notes, revision,"
            " model_hash, dataset_hash, analysis_hash, engine, verdict,"
            " predictions_json, frozen, created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sheet_id, label) + args + (now(),))
        self.db.commit()
        return cur.lastrowid

    def get_build(self, build_id):
        r = self.db.execute("SELECT * FROM builds WHERE id=?",
                            (build_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["frozen_payload"] = json.loads(d.pop("predictions_json") or "{}")
        return d

    def get_or_create_build(self, sheet_id, label, notes=None):
        r = self.db.execute("SELECT id FROM builds WHERE sheet_id=? AND label=?",
                            (sheet_id, label)).fetchone()
        if r:
            return r["id"]
        cur = self.db.execute(
            "INSERT INTO builds(sheet_id, label, notes, frozen, created)"
            " VALUES(?,?,?,0,?)", (sheet_id, label, notes, now()))
        self.db.commit()
        return cur.lastrowid

    def list_builds(self, sheet_id):
        rows = self.db.execute(
            "SELECT b.id, b.label, b.notes, b.run_id, b.revision, b.verdict,"
            " b.model_hash, b.analysis_hash, b.engine, b.frozen, b.created,"
            " (SELECT COUNT(*) FROM measurements m WHERE m.build_id=b.id) AS meas,"
            " (SELECT COUNT(*) FROM measurements m WHERE m.build_id=b.id"
            "  AND m.within=0) AS outside"
            " FROM builds b WHERE b.sheet_id=? ORDER BY b.id DESC",
            (sheet_id,)).fetchall()
        return [dict(r) for r in rows]

    def build_predictions(self, build_id):
        b = self.get_build(build_id)
        if not b:
            return {}
        return {p["symbol"]: p
                for p in (b["frozen_payload"].get("predictions") or [])}

    # ==================================================================
    # Measurements
    # ==================================================================
    def record_measurement(self, sheet_id, build_id, symbol, value_si,
                           unit=None, display=None, uncertainty_si=None,
                           instrument=None, cal_state=None, conditions=None):
        """Pair a measurement with the *frozen* prediction of its build."""
        pred = self.build_predictions(build_id).get(symbol) if build_id else None
        build = self.get_build(build_id) if build_id else None
        run_id = build["run_id"] if build else None
        pred_n = pred_lo = pred_hi = residual = residual_abs = None
        within = None
        if pred:
            pred_n = pred.get("nominal")
            pred_lo, pred_hi = pred.get("wc_lo"), pred.get("wc_hi")
            if pred_n is not None:
                residual_abs = value_si - pred_n
                if pred_n and not is_interval_scale(pred.get("unit")):
                    residual = residual_abs / abs(pred_n)
            if pred_lo is not None and pred_hi is not None:
                within = 1 if (pred_lo <= value_si <= pred_hi) else 0
        cur = self.db.execute(
            "INSERT INTO measurements(sheet_id, build_id, run_id, symbol,"
            " value_si, uncertainty_si, unit, display, instrument, cal_state,"
            " conditions, predicted_nominal, predicted_lo, predicted_hi,"
            " residual, residual_abs, within, created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sheet_id, build_id, run_id, symbol, value_si, uncertainty_si,
             unit, display, instrument, cal_state,
             json.dumps(conditions or {}), pred_n, pred_lo, pred_hi,
             residual, residual_abs, within, now()))
        self.db.commit()
        return cur.lastrowid

    def list_measurements(self, sheet_id, symbol=None, build_id=None):
        q = ("SELECT m.*, b.label AS build_label, b.revision AS build_revision,"
             " b.model_hash AS build_model_hash"
             " FROM measurements m LEFT JOIN builds b ON b.id=m.build_id"
             " WHERE m.sheet_id=?")
        args = [sheet_id]
        if symbol:
            q += " AND m.symbol=?"
            args.append(symbol)
        if build_id:
            q += " AND m.build_id=?"
            args.append(build_id)
        q += " ORDER BY m.id DESC"
        out = []
        for r in self.db.execute(q, args).fetchall():
            d = dict(r)
            d["conditions"] = json.loads(d.get("conditions") or "{}")
            out.append(d)
        return out

    def delete_measurement(self, mid):
        self.db.execute("DELETE FROM measurements WHERE id=?", (mid,))
        self.db.commit()

    # ==================================================================
    # Calibration - the empirical correction layer
    # ==================================================================
    def calibration(self, sheet_id, symbol, conditions=None):
        """Residual statistics for one symbol, with an explicit verdict on
        whether the evidence supports applying a correction at all."""
        all_ms = self.list_measurements(sheet_id, symbol)
        mode = "relative"
        for m in all_ms:
            if m["residual"] is None and m["residual_abs"] is not None:
                mode = "absolute"
                break
        key = "residual" if mode == "relative" else "residual_abs"
        delta_unit = _delta_unit(all_ms)
        ms = [m for m in all_ms if m[key] is not None]
        base = _stats([m[key] for m in ms])
        out = {
            "symbol": symbol, "n": len(ms), "mode": mode,
            "coverage": _coverage(ms),
            "history": ms,
            "global": base,
            "conditional": None,
            "applicable": False,
            "verdict": "no_data",
            "reason": "no paired measurements yet",
            "delta_unit": None,
            "requirements": {"min_global": MIN_EVIDENCE,
                             "min_conditional": MIN_CONDITIONAL,
                             "cond_rel_tol": COND_REL_TOL},
        }
        out["delta_unit"] = delta_unit
        if not ms:
            return out

        if conditions:
            matched = [m for m in ms
                       if _conditions_match(m["conditions"], conditions)]
            if matched:
                out["conditional"] = dict(
                    _stats([m[key] for m in matched]),
                    n=len(matched), conditions=conditions,
                    coverage=_coverage(matched))

        chosen, scope, need = None, None, None
        if out["conditional"] and out["conditional"]["n"] >= MIN_CONDITIONAL:
            chosen, scope, need = out["conditional"], "conditional", MIN_CONDITIONAL
        elif base["n"] >= MIN_EVIDENCE:
            chosen, scope, need = base, "global", MIN_EVIDENCE

        if chosen is None:
            have = (out["conditional"]["n"] if out["conditional"] else base["n"])
            out["verdict"] = "insufficient_evidence"
            out["reason"] = (
                "only %d paired measurement%s; a correction needs %d comparable "
                "ones (%d matching the stated conditions). Until then the model "
                "stands on its own."
                % (have, "" if have == 1 else "s", MIN_EVIDENCE, MIN_CONDITIONAL))
            return out

        out["scope"] = scope
        if chosen["ci_lo"] is None:
            out["verdict"] = "insufficient_evidence"
            out["reason"] = "not enough spread information to bound the bias"
            return out
        fmt = ((lambda v: "%+.2f%%" % (100 * v)) if mode == "relative"
               else (lambda v: _fmt_delta(v, delta_unit)))
        if chosen["ci_lo"] <= 0.0 <= chosen["ci_hi"]:
            out["verdict"] = "not_significant"
            out["reason"] = (
                "mean residual %s but the 95%% confidence interval [%s, %s] "
                "contains zero over n=%d. The model is not measurably biased - "
                "correcting it would be fitting noise."
                % (fmt(chosen["mean"]), fmt(chosen["ci_lo"]),
                   fmt(chosen["ci_hi"]), chosen["n"]))
            return out

        out["applicable"] = True
        out["verdict"] = "applicable"
        out["reason"] = (
            "%s bias of %s is significant at 95%% confidence [%s, %s] over "
            "n=%d (%s scale)"
            % (scope, fmt(chosen["mean"]), fmt(chosen["ci_lo"]),
               fmt(chosen["ci_hi"]), chosen["n"], mode))
        out["applied"] = dict(chosen, scope=scope)
        return out

    def calibrated_prediction(self, sheet_id, symbol, conditions=None,
                              build_id=None):
        """The model's prediction, corrected only if the evidence earns it."""
        pred = None
        source = None
        if build_id:
            pred = self.build_predictions(build_id).get(symbol)
            source = "build %s" % build_id
        if pred is None:
            run = self.latest_run(sheet_id)
            if run:
                for d in run["results"]["derived"]:
                    if d["name"] == symbol:
                        pred = d
                        source = "run %s" % run["id"]
                        break
        if pred is None:
            return None
        cal = self.calibration(sheet_id, symbol, conditions)
        raw = pred.get("nominal")
        out = {
            "symbol": symbol, "source": source, "raw": raw,
            "verdict": cal["verdict"], "reason": cal["reason"],
            "mode": cal.get("mode", "relative"),
            "n": cal["n"], "coverage": cal["coverage"],
            "calibrated": None, "band": None, "bias": None, "sigma": None,
            "ci": None, "scope": None,
        }
        if not cal["applicable"]:
            return out
        a = cal["applied"]
        if cal["mode"] == "absolute":
            out.update(calibrated=raw + a["mean"],
                       band=2.0 * (a["sd"] or 0.0))
        else:
            out.update(calibrated=raw * (1.0 + a["mean"]),
                       band=abs(raw) * 2.0 * (a["sd"] or 0.0))
        out.update(bias=a["mean"], sigma=a["sd"], mode=cal["mode"],
                   ci=[a["ci_lo"], a["ci_hi"]], scope=a["scope"],
                   applied_n=a["n"])
        return out


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------

def _delta_unit(ms):
    """The unit a *difference* should be shown in.

    A difference of two temperatures in degC is a temperature difference, and
    that lives in kelvin - reporting "+2.5 degC of bias" would be a category
    error.
    """
    from . import units as U
    for m in ms:
        u = m.get("unit")
        if not u:
            continue
        try:
            _, dim, off = U.parse_unit(u)
        except Exception:
            continue
        return U.preferred_unit(dim) or u if off else u
    return None


def _fmt_delta(v, unit):
    from . import units as U
    if not unit:
        return "%+.4g" % v
    try:
        _, dim, _off = U.parse_unit(unit)
        s = U.eng_format(v, dim, unit)
        return ("+" + s) if v >= 0 else s
    except Exception:
        return "%+.4g" % v


def is_interval_scale(unit):
    """True for units with an arbitrary zero (degC, degF), where a percentage
    error is meaningless and the residual must stay absolute."""
    if not unit:
        return False
    try:
        from . import units as U
        return U.parse_unit(unit)[2] != 0.0
    except Exception:
        return False


def _stats(xs):
    n = len(xs)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "se": None,
                "ci_lo": None, "ci_hi": None}
    mean = sum(xs) / n
    if n < 2:
        return {"n": n, "mean": mean, "sd": None, "se": None,
                "ci_lo": None, "ci_hi": None}
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1))
    se = sd / math.sqrt(n)
    t = t_crit(n - 1)
    return {"n": n, "mean": mean, "sd": sd, "se": se,
            "ci_lo": mean - t * se, "ci_hi": mean + t * se}


def _coverage(ms):
    """How often reality landed inside the predicted worst-case interval.

    This is the single most diagnostic number in the whole loop.  A tool that
    claims worst-case bounds and captures reality 60% of the time is not
    conservative - it is wrong, and now it knows.
    """
    scored = [m for m in ms if m["within"] is not None]
    if not scored:
        return None
    inside = sum(1 for m in scored if m["within"] == 1)
    return {"n": len(scored), "inside": inside,
            "fraction": inside / len(scored)}


def _conditions_match(have, want, rel_tol=COND_REL_TOL):
    for k, w in want.items():
        if k not in have:
            return False
        h = have[k]
        if isinstance(w, (int, float)) and isinstance(h, (int, float)):
            scale = max(abs(w), abs(h), 1e-12)
            if abs(w - h) / scale > rel_tol:
                return False
        elif str(h).strip().lower() != str(w).strip().lower():
            return False
    return True
