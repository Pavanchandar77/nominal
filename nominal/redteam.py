"""
The Red Team.

Verification answers the question the engineer asked.  The Red Team asks the
questions the engineer did not.

Most hardware does not fail because a calculation was wrong.  It fails
because something was never calculated: nobody stated the ambient the board
would actually see, nobody checked the rating they had carefully typed into
the metadata, nobody noticed that the divider passed nominally and failed at
its own corner, nobody realised the two resistors came off the same reel and
their errors do not cancel.

Each check below is a specific way engineers lose boards.  A finding is not
an opinion about style - it names the symbol, explains the mechanism, and
gives the concrete edit that resolves it.  Severity means:

    CRITICAL  the design is unsafe, or a claim is being trusted that is not
              actually established
    MAJOR     a real gap in the argument; the design might be fine but the
              evidence does not say so
    MINOR     a modelling weakness worth fixing before review
    NOTE      an assumption being surfaced for acknowledgement
"""

import math

from . import units as U
from .engine import (SRC_ASSUMPTION, SRC_GIVEN, SRC_DATASHEET, RATING_KEYS,
                     free_symbols)
from .parser import strip_cols

CRITICAL, MAJOR, MINOR, NOTE = "critical", "major", "minor", "note"

SEVERITY_RANK = {CRITICAL: 0, MAJOR: 1, MINOR: 2, NOTE: 3}

THIN_MARGIN = 0.10
LOW_YIELD = 0.997          # ~3 sigma; below this the tail is a production issue
HUGE_SPREAD = 0.5          # worst-case span exceeding +/-50% of nominal


def _f(code, severity, title, detail, fix, symbols=(), lineno=None, cid=None):
    return {
        "code": code, "severity": severity, "title": title,
        "detail": detail, "fix": fix,
        "symbols": list(symbols), "lineno": lineno, "cid": cid,
    }


def run_redteam(graph, ctx, space, results):
    findings = []
    for check in (
        _rt_nominal_pass_wc_fail,
        _rt_unknown_claims,
        _rt_unbounded_leaves,
        _rt_unchecked_ratings,
        _rt_rating_without_derating,
        _rt_thin_margin,
        _rt_tail_yield,
        _rt_severed_correlation,
        _rt_suspicious_independence,
        _rt_missing_temperature,
        _rt_missing_load_condition,
        _rt_contradictory_claims,
        _rt_numerical_instability,
        _rt_cancellation,
        _rt_validity,
        _rt_no_claims,
        _rt_zero_tolerance,
        _rt_assumption_without_source,
        _rt_distribution_default,
        _rt_faults,
    ):
        try:
            findings.extend(check(graph, ctx, space, results) or [])
        except Exception as e:                      # a check must never break a run
            findings.append(_f("RT00", MINOR, "red-team check failed",
                               "%s raised %s" % (check.__name__, e),
                               "this is a bug in NOMINAL, not in your design"))
    findings.sort(key=lambda x: (SEVERITY_RANK[x["severity"]], x["code"]))
    return {
        "findings": findings,
        "counts": {s: sum(1 for f in findings if f["severity"] == s)
                   for s in (CRITICAL, MAJOR, MINOR, NOTE)},
        "checks_run": 20,
    }


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def _rt_nominal_pass_wc_fail(graph, ctx, space, r):
    out = []
    for c in r["claims"]:
        if c["nominal_pass"] and c["wc_pass"] is False:
            out.append(_f(
                "RT01", CRITICAL,
                "passes nominally, fails at its own corner",
                "%s holds at nominal (%s) but a reachable corner puts the value "
                "at %s … %s against a limit of %s. Every unit you build sits "
                "somewhere in that span, not at nominal."
                % (c["cid"], c["lhs_nominal_str"], c["lhs_wc_lo_str"],
                   c["lhs_wc_hi_str"],
                   c["limit_hi_str"] or c["limit_lo_str"] or "—"),
                "this is the classic prototype-works-production-fails failure. "
                "Tighten the dominant contributor (%s) or move the requirement."
                % (c["contributors"][0]["label"] if c["contributors"] else "see attribution"),
                symbols=c["depends_on"], lineno=c["lineno"], cid=c["cid"]))
    return out


