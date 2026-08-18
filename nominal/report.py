"""
The Design Verification Record.

This is the artifact that goes into a design review: fixed-width, diffable,
and readable by an engineer who has never seen the tool.  It is deliberately
not a dashboard.  It states what was claimed, what was proven, what was
refuted, what could not be established, what the argument rests on, and
exactly which model and data produced the numbers.

The section order follows how a reviewer actually reads: verdict first, then
what was required, then what could not be established (the part people skip
and shouldn't), then the failures, then the evidence, then the provenance.
"""

W = 78
RULE = "─" * W
HEAVY = "═" * W


def _pct(x, d=1):
    return "—" if x is None else ("%." + str(d) + "f%%") % (100.0 * x)


def _kv(k, v, pad=22):
    return "%-*s%s" % (pad, k, v)


def _wrap(text, indent=2, width=W):
    out, line = [], " " * indent
    for word in str(text).split():
        if len(line) + len(word) + 1 > width:
            out.append(line.rstrip())
            line = " " * indent
        line += word + " "
    if line.strip():
        out.append(line.rstrip())
    return out


MARK = {"PASS": "✓", "FAIL": "✗", "UNKNOWN": "?"}


def render_text(results, calibrations=None, builds=None):
    r = results
    a = []
    _n = [0]

    def sec(title):
        _n[0] += 1
        a.append(RULE)
        a.append("%d. %s" % (_n[0], title))
        a.append(RULE)

    p = r["provenance"]
    counts = r.get("counts") or {}

    # ---------------------------------------------------------------- head
    a.append(HEAVY)
    a.append("DESIGN VERIFICATION RECORD")
    a.append(HEAVY)
    a.append(_kv("PROJECT", p.get("project", "—")))
    a.append(_kv("REVISION", p.get("revision", "—")))
    a.append(_kv("GENERATED", p.get("generated", "—")))
    a.append("")
    a.append(_kv("VERDICT", "%s   (%d pass, %d fail, %d unknown of %d claims)"
                 % (r["verdict"], counts.get("pass", 0), counts.get("fail", 0),
                    counts.get("unknown", 0), counts.get("total", 0))))
    if r.get("overall_yield") is not None:
        a.append(_kv("MONTE CARLO YIELD",
                     "%s over %s samples   failure probability %s"
                     % (_pct(r["overall_yield"], 3),
                        format(r["mc_evaluated"], ","),
                        _pct(r.get("failure_probability"), 3))))
    a.append(_kv("WORST CASE", r["wc_method"]))
    corr = r.get("correlation") or {}
    a.append(_kv("SAMPLE SPACE", "%d toleranced input%s in %d correlation group%s"
                 % (corr.get("n_inputs", 0),
                    "" if corr.get("n_inputs") == 1 else "s",
                    corr.get("n_groups", 0),
                    "" if corr.get("n_groups") == 1 else "s")))
    for g in corr.get("correlated_groups", []):
        a.append(_kv("", "  group %s: %s move together"
                     % (g["name"], " + ".join(g["members"]))))
    a.append("")

    if r.get("prose"):
        sec("DESIGN INTENT")
        for pr in r["prose"]:
            a.append("  " + pr["text"])
        a.append("")

    # -------------------------------------------------------- requirements
    sec("REQUIREMENTS")
    if not r["claims"]:
        a.append("  none stated - this sheet computes numbers but claims nothing.")
    for q in r.get("requirements", []):
        a.append("  %s %-4s %s" % (MARK.get(q["status"], "?"), q["id"],
                                   q["requirement"] or q["expression"]))
        a.append("        required %-26s calculated %s"
                 % (q["required"], q["calculated"]))
        bits = []
        if q["margin"] is not None:
            bits.append("worst-case margin %+.1f%%" % (100 * q["margin"]))
        if q["yield"] is not None:
            bits.append("yield %s" % _pct(q["yield"], 3))
        if bits:
            a.append("        " + "   ".join(bits))
    a.append("")

    # ------------------------------------------------------------ unknowns
    unknown = [c for c in r["claims"] if c["status"] == "UNKNOWN"]
    sec("UNRESOLVED  (%d)" % len(unknown))
    if not unknown:
        a.append("  Every claim resolved to PASS or FAIL. Nothing was assumed.")
        a.append("")
    for c in unknown:
        a.append("  ? %-4s %s" % (c["cid"], c["src"]))
        for u in c["unknown_reasons"]:
            a.append("        [%s]" % u["code"])
            a.extend(_wrap(u["msg"], indent=10))
        for act in c["actions"][:3]:
            a.extend(_wrap("-> " + act["text"], indent=8))
        a.append("")
    if unknown:
        a.extend(_wrap("An unresolved claim is not a passing claim. The engine "
                       "reports UNKNOWN rather than PASS wherever a PASS would "
                       "have required assuming something nobody stated.",
                       indent=2))
        a.append("")

    # ------------------------------------------------------------ failures
    fails = [c for c in r["claims"] if c["status"] == "FAIL"]
    sec("FAILURES  (%d)" % len(fails))
    if not fails:
        a.append("  No claim was refuted.")
    for c in fails:
        a.append("  ✗ %-4s %s" % (c["cid"], c["src"]))
        if c["note"] and c["note"] not in c["src"]:
            a.append("        requirement: %s" % c["note"])
        a.append("        required    %s" % _req(c))
        a.append("        calculated  %s … %s   (nominal %s)"
                 % (c["lhs_wc_lo_str"], c["lhs_wc_hi_str"], c["lhs_nominal_str"]))
        if c["margin"] is not None:
            a.append("        worst-case margin  %+.1f%%   %s"
                     % (100 * c["margin"], c["margin_abs_str"] or ""))
        if c["yield"] is not None:
            a.append("        Monte Carlo yield  %s" % _pct(c["yield"], 3))
        if c["contributors"]:
            a.append("        dominant contributors:")
            for i, ct in enumerate(c["contributors"][:5], 1):
                bar = "█" * max(1, int(round(ct["share"] * 24)))
                tag = "  [correlated]" if ct["correlated"] else ""
                a.append("          %d. %-22s %5.1f%%  %s%s"
                         % (i, ct["label"], ct["share_pct"], bar, tag))
        if c["actions"]:
            a.append("        corrective actions:")
            for act in c["actions"]:
                a.extend(_wrap("- " + act["text"], indent=10))
        a.append("")

    # ----------------------------------------------------------- red team
    rt = r.get("redteam") or {}
    findings = rt.get("findings", [])
    sec("RED TEAM  (%d finding%s from %d checks)"
        % (len(findings), "" if len(findings) == 1 else "s",
           rt.get("checks_run", 0)))
    a.extend(_wrap("What the engineer did not establish, as opposed to what "
                   "they asked. Severity: CRITICAL means a claim is being "
                   "trusted that is not actually established, or the design is "
                   "unsafe.", indent=2))
    a.append("")
    if not findings:
        a.append("  Nothing found.")
    for f in findings:
        a.append("  [%-8s] %s  %s" % (f["severity"].upper(), f["code"], f["title"]))
        a.extend(_wrap(f["detail"], indent=6))
        a.extend(_wrap("fix: " + f["fix"], indent=6))
        a.append("")

    # ------------------------------------------------------------ derating
    der = r.get("derating") or []
    if der:
        sec("DERATING")
        a.append("  %-6s %-16s %-13s %-13s %-7s %-9s %s"
                 % ("ID", "POLICY", "APPLIED (WC)", "RATED", "FACTOR",
                    "LIMIT", "MARGIN"))
        for d in der:
            a.append("  %-6s %-16s %-13s %-13s %-7s %-9s %s  %s"
                     % (d["cid"], d["policy"], d["applied_wc_str"],
                        d["rated_str"],
                        "%.0f%%" % (100 * (d["derating_factor"] or 1.0)),
                        d["limit_str"] or "—",
                        d["margin_str"] or "—",
                        MARK.get(d["status"], "?")))
            if d["utilization"] is not None:
                a.append("         utilisation %s of the derated limit"
                         % _pct(d["utilization"], 1))
        a.append("")

    # -------------------------------------------------------------- inputs
    sec("INPUTS AND ASSUMPTIONS")
    a.append("  %-14s %-13s %-9s %-24s %-11s %s"
             % ("SYMBOL", "NOMINAL", "TOL", "RANGE", "DIST", "SOURCE"))
    for i in r["inputs"]:
        a.append("  %-14s %-13s %-9s %-24s %-11s %s"
                 % (i["name"], i["nominal_str"], i["tol_str"],
                    "%s .. %s" % (i["lo_str"], i["hi_str"]),
                    i["dist"], i["src"] or "given"))
        if i.get("correlated"):
            a.append("  %-14s   correlated with %s (group %s)"
                     % ("", ", ".join(i["co_members"]), i["group"]))
        if i.get("ref"):
            a.append("  %-14s   ref: %s" % ("", i["ref"]))
        if i.get("cond"):
            a.append("  %-14s   conditions: %s" % ("", i["cond"]))
        for k, v in (i.get("ratings") or {}).items():
            a.append("  %-14s   rating %s = %s" % ("", k, v))
    consts = r.get("constants") or []
    if consts:
        a.append("")
        a.append("  Fixed values:")
        for c in consts:
            flag = "" if c["bounded"] else "   <- NO STATED UNCERTAINTY"
            a.append("  %-14s %-13s %-11s %s%s"
                     % (c["name"], c["value_str"], c["src"] or "given",
                        c.get("ref") or "", flag))
    a.append("")

    # ------------------------------------------------------------- results
    sec("RESULTS")
    for d in r["derived"]:
        a.append("  %-14s nominal %-13s worst case [%s … %s]%s"
                 % (d["name"], d["nominal_str"], d["wc_lo_str"], d["wc_hi_str"],
                    "  (interior extreme found)" if d.get("wc_interior") else ""))
        a.append("  %-14s RSS ±3σ [%s … %s]   σ = %s"
                 % ("", d["rss_lo_str"], d["rss_hi_str"], d["rss_sigma_str"]))
        if d.get("mc_mean_str"):
            a.append("  %-14s MC  %s ± %s   p1 %s   p99 %s   min %s   max %s"
                     % ("", d["mc_mean_str"], d["mc_sigma_str"], d["mc_p1_str"],
                        d["mc_p99_str"], d["mc_min_str"], d["mc_max_str"]))
        if d.get("unbounded_leaves"):
            a.append("  %-14s rests on unbounded: %s"
                     % ("", ", ".join(d["unbounded_leaves"])))
    a.append("")

    # -------------------------------------------------- health & intervention
    h = r.get("health") or {}
    if h.get("contributors"):
        sec("SENSITIVITY")
        a.append(_kv("BINDING CLAIM", "%s   worst-case margin %+.1f%%"
                     % (h["binding_claim"], 100 * (h["binding_margin"] or 0))))
        a.append("")
        a.append("  Variance attribution for the binding claim:")
        for i, ct in enumerate(h["contributors"], 1):
            bar = "█" * max(1, int(round(ct["share"] * 28)))
            tag = "  [correlated group]" if ct["correlated"] else ""
            a.append("   %d. %-22s %5.1f%%  %s%s"
                     % (i, ct["label"], ct["share_pct"], bar, tag))
        a.append("")

    if r.get("interventions"):
        sec("INTERVENTIONS  (each re-simulated, not estimated)")
        for iv in r["interventions"]:
            a.append("  %s  (%.0f%% of the spread)"
                     % (iv["label"], 100 * iv["share"]))
            a.append("      yield now %-8s  half tolerance %-8s  ideal part %s"
                     % (_pct(iv["yield_now"], 2), _pct(iv["yield_half_tol"], 2),
                        _pct(iv["yield_perfect"], 2)))
        a.append("")

    # --------------------------------------------------------- reality loop
    if builds or calibrations:
        sec("PREDICTION VERSUS REALITY")
        for b in (builds or []):
            a.append("  BUILD %s   revision %s   run #%s   %s"
                     % (b["label"], b.get("revision") or "—", b.get("run_id"),
                        "frozen" if b.get("frozen") else "not frozen"))
            a.append("        model %s" % (b.get("model_hash") or "—"))
            a.append("        %d measurement%s, %d outside the predicted "
                     "worst case" % (b.get("meas", 0),
                                     "" if b.get("meas") == 1 else "s",
                                     b.get("outside", 0)))
        if builds:
            a.append("")
        for cal in (calibrations or []):
            a.append("  %s" % cal["symbol"])
            a.append("        model            %s" % cal.get("raw_str", "—"))
            if cal.get("calibrated") is not None:
                a.append("        calibrated       %s   (bias %+.2f%%, σ %.2f%%, "
                         "%s scope, n=%d)"
                         % (cal.get("calibrated_str", "—"), 100 * cal["bias"],
                            100 * (cal["sigma"] or 0), cal["scope"],
                            cal["applied_n"]))
                a.append("        95%% CI on bias   [%+.2f%%, %+.2f%%]"
                         % (100 * cal["ci"][0], 100 * cal["ci"][1]))
            else:
                a.append("        correction       NOT APPLIED (%s)" % cal["verdict"])
                a.extend(_wrap(cal["reason"], indent=10))
            cov = cal.get("coverage")
            if cov:
                a.append("        interval coverage %d of %d measurements fell "
                         "inside the predicted worst case (%s)"
                         % (cov["inside"], cov["n"], _pct(cov["fraction"], 0)))
            a.append("")

    # ---------------------------------------------------------- provenance
    sec("PROVENANCE")
    a.append(_kv("MODEL HASH", p["model_hash"]))
    a.append(_kv("COMPONENT DATASET", p["dataset_hash"]))
    a.append(_kv("ANALYSIS HASH", p["analysis_hash"]))
    cfg = p.get("config", {})
    a.append(_kv("SOLVER", "%s  engine v%s" % (p.get("solver", "—"), p["engine"])))
    a.append(_kv("CONFIGURATION",
                 "seed %s, %s Monte Carlo samples, exhaustive corners up to "
                 "2^%s" % (cfg.get("seed"), format(cfg.get("mc_runs", 0), ","),
                           cfg.get("wc_enum_limit"))))
    a.append("")
    a.extend(_wrap("The same sheet source, the same seed and the same engine "
                   "version regenerate this analysis hash exactly. A mismatch "
                   "means the model, the component dataset or the solver "
                   "changed - which is precisely when a stored conclusion "
                   "stops being evidence.", indent=2))
    a.append(HEAVY)
    return "\n".join(a)


def _req(c):
    lo, hi = c["limit_lo_str"], c["limit_hi_str"]
    if lo and hi:
        return "%s … %s" % (lo, hi)
    if hi:
        return "< %s" % hi
    if lo:
        return "> %s" % lo
    return "—"
