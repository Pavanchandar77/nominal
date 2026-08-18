"""
Local HTTP server.  Binds 127.0.0.1 only.  No outbound connection anywhere
in this codebase - your design math never leaves the machine.
"""

import json
import os
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import units as U
from . import funcs as F
from .engine import verify, build_graph, SheetError, ENGINE_VERSION
from .trace import build_trace, render_tree
from .parser import eval_unit_string
from .report import render_text
from .store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
EXAMPLES = os.path.join(ROOT, "nominal", "examples")

MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".png": "image/png", ".ico": "image/x-icon",
        ".woff2": "font/woff2", ".json": "application/json"}


def make_handler(store):

    class Handler(BaseHTTPRequestHandler):
        server_version = "nominal/" + ENGINE_VERSION

        # ------------------------------------------------------------ util
        def _json(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _text(self, text, code=200, ctype="text/plain; charset=utf-8",
                  filename=None):
            body = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            if filename:
                self.send_header("Content-Disposition",
                                 'attachment; filename="%s"' % filename)
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            return json.loads(self.rfile.read(n).decode())

        def log_message(self, fmt, *args):
            pass

        # ------------------------------------------------------------- GET
        def do_GET(self):
            try:
                url = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                path = url.path
                if path == "/":
                    return self._static("index.html")
                if path.startswith("/web/"):
                    return self._static(path[5:])
                if path == "/api/sheets":
                    return self._json(store.list_sheets())
                if path.startswith("/api/sheets/"):
                    sid = int(path.rsplit("/", 1)[1])
                    s = store.get_sheet(sid)
                    return self._json(s if s else {"error": "not found"},
                                      200 if s else 404)
                if path == "/api/runs":
                    return self._json(store.list_runs(int(q["sheet_id"])))
                if path.startswith("/api/report/"):
                    return self._report(path, q)
                if path == "/api/measurements":
                    return self._json(self._measurements(
                        int(q["sheet_id"]), q.get("symbol"),
                        int(q["build_id"]) if q.get("build_id") else None))
                if path == "/api/builds":
                    return self._json(store.list_builds(int(q["sheet_id"])))
                if path.startswith("/api/build/"):
                    b = store.get_build(int(path.rsplit("/", 1)[1]))
                    return self._json(b or {"error": "not found"},
                                      200 if b else 404)
                if path == "/api/trace":
                    return self._trace(q)
                if path == "/api/calibration":
                    cond = json.loads(q.get("conditions") or "{}")
                    return self._json(self._calibration_payload(
                        int(q["sheet_id"]), q.get("symbol"), cond,
                        int(q["build_id"]) if q.get("build_id") else None))
                if path == "/api/functions":
                    return self._json({"catalog": F.catalog(),
                                       "engine": ENGINE_VERSION})
                if path == "/api/examples":
                    return self._examples(q)
                self._text("not found", 404)
            except Exception:
                self._json({"error": traceback.format_exc(limit=3)}, 500)

        def _static(self, rel):
            rel = os.path.normpath(rel).lstrip("/")
            full = os.path.join(WEB, rel)
            if not os.path.abspath(full).startswith(os.path.abspath(WEB)) \
                    or not os.path.isfile(full):
                return self._text("not found", 404)
            ext = os.path.splitext(full)[1]
            with open(full, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _examples(self, q):
            if "name" in q:
                fp = os.path.join(EXAMPLES, os.path.basename(q["name"]))
                if os.path.isfile(fp):
                    with open(fp) as f:
                        return self._json({"name": q["name"], "source": f.read()})
                return self._json({"error": "not found"}, 404)
            names = sorted(fn for fn in os.listdir(EXAMPLES) if fn.endswith(".nom"))
            out = []
            for fn in names:
                title = fn
                with open(os.path.join(EXAMPLES, fn)) as f:
                    for line in f:
                        if line.startswith("@title"):
                            title = line.split(None, 1)[1].strip()
                            break
                out.append({"file": fn, "title": title})
            return self._json(out)

        def _measurements(self, sheet_id, symbol=None, build_id=None):
            """Measurement rows with every number rendered in the unit the
            engineer actually declared.

            A residual on an interval-scale quantity is a *difference*, so it
            belongs in kelvin, not degC - rendering it through the degC offset
            would turn a 2.5 K error into -270 degC of nonsense.
            """
            rows = store.list_measurements(sheet_id, symbol, build_id)
            cache = {}
            for m in rows:
                unit, dim, delta = self._unit_for(m, cache)
                m["unit_display"] = unit
                m["value_str"] = U.eng_format(m["value_si"], dim, unit)
                if m.get("uncertainty_si") is not None:
                    m["uncertainty_str"] = U.eng_format(
                        m["uncertainty_si"], dim, delta)
                for key, out in (("predicted_nominal", "predicted_str"),
                                 ("predicted_lo", "predicted_lo_str"),
                                 ("predicted_hi", "predicted_hi_str")):
                    if m.get(key) is not None:
                        m[out] = U.eng_format(m[key], dim, unit)
                if m.get("residual") is not None:
                    m["residual_str"] = "%+.2f%%" % (100 * m["residual"])
                elif m.get("residual_abs") is not None:
                    s = U.eng_format(m["residual_abs"], dim, delta)
                    m["residual_str"] = ("+" + s) if m["residual_abs"] >= 0 else s
                m["residual_mode"] = ("relative" if m.get("residual") is not None
                                      else "absolute")
            return rows

        @staticmethod
        def _unit_for(m, cache):
            """(display unit, dimension, delta unit) for a measured symbol."""
            key = (m.get("build_id"), m["symbol"])
            if key in cache:
                return cache[key]
            unit = m.get("unit")
            if m.get("build_id"):
                pred = store.build_predictions(m["build_id"]).get(m["symbol"])
                if pred and pred.get("unit"):
                    unit = pred["unit"]
            dim, delta = U.DIMLESS, unit
            if unit:
                try:
                    _s, dim, off = U.parse_unit(unit)
                    delta = (U.preferred_unit(dim) or unit) if off else unit
                except U.UnknownUnit:
                    unit, delta = None, None
            cache[key] = (unit, dim, delta)
            return cache[key]

        def _trace(self, q):
            """Dependency and provenance tree for one symbol."""
            source = q.get("source")
            if source is None and q.get("sheet_id"):
                sheet = store.get_sheet(int(q["sheet_id"]))
                source = sheet["source"] if sheet else ""
            try:
                graph = build_graph(source or "")
            except SheetError as e:
                return self._json({"error": e.msg, "lineno": e.lineno,
                                   "col": e.col, "caret": e.caret()}, 200)
            sym = q.get("symbol")
            if not sym:
                return self._json({"symbols": [d.name for d in graph.decls]})
            tree = build_trace(graph, sym)
            tree["ascii"] = "\n".join(render_tree(tree))
            return self._json(tree)

        def _report(self, path, q):
            tail = path[len("/api/report/"):]
            run_id, _, fmt = tail.partition(".")
            run = store.get_run(int(run_id))
            if not run:
                return self._text("run not found", 404)
            results = run["results"]
            if fmt == "json":
                return self._text(json.dumps(results, indent=1),
                                  ctype="application/json",
                                  filename="dvr_run%s.json" % run_id)
            cals = self._cal_summaries(run["sheet_id"], results)
            builds = store.list_builds(run["sheet_id"])
            return self._text(render_text(results, cals, builds),
                              filename="dvr_run%s.txt" % run_id)

        def _cal_summaries(self, sheet_id, results):
            """Every symbol with paired measurements - including the ones the
            evidence does not yet support correcting, because "we looked and
            the data does not justify a correction" is a finding too."""
            cals = []
            have = {m["symbol"] for m in store.list_measurements(sheet_id)}
            for d in results["derived"]:
                if d["name"] not in have:
                    continue
                cp = store.calibrated_prediction(sheet_id, d["name"])
                if not cp:
                    continue
                dim = _dim_of_row(d)
                cp["raw_str"] = d["nominal_str"]
                if cp.get("calibrated") is not None:
                    cp["calibrated_str"] = U.eng_format(
                        cp["calibrated"], dim, d.get("unit"))
                cals.append(cp)
            return cals

        def _calibration_payload(self, sheet_id, symbol, cond, build_id=None):
            cal = store.calibration(sheet_id, symbol, cond or None)
            cp = store.calibrated_prediction(sheet_id, symbol, cond or None,
                                             build_id=build_id)
            run = store.latest_run(sheet_id)
            unit = dim = None
            if run:
                for d in run["results"]["derived"]:
                    if d["name"] == symbol:
                        unit, dim = d.get("unit"), _dim_of_row(d)
                        if cp:
                            cp["raw_str"] = d["nominal_str"]
                            if cp.get("calibrated") is not None:
                                delta = unit
                                try:
                                    _s, _d, off = U.parse_unit(unit or "")
                                    if off:
                                        delta = U.preferred_unit(dim) or unit
                                except Exception:
                                    pass
                                cp["calibrated_str"] = U.eng_format(
                                    cp["calibrated"], dim, unit)
                                cp["band_str"] = U.eng_format(
                                    cp.get("band") or 0.0, dim, delta)
                                cp["bias_str"] = (
                                    "%+.2f%%" % (100 * cp["bias"])
                                    if cp.get("mode") == "relative"
                                    else U.eng_format(cp["bias"], dim, delta))
            cal.pop("history", None)
            cal["prediction"] = cp
            return cal

        # ------------------------------------------------------------- POST
        def do_POST(self):
            try:
                url = urlparse(self.path)
                path = url.path
                body = self._body()
                if path == "/api/verify":
                    return self._verify(body, record=False)
                if path == "/api/run":
                    return self._verify(body, record=True)
                if path == "/api/sheets":
                    sid = store.save_sheet(body["name"], body["source"],
                                           body.get("id"))
                    return self._json({"id": sid})
                if path == "/api/sheets/delete":
                    store.delete_sheet(int(body["id"]))
                    return self._json({"ok": True})
                if path == "/api/measure":
                    return self._measure(body)
                if path == "/api/trace-src":
                    return self._trace({"source": body.get("source", ""),
                                        "symbol": body.get("symbol")})
                if path == "/api/freeze":
                    bid = store.freeze_build(
                        int(body["sheet_id"]), int(body["run_id"]),
                        (body.get("label") or "").strip() or "build",
                        body.get("notes"))
                    return self._json({"ok": True, "build_id": bid,
                                       "build": store.get_build(bid)})
                if path == "/api/measurements/delete":
                    store.delete_measurement(int(body["id"]))
                    return self._json({"ok": True})
                self._text("not found", 404)
            except SheetError as e:
                self._json({"error": e.msg, "lineno": e.lineno,
                            "col": e.col, "caret": e.caret()}, 422)
            except Exception:
                self._json({"error": traceback.format_exc(limit=3)}, 500)

        def _verify(self, body, record):
            source = body.get("source", "")
            try:
                results = verify(source)
            except SheetError as e:
                return self._json({"ok": False, "error": e.msg,
                                   "lineno": e.lineno, "col": e.col,
                                   "caret": e.caret()}, 200)
            payload = {"ok": True, "results": results}
            if record:
                sid = body.get("sheet_id")
                if not sid:
                    name = results["meta"].get("title", "Untitled")
                    sid = store.save_sheet(name, source)
                else:
                    sheet = store.get_sheet(int(sid))
                    store.save_sheet(sheet["name"], source, int(sid))
                run_id = store.record_run(int(sid), results)
                payload["run_id"] = run_id
                payload["sheet_id"] = int(sid)
            return self._json(payload)

        def _measure(self, body):
            """Record a physical measurement against a frozen build."""
            sheet_id = int(body["sheet_id"])
            symbol = (body.get("symbol") or "").strip()
            raw = str(body.get("value", "")).strip()
            si, unit, err = self._parse_quantity(raw)
            if err:
                return self._json({"error": err}, 422)

            build_id = body.get("build_id")
            if not build_id:
                return self._json({"error": "a measurement must belong to a "
                                            "build - freeze a run first so "
                                            "there is a prediction to pair "
                                            "against"}, 422)
            build_id = int(build_id)
            preds = store.build_predictions(build_id)
            pred = preds.get(symbol)
            if pred is None:
                return self._json(
                    {"error": "this build has no frozen prediction for %r "
                              "(it predicted: %s)"
                              % (symbol, ", ".join(sorted(preds)) or "nothing")},
                    422)
            if unit and pred.get("dim") and U.dim_str(
                    U.parse_unit(unit)[1]) != pred["dim"]:
                return self._json(
                    {"error": "dimension mismatch: %s is [%s] but you measured "
                              "[%s]" % (symbol, pred["dim"],
                                        U.dim_str(U.parse_unit(unit)[1]))}, 422)

            unc = None
            if body.get("uncertainty"):
                u_si, u_unit, u_err = self._parse_quantity(
                    str(body["uncertainty"]).strip(), allow_bare=True)
                if u_err:
                    return self._json({"error": "uncertainty: " + u_err}, 422)
                unc = u_si

            mid = store.record_measurement(
                sheet_id, build_id, symbol, si, unit, raw, unc,
                body.get("instrument"), body.get("cal_state"),
                body.get("conditions") or {})
            rows = store.list_measurements(sheet_id, symbol)
            latest = next((m for m in rows if m["id"] == mid), None)
            return self._json({"ok": True, "id": mid, "paired": latest})

        @staticmethod
        def _parse_quantity(raw, allow_bare=False):
            """'3.268 V' -> (SI value, unit, error)."""
            parts = raw.split(None, 1)
            if not parts:
                return None, None, "empty value"
            try:
                mag = float(parts[0])
            except ValueError:
                return None, None, ("value must look like '3.268 V' - a number "
                                    "then a unit")
            if len(parts) < 2:
                if allow_bare:
                    return mag, None, None
                return mag, None, None
            unit = parts[1].strip()
            try:
                scale, dim, off = U.parse_unit(unit)
            except U.UnknownUnit as e:
                return None, None, "unknown unit %r" % str(e)
            return mag * scale + off, unit, None

    return Handler


def _dim_of_row(d):
    """Recover the dimension tuple from its stored string form."""
    try:
        _, dim, _ = eval_unit_string(d["unit"]) if d.get("unit") else (None, None, None)
        if dim is not None:
            return dim
    except Exception:
        pass
    return U.DIMLESS


def serve(port=4770, db_path=None):
    db_path = db_path or os.path.join(ROOT, "data", "nominal.db")
    store = Store(db_path)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store))
    httpd.store = store
    return httpd