def _rt_unknown_claims(graph, ctx, space, r):
    out = []
    for c in r["claims"]:
        if c["status"] != "UNKNOWN":
            continue
        codes = ", ".join(sorted({x["code"] for x in c["unknown_reasons"]}))
        out.append(_f(
            "RT02", CRITICAL,
            "claim cannot be established either way",
            "%s is neither proven nor refuted (%s). %s"
            % (c["cid"], codes,
               " ".join(x["msg"] for x in c["unknown_reasons"])),
            "an unestablished claim is not a passing claim. Resolve the gap "
            "before this goes to review.",
            symbols=c["depends_on"], lineno=c["lineno"], cid=c["cid"]))
    return out


def _rt_unbounded_leaves(graph, ctx, space, r):
    out = []
    claimed = set()
    for c in graph.claims:
        claimed |= graph.leaves_of(free_symbols(c.lhs_ast))
    for name in sorted(graph.by_name):
        if graph.bounded.get(name, True):
            continue
        d = graph.by_name[name]
        used_in_claim = name in claimed
        out.append(_f(
            "RT03", MAJOR if used_in_claim else MINOR,
            "value with no stated uncertainty",
            "%s = %s carries no tolerance, no range and no source tag%s. "
            "Real components and real environments do not hold still."
            % (name, d.src.split("=", 1)[1].strip() if "=" in d.src else d.src,
               ", and a claim depends on it" if used_in_claim else ""),
            "add a tolerance (%s +- x%%), a range (lo .. hi), or tag it "
            "{src: datasheet} if it is a guaranteed limit, or {src: spec} if "
            "it is a requirement you are imposing." % name,
            symbols=[name], lineno=d.lineno))
    return out


def _rt_unchecked_ratings(graph, ctx, space, r):
    out = []
    checked = set()
    for c in graph.claims:
        checked |= c._deps
        for ast in (c.rhs_ast, c.lo_ast, c.hi_ast):
            if ast is not None:
                checked |= free_symbols(ast)
        # metadata references such as R1.pmax
        checked |= _attr_owners(c)
    for (sym, key), val in sorted(graph.meta_values.items()):
        if key not in RATING_KEYS:
            continue
        if sym in checked:
            continue
        d = graph.by_name[sym]
        out.append(_f(
            "RT04", MAJOR,
            "declared rating is never checked",
            "%s declares %s = %s but no assertion or derating statement ever "
            "compares anything against it. The number is documentation, not a "
            "constraint." % (sym, key, U.eng_format(val[0], val[1], val[2])),
            "add a check, e.g.  derate <applied stress> < 50%% of %s.%s as %s_%s"
            % (sym, key, sym.lower(), key),
            symbols=[sym], lineno=d.lineno))
    return out


def _attr_owners(claim):
    """Symbols referenced via metadata access such as R1.pmax."""
    owners = set()

    def walk(a):
        if a is None:
            return
        k = a[0]
        if k == "attr":
            owners.add(a[1][1])
        elif k == "bin":
            walk(a[2]); walk(a[3])
        elif k in ("neg", "conv"):
            walk(a[1])
        elif k == "call":
            for x in a[2]:
                walk(x)
    for ast in (claim.lhs_ast, claim.rhs_ast, claim.lo_ast, claim.hi_ast,
                claim.frac):
        walk(ast)
    return owners


def _rt_rating_without_derating(graph, ctx, space, r):
    """A raw assert against an absolute maximum, with no derating factor."""
    out = []
    for c in graph.claims:
        if c.kind != "assert" or c.rhs_ast is None:
            continue
        owners = _attr_owners(c)
        keys = _attr_keys(c)
        if not owners or not (keys & set(RATING_KEYS)):
            continue
        out.append(_f(
            "RT05", MAJOR,
            "checked against absolute maximum with no derating",
            "%s compares directly against a %s rating. Absolute maxima are "
            "destruction limits, not operating limits - parts age, datasheets "
            "quote typicals, and enclosures run hotter than the bench."
            % (c.cid, "/".join(sorted(keys & set(RATING_KEYS)))),
            "state the policy explicitly:  derate <stress> < 50%% of "
            "<part>.<rating> as <name>",
            symbols=sorted(owners), lineno=c.lineno, cid=c.cid))
    return out


def _attr_keys(claim):
    keys = set()

    def walk(a):
        if a is None:
            return
        k = a[0]
        if k == "attr":
            keys.add(a[2])
        elif k == "bin":
            walk(a[2]); walk(a[3])
        elif k in ("neg", "conv"):
            walk(a[1])
        elif k == "call":
            for x in a[2]:
                walk(x)
    for ast in (claim.lhs_ast, claim.rhs_ast, claim.lo_ast, claim.hi_ast):
        walk(ast)
    return keys


def _rt_thin_margin(graph, ctx, space, r):
    out = []
    for c in r["claims"]:
        m = c["margin"]
        if m is None or m < 0 or m >= THIN_MARGIN or c["status"] != "PASS":
            continue
        out.append(_f(
            "RT06", MINOR,
            "margin is thin",
            "%s passes with only %.1f%% worst-case margin (%s). That is inside "
            "the noise of a second-source part, a hotter day, or a datasheet "
            "typical quietly becoming a maximum."
            % (c["cid"], 100 * m, c["margin_abs_str"] or "—"),
            "either widen the margin or record explicitly that %.1f%% is "
            "accepted, with who accepted it." % (100 * m),
            lineno=c["lineno"], cid=c["cid"]))
    return out


def _rt_tail_yield(graph, ctx, space, r):
    out = []
    for c in r["claims"]:
        y = c["yield"]
        if y is None or y >= LOW_YIELD or c["status"] == "FAIL":
            continue
        ppm = (1 - y) * 1e6
        out.append(_f(
            "RT07", MAJOR,
            "distribution tail escapes the requirement",
            "%s holds at worst case but %.0f ppm of sampled builds violate it "
            "(%d Monte Carlo runs). At production volume that is a return rate, "
            "not a rounding error." % (c["cid"], ppm, r["mc_runs"]),
            "check whether the declared distributions are right - uniform is "
            "conservative for the body but optimistic for the tail - then "
            "tighten the dominant contributor.",
            lineno=c["lineno"], cid=c["cid"]))
    return out


def _rt_severed_correlation(graph, ctx, space, r):
    """An input whose nominal derives from another symbol but which then
    varies independently - a hidden dependency the maths has quietly cut."""
    out = []
    for name in space.names:
        d = graph.by_name[name]
        if d.ast is None:
            continue
        refs = sorted(s for s in free_symbols(d.ast) if s in graph.by_name)
        if not refs:
            continue
        out.append(_f(
            "RT08", MINOR,
            "hidden dependency severed by the tolerance",
            "%s's nominal value is computed from %s, but once it carries its "
            "own tolerance the engine treats it as varying independently. If "
            "the real part tracks %s - a matched pair, a network, the same "
            "reel - that independence is fiction and the analysis is "
            "pessimistic." % (name, ", ".join(refs), refs[0]),
            "if they genuinely track, put them in one correlation group: "
            "{lot: <name>} on both. If they do not, this finding is expected "
            "and can be ignored.",
            symbols=[name] + refs, lineno=d.lineno))
    return out


def _rt_suspicious_independence(graph, ctx, space, r):
    """Same dimension, same tolerance, same units, no declared lot: the
    signature of parts that in practice come from one reel."""
    out = []
    buckets = {}
    for n in space.names:
        if len(space.groups[space.group_of[n]]) > 1:
            continue                       # already declared correlated
        s = space.specs[n]
        nom = s["nominal"]
        if not nom:
            continue
        rel = round((s["hi"] - nom) / abs(nom), 9)
        if rel <= 0:
            continue
        key = (graph.dims[n], rel)
        buckets.setdefault(key, []).append(n)
    for (dim, rel), members in buckets.items():
        if len(members) < 2:
            continue
        out.append(_f(
            "RT09", MINOR,
            "identical parts treated as independent",
            "%s share a dimension [%s] and an identical ±%.3g%% tolerance but "
            "are modelled as varying independently. Parts bought together "
            "usually come off one reel and drift together; ratio-critical "
            "pairs are often laser-matched."
            % (", ".join(members), U.dim_str(dim), 100 * rel),
            "if they track, declare it - {lot: reelA} on each - which both "
            "shrinks the corner set and tells the truth about ratio accuracy. "
            "If they are genuinely independent, no action needed.",
            symbols=members))
    return out


def _rt_missing_temperature(graph, ctx, space, r):
    """A sheet that computes dissipation or thermal quantities but never
    states an ambient or a temperature range."""
    thermal = [d["name"] for d in r["derived"]
               if d["dim"] in (U.dim_str(U.D_POWER), U.dim_str(U.D_TEMP),
                               U.dim_str(U.D_THERMAL_RES))]
    if not thermal:
        return []
    # Power checked against a power rating, with no temperature anywhere, is a
    # different (and very common) mistake from a thermal sheet with no ambient.
    only_power = all(graph.dims.get(n) != U.D_TEMP for n in graph.by_name)
    rated_power = any(k in ("pmax", "prated") for (_s, k) in graph.meta_values)
    has_temp = any(graph.dims.get(n) == U.D_TEMP for n in graph.by_name)
    if only_power and rated_power:
        return [_f(
            "RT10", MAJOR,
            "power rating checked with no temperature stated",
            "the sheet derates against a power rating but no temperature "
            "appears anywhere. Component power ratings are quoted at a "
            "reference ambient - typically 70 degC - and fall linearly to zero "
            "at the maximum. A part inside a warm enclosure does not have its "
            "nameplate rating.",
            "state the ambient the part will actually see and apply the "
            "manufacturer's temperature derating curve to the rating itself.",
            symbols=thermal[:4])]
    if has_temp:
        # a temperature exists - but is it varied?
        varied = any(graph.dims.get(n) == U.D_TEMP for n in space.names)
        if varied:
            return []
        temps = [n for n in graph.by_name if graph.dims.get(n) == U.D_TEMP]
        return [_f(
            "RT10", MAJOR,
            "temperature is present but fixed",
            "the sheet computes %s but every temperature (%s) is a single "
            "value. A design verified at one ambient is verified for one day "
            "of the year." % (", ".join(thermal[:4]), ", ".join(temps)),
            "give the ambient the range the product will really see: "
            "%s = -20 degC .. 70 degC" % temps[0],
            symbols=temps)]
    return [_f(
        "RT10", CRITICAL,
        "thermal quantities computed with no temperature stated anywhere",
        "the sheet derives %s but no temperature appears in the model. "
        "Dissipation without an ambient and a thermal path is not a thermal "
        "analysis." % ", ".join(thermal[:4]),
        "declare the environment (Tamb = 10 degC .. 60 degC), the thermal "
        "resistance with its source, and assert the junction limit.",
        symbols=thermal[:4])]


def _rt_missing_load_condition(graph, ctx, space, r):
    """Power or current is computed, but no load variable is ranged."""
    r_claims = r["claims"]
    currents = [d["name"] for d in r["derived"]
                if d["dim"] in (U.dim_str(U.D_CURRENT), U.dim_str(U.D_POWER))]
    if not currents:
        return []
    load_inputs = [n for n in space.names
                   if graph.dims.get(n) in (U.D_CURRENT, U.D_POWER)]
    if load_inputs:
        return []
    thermal_claim = any("degC" in (c.get("unit") or "") or
                        c.get("dim") == U.dim_str(U.D_TEMP) for c in r_claims)
    return [_f(
        "RT11", MAJOR if thermal_claim else MINOR,
        "no load condition declared",
        "the sheet computes %s but no current or power input carries a range. "
        "Loads are almost never a single number - idle, active, inrush and "
        "fault are different designs." % ", ".join(currents[:4]),
        "declare the operating envelope, e.g.  Iload = 50 mA .. 400 mA, and "
        "re-verify. The hot corner is usually the one nobody typed in.",
        symbols=currents[:4])]


def _rt_contradictory_claims(graph, ctx, space, r):
    """Two claims on the same expression whose limit windows cannot both hold."""
    out = []
    by_expr = {}
    for row, c in zip(r["claims"], graph.claims):
        key = _expr_key(c.lhs_ast)
        by_expr.setdefault(key, []).append(row)
    for key, rows in by_expr.items():
        if len(rows) < 2:
            continue
        lo = max((x["limit_lo"] for x in rows if x["limit_lo"] is not None),
                 default=-math.inf)
        hi = min((x["limit_hi"] for x in rows if x["limit_hi"] is not None),
                 default=math.inf)
        if lo > hi:
            cids = ", ".join(x["cid"] for x in rows)
            out.append(_f(
                "RT12", CRITICAL,
                "contradictory requirements",
                "%s constrain the same quantity to a window that is empty: the "
                "combined requirement is %s > x > %s. No design satisfies this."
                % (cids, rows[0]["limit_lo_str"] or "—",
                   rows[0]["limit_hi_str"] or "—"),
                "one of these requirements is wrong, or they apply under "
                "different conditions that the model does not distinguish.",
                cid=rows[0]["cid"], lineno=rows[0]["lineno"]))
    return out


def _expr_key(ast):
    """Identity of an expression for grouping, independent of where it was
    written - two identical claims on different lines must still collide."""
    if ast[0] == "sym":
        return ast[1]
    if ast[0] == "conv":
        return _expr_key(ast[1])
    return repr(strip_cols(ast))


def _rt_numerical_instability(graph, ctx, space, r):
    out = []
    for d in r["derived"]:
        nom = d["nominal"]
        lo, hi = d.get("wc_lo"), d.get("wc_hi")
        if nom is None or lo is None or hi is None or nom != nom:
            continue
        if not nom:
            continue
        spread = (hi - lo) / (2 * abs(nom))
        if spread <= HUGE_SPREAD:
            continue
        # A wide span driven by a declared operating envelope is the design
        # working across its range, not uncertainty. Only tolerance-driven
        # spread is a warning.
        top = d["contributors"][0] if d["contributors"] else None
        if top and any(space.specs[m].get("envelope") for m in top["members"]):
            continue
        out.append(_f(
            "RT13", MAJOR,
            "result is dominated by its own uncertainty",
            "%s swings ±%.0f%% about its nominal across the declared space "
            "(%s … %s). A number that uncertain is not a design value, it is "
            "a warning that the topology amplifies tolerance."
            % (d["name"], 100 * spread, d["wc_lo_str"], d["wc_hi_str"]),
            "check for a difference of two near-equal quantities or a division "
            "by a nearly-zero term; consider a topology less sensitive to the "
            "dominant contributor (%s)."
            % (d["contributors"][0]["label"] if d["contributors"] else "—"),
            symbols=[d["name"]], lineno=d["lineno"]))
    return out


def _rt_cancellation(graph, ctx, space, r):
    """Catastrophic cancellation: a - b where the result is tiny relative to
    the operands, so tolerance on a and b is amplified enormously."""
    out = []
    env = graph.nominal_env
    for d in graph.derived:
        subs = _subtractions(d.ast, [])
        for sub in subs:
            a = _safe_eval(graph, sub[2], env)
            b = _safe_eval(graph, sub[3], env)
            if a is None or b is None:
                continue
            scale = max(abs(a), abs(b))
            if scale == 0:
                continue
            if abs(a - b) < 0.02 * scale:
                if abs(a - b) <= 1e-12 * scale:
                    detail = ("%s subtracts two quantities that cancel exactly "
                              "at nominal (%.6g). The result is therefore not "
                              "a difference of large numbers - it is composed "
                              "entirely of the operands' tolerances, offsets "
                              "and drift." % (d.name, a))
                else:
                    detail = ("%s subtracts two nearly equal quantities (%.6g "
                              "and %.6g, difference %.3g). Relative error on "
                              "the operands is amplified about %.0fx in the "
                              "result." % (d.name, a, b, a - b,
                                           scale / abs(a - b)))
                out.append(_f(
                    "RT14", MAJOR, "catastrophic cancellation", detail,
                    "this is expected in an error-budget term and is exactly "
                    "why such budgets are hard: every digit of the answer "
                    "comes from the parts' tolerances. Elsewhere, rearrange "
                    "the algebra to avoid the subtraction.",
                    symbols=[d.name], lineno=d.lineno))
                break
    return out


def _subtractions(ast, acc):
    if ast is None:
        return acc
    k = ast[0]
    if k == "bin":
        if ast[1] == "-":
            acc.append(ast)
        _subtractions(ast[2], acc)
        _subtractions(ast[3], acc)
    elif k in ("neg", "conv"):
        _subtractions(ast[1], acc)
    elif k == "call":
        for a in ast[2]:
            _subtractions(a, acc)
    return acc


def _safe_eval(graph, ast, env):
    try:
        return graph.compile_ast(ast)(env)
    except Exception:
        return None


def _rt_validity(graph, ctx, space, r):
    out = []
    for v in r.get("validity", []):
        where = ("at nominal" if v["at_nominal"]
                 else "at %d corner%s" % (v["corners"], "" if v["corners"] == 1 else "s"))
        out.append(_f(
            "RT15", CRITICAL if v["at_nominal"] else MAJOR,
            "model used outside its validity domain",
            "%s() in %s is outside its declared range %s: %s. Extrapolating an "
            "empirical fit produces a number with no physical meaning and four "
            "convincing significant figures."
            % (v["func"], v["owner"], where, v["msg"]),
            "bring the operating point back inside the model's domain, or "
            "replace the model with data that covers it.",
            symbols=[v["owner"]], lineno=v["lineno"]))
    return out


def _rt_no_claims(graph, ctx, space, r):
    if graph.claims:
        return []
    return [_f(
        "RT16", MAJOR,
        "the sheet claims nothing",
        "there are no assertions, so nothing can fail. This computes numbers; "
        "it does not verify a design.",
        "state what must be true:  assert Vout in 3.3 V +- 2%  — an assertion "
        "is the unit test of physical engineering.")]


def _rt_zero_tolerance(graph, ctx, space, r):
    out = []
    for n in space.names:
        s = space.specs[n]
        if s["hi"] != s["lo"]:
            continue
        d = graph.by_name[n]
        out.append(_f(
            "RT17", MINOR,
            "input declared exact",
            "%s has zero width, so it contributes nothing to any spread. "
            "Physical quantities are never exact." % n,
            "if it really is a fixed specification, tag it {src: spec} and "
            "drop the ±0%% for clarity; otherwise give it its real tolerance.",
            symbols=[n], lineno=d.lineno))
    return out


def _rt_assumption_without_source(graph, ctx, space, r):
    out = []
    for name, src in sorted(graph.src_tag.items()):
        if src != SRC_ASSUMPTION:
            continue
        tags = (graph.by_name[name].tags or {})
        if tags.get("ref"):
            continue
        out.append(_f(
            "RT18", NOTE,
            "assumption without a source",
            "%s is tagged as an engineering assumption but records no "
            "justification. In six months nobody will remember why." % name,
            'add {src: assumption, ref: "measured on rev B, 2026-03"} so the '
            "reasoning survives the design review.",
            symbols=[name], lineno=graph.by_name[name].lineno))
    return out


def _rt_distribution_default(graph, ctx, space, r):
    uniform = [n for n in space.names
               if space.specs[n]["dist"] == "uniform"
               and space.specs[n]["hi"] != space.specs[n]["lo"]]
    if not uniform or not graph.claims:
        return []
    return [_f(
        "RT19", NOTE,
        "all distributions are the default uniform",
        "%d toleranced input%s use%s a uniform distribution. Uniform is the "
        "honest default when you know only the limits, but it is conservative "
        "in the body of the distribution and optimistic in the tail compared "
        "with the roughly-normal spread most component processes actually "
        "produce." % (len(uniform), "" if len(uniform) == 1 else "s",
                      "s" if len(uniform) == 1 else ""),
        "where you know the process is centred, say so: X = 10 kohm +- 1% "
        "~normal. It changes the yield number materially.",
        symbols=uniform[:6])]


def _rt_faults(graph, ctx, space, r):
    if not r.get("mc_errors"):
        return []
    frac = r["mc_errors"] / max(1, r["mc_runs"])
    return [_f(
        "RT20", MAJOR if frac > 0.001 else MINOR,
        "arithmetic faults inside the declared space",
        "%d of %d Monte Carlo samples (%.3f%%) could not be evaluated - a "
        "division by zero, a domain error or an overflow occurs at operating "
        "points your own declarations say are reachable."
        % (r["mc_errors"], r["mc_runs"], 100 * frac),
        "find the term that blows up: usually a range that crosses zero being "
        "used as a divisor, or a logarithm of a quantity that can go negative.")]
