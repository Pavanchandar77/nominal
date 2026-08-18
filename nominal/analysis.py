"""
The numeric verification engine.

Given a compiled Graph, this module answers one question about every claim
the engineer made: can it be established?

The answer is deliberately three-valued.

    PASS      established at nominal and across the whole declared space
    FAIL      a reachable operating point violates it - proof by counterexample
    UNKNOWN   the engine cannot establish either, and says so

UNKNOWN is the point of the design.  A verification tool that cannot say "I
do not know" will eventually say PASS about something it never checked.  The
conditions that force UNKNOWN are all cases where a PASS would be a lie:

    the claim rests on a value nobody bounded
    a model was used outside its declared validity domain
    the corner search was sampled rather than exhaustive, so absence of a
        violating corner is not proof there is none
    the response is non-monotone in some input, so the extreme may lie
        between the corners rather than at one
    the arithmetic faulted somewhere in the space

Note the asymmetry that makes this sound: sampling can *prove failure* (a
violating point is a counterexample) but can never prove success.  So a
sampled search that finds a violation still yields FAIL, while a sampled
search that finds none yields UNKNOWN rather than PASS.
"""

import hashlib
import json
import math
import random
import time

from . import units as U
from . import funcs as F
from .sampling import SampleSpace
from .version import ENGINE_VERSION, SOLVER


WC_ENUM_LIMIT = 14           # exhaustive enumeration up to 2^14 corners
WC_SAMPLE_CORNERS = 6000     # sampled corners beyond that
MC_DEFAULT = 20000
MC_MAX = 200000
MONO_PROBES = 7              # points per input for the monotonicity probe
THIN_MARGIN = 0.10           # below this worst-case margin, a claim is "thin"


# ==========================================================================
# Evaluation
# ==========================================================================

class EvalCtx:
    """Evaluates the whole derived chain for one assignment of inputs."""

    def __init__(self, graph):
        self.g = graph
        self.faults = 0

    def run(self, input_vals):
        g = self.g
        env = dict(input_vals)
        for d in g.decls:
            if d.name in env:
                continue
            if d.range_si is not None:
                env[d.name] = g.input_spec[d.name]["nominal"]
                continue
            if d.is_input:
                env[d.name] = g.nominal_env[d.name]
                continue
            env[d.name] = g.compiled[d.name](env)
        return env

    def try_run(self, input_vals):
        try:
            return self.run(input_vals)
        except (ZeroDivisionError, ValueError, OverflowError, ArithmeticError):
            self.faults += 1
            return None


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


# ==========================================================================
# Validity of the models themselves
# ==========================================================================

def _collect_calls(ast, acc):
    k = ast[0]
    if k == "call":
        acc.append(ast)
        for a in ast[2]:
            _collect_calls(a, acc)
    elif k == "bin":
        _collect_calls(ast[2], acc)
        _collect_calls(ast[3], acc)
    elif k in ("neg", "conv"):
        _collect_calls(ast[1], acc)
    return acc


def _model_calls(graph):
    """Every function call in the sheet that declares a validity domain."""
    out = []
    for d in graph.decls:
        if d.ast is None:
            continue
        for call in _collect_calls(d.ast, []):
            if F.validity_of(call[1]):
                out.append((d.name, d.lineno, call))
    for c in graph.claims:
        for ast in (c.lhs_ast, c.rhs_ast, c.lo_ast, c.hi_ast):
            if ast is None:
                continue
            for call in _collect_calls(ast, []):
                if F.validity_of(call[1]):
                    out.append((c.cid, c.lineno, call))
    return out


def check_validity(graph, ctx, space):
    """Evaluate every validity predicate at nominal and at every corner.

    Reports which symbols are affected so a claim depending on an
    out-of-domain model can be demoted to UNKNOWN rather than trusted.
    """
    calls = _model_calls(graph)
    if not calls:
        return []
    compiled = [(owner, lineno, call, [graph.compile_ast(a) for a in call[2]])
                for owner, lineno, call in calls]
    envs = [space.nominal()]
    n = len(space)
    if n and n <= WC_ENUM_LIMIT:
        envs += [space.corner([(m >> i) & 1 for i in range(n)])
                 for m in range(1 << n)]
    elif n:
        rng = random.Random(derive_seed(0, "validity/corners"))
        envs += [space.corner([rng.randint(0, 1) for _ in range(n)])
                 for _ in range(512)]

    findings = {}
    for vals in envs:
        env = ctx.try_run(vals)
        if env is None:
            continue
        for owner, lineno, call, argfns in compiled:
            pred = F.validity_of(call[1])
            args = _safe(lambda: [f(env) for f in argfns])
            if args is None:
                continue
            msg = _safe(lambda: pred(*args))
            if msg:
                key = (owner, call[1], msg)
                rec = findings.setdefault(key, {
                    "owner": owner, "func": call[1], "lineno": lineno,
                    "msg": msg, "at_nominal": False, "corners": 0,
                })
                if vals is envs[0]:
                    rec["at_nominal"] = True
                else:
                    rec["corners"] += 1
    return sorted(findings.values(), key=lambda r: (not r["at_nominal"], r["owner"]))


# ==========================================================================
# Worst case (correlation-aware corner enumeration)
# ==========================================================================

GRID = 21               # coarse interior grid per group during refinement
REFINE_PASSES = 2
INTERIOR_TOL = 1e-9     # relative improvement that counts as a real interior extreme


def _z_assign(space, groups, zs):
    """Assignment placing each listed group at its own normalised deviation."""
    vals = space.nominal()
    for g, z in zip(groups, zs):
        for m in space.groups[g]:
            vals[m] = space.specs[m]["nominal"] + z * space.half(m)
    return vals


def corner_extremes(ctx, space, fn, groups=None, refine=True, scale=None):
    """Extreme values of `fn` over the declared space.

    Corner enumeration alone finds the true extreme only where the response
    is monotone in every variable.  Where it is not - a product like
    V*(V-Vo), a resonance, anything with an interior optimum - the extreme
    sits *between* corners and a pure corner search silently under-reports
    the spread.  So after enumerating corners this also runs a coordinate
    search (coarse grid, then golden section) from the best corners.

    Returns (lo, hi, exhaustive, faults, interior) where `interior` is True
    when refinement found an extreme strictly outside the corner box - the
    signal that corner analysis alone was not trustworthy here.
    """
    groups = space.group_names if groups is None else groups
    n = len(groups)
    faults = 0
    if n == 0:
        env = ctx.try_run(space.nominal())
        if env is None:
            return (math.nan, math.nan, True, 1, False)
        v = _safe(lambda: fn(env))
        return (v, v, True, 0, False) if v is not None else (math.nan, math.nan, True, 1, False)

    def ev(zs):
        nonlocal faults
        env = ctx.try_run(_z_assign(space, groups, zs))
        if env is None:
            faults += 1
            return None
        v = _safe(lambda: fn(env))
        if v is None or v != v:
            faults += 1
            return None
        return v

    lo, hi = math.inf, -math.inf
    lo_z, hi_z = None, None
    exhaustive = n <= WC_ENUM_LIMIT
    if exhaustive:
        it = ([1.0 if (m >> i) & 1 else -1.0 for i in range(n)]
              for m in range(1 << n))
    else:
        rng = random.Random(derive_seed(0, "wc/extremes"))
        it = ([rng.choice((-1.0, 1.0)) for _ in range(n)]
              for _ in range(WC_SAMPLE_CORNERS))
    for zs in it:
        v = ev(zs)
        if v is None:
            continue
        if v < lo:
            lo, lo_z = v, list(zs)
        if v > hi:
            hi, hi_z = v, list(zs)

    if lo is math.inf:
        return (math.nan, math.nan, exhaustive, faults, False)

    interior = False
    if refine and lo_z is not None:
        r_lo = _coordinate_search(ev, lo_z, n, want_max=False)
        r_hi = _coordinate_search(ev, hi_z, n, want_max=True)
        # Significance floor: without one, double-precision round-off in a
        # quantity that is analytically constant reads as a real interior
        # extremum. The caller supplies the scale that makes "meaningful"
        # meaningful - a requirement limit, or the result's own magnitude.
        sig = _significance(scale, lo, hi)
        if r_lo is not None and r_lo < lo - sig:
            lo, interior = r_lo, True
        if r_hi is not None and r_hi > hi + sig:
            hi, interior = r_hi, True
    return (lo, hi, exhaustive, faults, interior)


def _coordinate_search(ev, z0, n, want_max, passes=REFINE_PASSES):
    """Coarse grid plus golden section, one coordinate at a time."""
    better = (lambda a, b: a > b) if want_max else (lambda a, b: a < b)
    zs = list(z0)
    best = ev(zs)
    if best is None:
        return None
    for _ in range(passes):
        moved = False
        for i in range(n):
            keep = zs[i]
            bz, bv = keep, best
            for k in range(GRID):
                z = -1.0 + 2.0 * k / (GRID - 1)
                zs[i] = z
                v = ev(zs)
                if v is not None and better(v, bv):
                    bz, bv = z, v
            step = 2.0 / (GRID - 1)
            a, b = max(-1.0, bz - step), min(1.0, bz + step)
            gz, gv = _golden(ev, zs, i, a, b, better, bv, bz)
            zs[i] = gz
            if better(gv, best):
                best, moved = gv, True
            else:
                zs[i] = bz if better(bv, best) else keep
                if better(bv, best):
                    best, moved = bv, True
        if not moved:
            break
    return best


_PHI = 0.6180339887498949


def _golden(ev, zs, i, a, b, better, bv, bz, iters=18):
    best_v, best_z = bv, bz
    c = b - _PHI * (b - a)
    d = a + _PHI * (b - a)
    for _ in range(iters):
        zs[i] = c
        fc = ev(zs)
        zs[i] = d
        fd = ev(zs)
        if fc is None or fd is None:
            break
        if better(fc, best_v):
            best_v, best_z = fc, c
        if better(fd, best_v):
            best_v, best_z = fd, d
        if better(fc, fd):
            b, d = d, c
            c = b - _PHI * (b - a)
        else:
            a, c = c, d
            d = a + _PHI * (b - a)
        if abs(b - a) < 1e-6:
            break
    return best_z, best_v


def corner_holds(ctx, space, judge, groups=None):
    """(holds, exhaustive, counterexample, faults) for a predicate.

    Stops at the first violating corner - a counterexample is proof, so
    there is nothing to gain by continuing.
    """
    groups = space.group_names if groups is None else groups
    n = len(groups)
    faults = 0
    if n == 0:
        env = ctx.try_run(space.nominal())
        if env is None:
            return (False, True, None, 1)
        return (bool(_safe(lambda: judge(env), False)), True, None, 0)

    exhaustive = n <= WC_ENUM_LIMIT
    if exhaustive:
        it = (( [(m >> i) & 1 for i in range(n)] ) for m in range(1 << n))
    else:
        rng = random.Random(derive_seed(0, "wc/holds"))
        it = ([rng.randint(0, 1) for _ in range(n)]
              for _ in range(WC_SAMPLE_CORNERS))
    for bits in it:
        vals = space.corner(bits, groups)
        env = ctx.try_run(vals)
        if env is None:
            faults += 1
            continue
        ok = _safe(lambda: judge(env), None)
        if ok is None:
            faults += 1
            continue
        if not ok:
            return (False, exhaustive,
                    {g: ("hi" if bits[i] else "lo") for i, g in enumerate(groups)},
                    faults)
    return (True, exhaustive, None, faults)


def _significance(scale, lo, hi):
    """Smallest change in a result that is not just floating-point noise."""
    ref = max(abs(scale or 0.0), abs(lo or 0.0), abs(hi or 0.0))
    return max(ref * INTERIOR_TOL, 1e-300)


def monotonicity(ctx, space, fn, inputs, scale=None):
    """Inputs in which `fn` is not monotone.

    Corner enumeration finds the true extremum only where the response is
    monotone in each variable.  Where it is not - products like V*(V-Vo),
    resonances, anything with an interior optimum - the extreme value can sit
    between the corners.  This probe is how the engine knows to stop claiming
    its corner search was a worst case.
    """
    bad = []
    base = space.nominal()
    for name in inputs:
        s = space.specs.get(name)
        if not s or s["hi"] == s["lo"]:
            continue
        vals = []
        for k in range(MONO_PROBES):
            x = s["lo"] + (s["hi"] - s["lo"]) * k / (MONO_PROBES - 1)
            probe = dict(base)
            # move the whole correlation group, as the physics does
            g = space.group_of[name]
            z = (x - s["nominal"]) / (space.half(name) or 1.0)
            for m in space.groups[g]:
                probe[m] = space.specs[m]["nominal"] + z * space.half(m)
            env = ctx.try_run(probe)
            if env is None:
                vals = []
                break
            v = _safe(lambda: fn(env))
            if v is None or v != v:
                vals = []
                break
            vals.append(v)
        if len(vals) < 3:
            continue
        diffs = [b - a for a, b in zip(vals, vals[1:])]
        total_var = max(vals) - min(vals)
        # A reversal counts only when it is large next to the requirement's
        # own scale AND next to the function's total variation. Both guards
        # are needed: the first rejects round-off in analytically flat terms,
        # the second rejects a tiny wobble on a strongly trending curve.
        floor = max(_significance(scale, min(vals), max(vals)),
                    total_var * 1e-6)
        signs = {(1 if d > floor else (-1 if d < -floor else 0)) for d in diffs}
        signs.discard(0)
        if len(signs) > 1:
            bad.append(name)
    return bad


# ==========================================================================
# RSS with correlation
# ==========================================================================

def sensitivities(ctx, space, fn, inputs):
    """d(fn)/d(x) * sigma_x, in SI, per input, by central difference."""
    out = {}
    base = space.nominal()
    f0 = None
    for name in inputs:
        h = space.step(name)
        up, dn = dict(base), dict(base)
        up[name] = base[name] + h
        dn[name] = base[name] - h
        eu, ed = ctx.try_run(up), ctx.try_run(dn)
        if eu is None or ed is None:
            continue
        vu, vd = _safe(lambda: fn(eu)), _safe(lambda: fn(ed))
        if vu is None or vd is None or vu != vu or vd != vd:
            continue
        out[name] = ((vu - vd) / (2 * h)) * space.sigma(name)
    return out


def rss_sigma(space, sens):
    """Correlated RSS: sum contributions *within* a group, then combine
    groups in quadrature.  Independent inputs recover the classic formula;
    matched parts correctly stop pretending their errors cancel."""
    total = 0.0
    per_group = {}
    for g in space.group_names:
        s = sum(sens.get(m, 0.0) for m in space.groups[g])
        per_group[g] = s
        total += s * s
    return math.sqrt(total), per_group


def attribute(space, sens):
    """Ranked variance attribution by correlation group."""
    sigma, per_group = rss_sigma(space, sens)
    var = sigma * sigma
    rows = []
    for g, s in per_group.items():
        if var <= 0:
            share = 0.0
        else:
            share = (s * s) / var
        members = space.groups[g]
        rows.append({
            "group": g,
            "label": space.describe_group(g),
            "members": members,
            "correlated": len(members) > 1,
            "share": share,
            "contribution": s,
        })
    rows.sort(key=lambda r: -r["share"])
    return sigma, rows


# ==========================================================================
# Monte Carlo
# ==========================================================================

def derive_seed(base, purpose):
    """A reproducible sub-seed for one purpose within a run.

    Offsetting the base seed by small constants (seed+7, seed+11) is fragile:
    the offsets are arbitrary, they can collide with a neighbouring analysis's
    base seed, and nothing stops two purposes from landing on the same stream.
    Hashing the pair gives an independent, purpose-labelled stream that is
    still fully determined by the declared seed - so results stay
    bit-reproducible without the coincidences.
    """
    h = hashlib.sha256(("%d/%s" % (int(base), purpose)).encode()).digest()
    return int.from_bytes(h[:8], "big")


def monte_carlo(graph, ctx, space, runs=None, seed=None, collect=True,
                tighten=None, judges=None):
    """Seeded sampling over the correlation groups.

    `tighten` maps a group name to a tolerance multiplier, used by the
    intervention prober to re-simulate "what if this part were better"
    honestly rather than estimating the answer.
    """
    runs = runs or graph.meta.get("mc", MC_DEFAULT)
    seed = seed if seed is not None else graph.meta.get("seed", 1)
    rng = random.Random(seed)
    targets = [d.name for d in graph.derived]
    judges = judges if judges is not None else [
        claim_judge(graph, c) for c in graph.claims]

    samples = {t: [] for t in targets} if collect else None
    claim_pass = [0] * len(judges)
    claim_fault = [0] * len(judges)
    all_pass = 0
    faults = 0
    evaluated = 0

    for _ in range(runs):
        env = ctx.try_run(space.sample(rng, overrides=tighten))
        if env is None:
            faults += 1
            continue
        evaluated += 1
        ok_all = True
        for i, judge in enumerate(judges):
            ok = _safe(lambda: judge(env), None)
            if ok is None:
                claim_fault[i] += 1
                ok_all = False
            elif ok:
                claim_pass[i] += 1
            else:
                ok_all = False
        if ok_all:
            all_pass += 1
        if collect:
            for t in targets:
                samples[t].append(env[t])

    stats = {}
    if collect:
        for t in targets:
            xs = sorted(samples[t])
            if not xs:
                continue
            stats[t] = _describe(xs)
    return {
        "runs": runs, "evaluated": evaluated, "faults": faults, "seed": seed,
        "stats": stats,
        "claim_yield": [(claim_pass[i] / evaluated if evaluated else None)
                        for i in range(len(judges))],
        "claim_faults": claim_fault,
        "overall_yield": (all_pass / evaluated if evaluated else None),
        "failure_probability": (1 - all_pass / evaluated) if evaluated else None,
    }


def _describe(xs):
    m = len(xs)
    mean = sum(xs) / m
    var = sum((x - mean) ** 2 for x in xs) / max(1, m - 1)

    def q(p):
        return xs[min(m - 1, max(0, int(round(p * (m - 1)))))]

    return {
        "n": m, "mean": mean, "sigma": math.sqrt(var),
        "min": xs[0], "max": xs[-1],
        "p01": q(0.001), "p1": q(0.01), "p5": q(0.05), "p50": q(0.50),
        "p95": q(0.95), "p99": q(0.99), "p999": q(0.999),
        "hist": _hist(xs),
    }


def _hist(xs, bins=41):
    lo, hi = xs[0], xs[-1]
    if hi == lo:
        return {"lo": lo, "hi": hi, "counts": [len(xs)]}
    w = (hi - lo) / bins
    counts = [0] * bins
    for x in xs:
        counts[min(int((x - lo) / w), bins - 1)] += 1
    return {"lo": lo, "hi": hi, "counts": counts}


# ==========================================================================
# Claims
# ==========================================================================

def claim_judge(graph, c):
    """The predicate form of a claim, as a function of an evaluated env."""
    lhs, rhs = c._lhs_fn, c._rhs_fn
    if c.kind == "derate":
        frac = c._frac_fn
        return lambda env: lhs(env) < (frac(env) if frac else 1.0) * rhs(env)
    if c.op == "range":
        lo, hi = c._lo_fn, c._hi_fn
        return lambda env: lo(env) <= lhs(env) <= hi(env)
    if c.op == "window":
        cen, tol = c._lo_fn, c._hi_fn
        rel = graph.dim_of(c.hi_ast, c.lineno) == U.DIMLESS

        def judge(env):
            cv, t = cen(env), tol(env)
            half = abs(cv) * t if rel else t
            return cv - half <= lhs(env) <= cv + half
        return judge
    ops = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
           ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
           "==": lambda a, b: abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b))}
    fn = ops[c.op]
    return lambda env: fn(lhs(env), rhs(env))


def claim_limits(graph, c, env):
    """(lo, hi) limits in SI at this env; None where unbounded."""
    if c.kind == "derate":
        f = c._frac_fn(env) if c._frac_fn else 1.0
        return (None, f * c._rhs_fn(env))
    if c.op == "range":
        return (c._lo_fn(env), c._hi_fn(env))
    if c.op == "window":
        cv, t = c._lo_fn(env), c._hi_fn(env)
        rel = graph.dim_of(c.hi_ast, c.lineno) == U.DIMLESS
        half = abs(cv) * t if rel else t
        return (cv - half, cv + half)
    v = c._rhs_fn(env)
    if c.op in ("<", "<="):
        return (None, v)
    if c.op in (">", ">="):
        return (v, None)
    return (v, v)


def _margin(lo_v, hi_v, lo_lim, hi_lim):
    """Signed worst-case margin, normalised by the limit magnitude."""
    ms = []
    if hi_lim is not None:
        scale = abs(hi_lim) or abs(hi_v) or 1.0
        ms.append((hi_lim - hi_v) / scale)
    if lo_lim is not None:
        scale = abs(lo_lim) or abs(lo_v) or 1.0
        ms.append((lo_v - lo_lim) / scale)
    return min(ms) if ms else None


UNKNOWN_CODES = {
    "unbounded": "rests on a value with no stated uncertainty",
    "validity": "a model was used outside its declared validity domain",
    "sampled": "the corner search was sampled, not exhaustive",
    "nonmonotone": "the response is non-monotone, so the extreme may lie between corners",
    "faults": "the arithmetic faulted somewhere in the declared space",
    "contract_mismatch": "an imported contract bound is weaker than required",
    "contract_unestablished": "an imported contract could not be established upstream",
}


def judge_claim(graph, ctx, space, c, index, nominal_env, mc, validity_by_symbol):
    dim = graph.dim_of(c.lhs_ast, c.lineno)
    unit = _claim_unit(graph, c)
    lhs_fn = c._lhs_fn
    cone = graph.leaves_of(c._deps)
    tol_inputs = [n for n in space.names if n in cone]
    groups = space.groups_for(tol_inputs)

    lhs_nom = _safe(lambda: lhs_fn(nominal_env))
    lo_lim, hi_lim = (None, None)
    lims = _safe(lambda: claim_limits(graph, c, nominal_env))
    if lims:
        lo_lim, hi_lim = lims
    lim_unit = _limit_unit(graph, c, unit)
    # When the quantity itself declares no unit (a bare ratio) but the
    # requirement was written as a percentage, show both sides that way.
    disp = unit or lim_unit

    scale_hint = max(abs(x) for x in
                     (lo_lim or 0.0, hi_lim or 0.0, lhs_nom or 0.0, 0.0))
    lo_v, hi_v, exhaustive, wc_faults, interior = corner_extremes(
        ctx, space, lhs_fn, groups, scale=scale_hint)
    judge = claim_judge(graph, c)
    nominal_ok = _safe(lambda: judge(nominal_env), None)
    holds, _, counterexample, hold_faults = corner_holds(ctx, space, judge, groups)

    # --- reasons the engine may not claim PASS ----------------------------
    reasons = []
    # Only the LHS is "the model". The RHS is the requirement - a bare 125 degC
    # limit is a specification, not an unstated assumption.
    model_syms = _lhs_symbols(c)
    unbounded = graph.unbounded_leaves(model_syms)
    if unbounded:
        reasons.append({"code": "unbounded", "symbols": unbounded,
                        "msg": "%s ha%s no stated tolerance, range or source; "
                               "the model's answer is therefore not bounded"
                               % (", ".join(unbounded),
                                  "ve" if len(unbounded) > 1 else "s")})
    dep_validity = []
    for sym in sorted(graph.closure_of(model_syms) | {c.cid}):
        dep_validity.extend(validity_by_symbol.get(sym, []))
    if dep_validity:
        reasons.append({
            "code": "validity",
            "symbols": sorted({v["func"] for v in dep_validity}),
            "msg": "; ".join(sorted({"%s(): %s" % (v["func"], v["msg"])
                                     for v in dep_validity})),
        })
    nonmono = (monotonicity(ctx, space, lhs_fn, tol_inputs, scale=scale_hint)
               if tol_inputs else [])
    if interior or nonmono:
        where = (", ".join(nonmono) if nonmono else "at least one input")
        detail = ("interior search found an extreme strictly outside the corner "
                  "box, so corner enumeration alone under-reported the spread"
                  if interior else
                  "the corner set may not contain the true extreme")
        reasons.append({"code": "nonmonotone",
                        "symbols": nonmono,
                        "msg": "response is non-monotone in %s; %s. The bounds "
                               "shown already include the refined interior "
                               "extreme, but they are a search result rather "
                               "than an enumeration." % (where, detail)})
    if not exhaustive:
        reasons.append({"code": "sampled", "symbols": [],
                        "msg": "%d correlation groups exceeds the exhaustive "
                               "limit of %d; %d corners were sampled. A clean "
                               "sample is not a proof."
                               % (len(groups), WC_ENUM_LIMIT, WC_SAMPLE_CORNERS)})
    faults = wc_faults + hold_faults + (mc["claim_faults"][index]
                                        if index < len(mc["claim_faults"]) else 0)
    if faults:
        reasons.append({"code": "faults", "symbols": [],
                        "msg": "%d evaluations faulted (division by zero, domain "
                               "error or overflow) inside the declared space"
                               % faults})

    for viol in getattr(graph, "contract_violations", []):
        if viol["symbol"] in cone or viol["symbol"] in model_syms or viol["symbol"] in getattr(c, "_deps", set()):
            code = "contract_mismatch" if "mismatch" in viol["msg"] else "contract_unestablished"
            reasons.append({
                "code": code,
                "symbols": [viol["symbol"]],
                "msg": viol["msg"]
            })

    # --- resolution -------------------------------------------------------
    # A counterexample is proof. Absence of one is proof only when the search
    # was exhaustive, the response monotone, and nothing was left unbounded.
    if nominal_ok is False or holds is False:
        status = "FAIL"
    elif nominal_ok is None:
        status = "UNKNOWN"
    elif reasons:
        status = "UNKNOWN"
    else:
        status = "PASS"

    margin = _margin(lo_v, hi_v, lo_lim, hi_lim)
    yield_frac = mc["claim_yield"][index] if index < len(mc["claim_yield"]) else None
    util = (hi_v / hi_lim) if (c.kind == "derate" and hi_lim) else None

    sens = sensitivities(ctx, space, lhs_fn, tol_inputs)
    sigma, contributors = attribute(space, sens)

    return {
        "cid": c.cid, "kind": c.kind, "lineno": c.lineno, "src": c.src,
        "note": c.note, "name": c.name,
        "status": status,
        "pass": status == "PASS",
        "nominal_pass": nominal_ok,
        "wc_pass": holds,
        "wc_exhaustive": exhaustive,
        "wc_interior": interior,
        "counterexample": counterexample,
        "unknown_reasons": reasons,
        "lhs_nominal": lhs_nom,
        "lhs_nominal_str": _fmt(lhs_nom, dim, disp),
        "lhs_wc_lo": lo_v, "lhs_wc_hi": hi_v,
        "lhs_wc_lo_str": _fmt(lo_v, dim, disp),
        "lhs_wc_hi_str": _fmt(hi_v, dim, disp),
        "lhs_rss_sigma_str": _fmt(sigma, dim, disp),
        "limit_lo": lo_lim, "limit_hi": hi_lim,
        "limit_lo_str": None if lo_lim is None else _fmt(lo_lim, dim, lim_unit),
        "limit_hi_str": None if hi_lim is None else _fmt(hi_lim, dim, lim_unit),
        "yield": yield_frac,
        "margin": margin,
        "margin_abs_str": _margin_abs(lo_v, hi_v, lo_lim, hi_lim, dim, disp),
        "utilization": util,
        "contributors": [dict(r, share_pct=100 * r["share"]) for r in contributors
                         if r["share"] >= 0.001][:8],
        "assumptions": _assumptions_for(graph, cone),
        "depends_on": sorted(cone),
        "unit": unit, "dim": U.dim_str(dim),
    }


def _lhs_symbols(c):
    from .engine import free_symbols
    return free_symbols(c.lhs_ast)


def _fmt(v, dim, unit):
    if v is None or v != v:
        return "—"
    return U.eng_format(v, dim, unit)


def _delta_unit(unit, dim):
    """The unit a *difference* belongs in.

    A margin against a limit in degC is a temperature difference, and that
    lives in kelvin. Formatting it through the degC offset turns a 17 K
    shortfall into "-256 degC", which is worse than no number at all.
    """
    if not unit:
        return unit
    try:
        from .parser import eval_unit_string
        _s, _d, off = eval_unit_string(unit)
        return (U.preferred_unit(dim) or unit) if off else unit
    except Exception:
        return unit


def _margin_abs(lo_v, hi_v, lo_lim, hi_lim, dim, disp):
    cands = []
    if hi_lim is not None:
        cands.append(hi_lim - hi_v)
    if lo_lim is not None:
        cands.append(lo_v - lo_lim)
    if not cands:
        return None
    m = min(cands)
    return ("+" if m >= 0 else "") + _fmt(m, dim, _delta_unit(disp, dim))


def _assumptions_for(graph, cone):
    from .engine import SRC_ASSUMPTION, SRC_GIVEN
    out = []
    for s in sorted(cone):
        src = graph.src_tag.get(s)
        d = graph.by_name.get(s)
        if d is None:
            continue
        tags = d.tags or {}
        if src in (SRC_ASSUMPTION, SRC_GIVEN) or not graph.bounded.get(s, True):
            out.append({
                "symbol": s, "src": src,
                "bounded": graph.bounded.get(s, True),
                "ref": tags.get("ref"), "cond": tags.get("cond"),
                "note": d.note, "lineno": d.lineno,
            })
    return out


def _claim_unit(graph, c):
    if c.lhs_ast[0] == "sym":
        return graph.units.get(c.lhs_ast[1])
    if c.lhs_ast[0] == "conv":
        return c.lhs_ast[2]
    return U.preferred_unit(graph.dim_of(c.lhs_ast, c.lineno))


def _limit_unit(graph, c, fallback):
    """Render a limit in the unit the requirement was *written* in.

    `assert Eff > 60%` should read "> 60%", not "> 0.6" - the engineer chose
    percent to say something, and the record should not quietly undo it.
    """
    for ast in (c.rhs_ast, c.lo_ast, c.hi_ast):
        if ast is not None and ast[0] == "num" and ast[3]:
            return ast[3]
    return fallback


# ==========================================================================
# Corrective actions - re-simulated, never estimated
# ==========================================================================

def interventions(graph, ctx, space, claims, mc, max_probes=4, probe_runs=4000):
    """For the groups that dominate the binding claim, re-run a reduced Monte
    Carlo with that group's tolerance halved and eliminated, and report the
    measured yield change.  Nothing here is a rule of thumb."""
    if not graph.claims or not len(space):
        return []
    judged = [c for c in claims if c["margin"] is not None]
    if not judged:
        return []
    binding = min(judged, key=lambda c: c["margin"])
    base_yield = mc["overall_yield"]
    if base_yield is None:
        return []
    judges = [claim_judge(graph, c) for c in graph.claims]
    seed = graph.meta.get("seed", 1)

    out = []
    for row in binding["contributors"][:max_probes]:
        g = row["group"]
        y_half = monte_carlo(graph, ctx, space, runs=probe_runs,
                             seed=derive_seed(seed, "probe/half/" + g),
                             collect=False, tighten={g: 0.5},
                             judges=judges)["overall_yield"]
        y_zero = monte_carlo(graph, ctx, space, runs=probe_runs,
                             seed=derive_seed(seed, "probe/zero/" + g),
                             collect=False, tighten={g: 0.0},
                             judges=judges)["overall_yield"]
        out.append({
            "group": g, "label": row["label"], "members": row["members"],
            "correlated": row["correlated"],
            "share": row["share"],
            "yield_now": base_yield,
            "yield_half_tol": y_half,
            "yield_perfect": y_zero,
            "gain_half": (y_half - base_yield) if y_half is not None else None,
            "probe_runs": probe_runs,
            "binding_claim": binding["cid"],
        })
    out.sort(key=lambda r: -(r["gain_half"] or 0))
    return out


def corrective_actions(graph, claim, ivs):
    """Concrete next steps for one unresolved claim, in priority order."""
    acts = []
    for r in claim.get("unknown_reasons", []):
        if r["code"] == "unbounded":
            for s in r["symbols"]:
                d = graph.by_name.get(s)
                ln = (" (line %d)" % d.lineno) if d else ""
                acts.append({
                    "kind": "bound",
                    "text": "state %s's uncertainty%s - add a tolerance "
                            "(%s +- x%%), a range (lo .. hi), or tag it "
                            "{src: datasheet} if it is a guaranteed limit"
                            % (s, ln, s)})
        elif r["code"] == "validity":
            acts.append({"kind": "validity",
                         "text": "operating point leaves a model's valid domain: "
                                 + r["msg"]})
        elif r["code"] == "nonmonotone":
            acts.append({"kind": "monotonicity",
                         "text": "corner analysis is not conclusive here; lean on "
                                 "the Monte Carlo percentiles, or sweep %s to "
                                 "locate the interior extreme"
                                 % ", ".join(r["symbols"])})
        elif r["code"] == "sampled":
            acts.append({"kind": "scale",
                         "text": "reduce the independent group count (declare "
                                 "matched parts with {lot: ...}) to bring the "
                                 "corner set back inside exhaustive range"})
        elif r["code"] == "faults":
            acts.append({"kind": "faults",
                         "text": "guard the arithmetic - some corner divides by "
                                 "zero or leaves a function's domain"})
    if claim["status"] == "FAIL":
        for iv in ivs:
            if iv["binding_claim"] != claim["cid"]:
                continue
            if iv["gain_half"] and iv["gain_half"] > 0.005:
                acts.append({
                    "kind": "tighten",
                    "text": "halving %s's tolerance moves measured yield "
                            "%.1f%% -> %.1f%% (re-simulated)"
                            % (iv["label"], 100 * iv["yield_now"],
                               100 * iv["yield_half_tol"])})
        if claim["contributors"]:
            top = claim["contributors"][0]
            acts.append({
                "kind": "attribute",
                "text": "%s alone accounts for %.0f%% of the spread in this "
                        "claim - fixing anything else first is wasted effort"
                        % (top["label"], top["share_pct"])})
        acts.append({"kind": "requirement",
                     "text": "if the hardware cannot be improved, the requirement "
                             "itself must move - and that is a spec change, not a "
                             "verification result"})
    elif claim["status"] == "PASS" and claim["margin"] is not None \
            and claim["margin"] < THIN_MARGIN:
        acts.append({"kind": "thin",
                     "text": "margin is only %.1f%% - it will not survive a "
                             "second-source part or a hotter enclosure"
                             % (100 * claim["margin"])})
    return acts


# ==========================================================================
# Derating table
# ==========================================================================

def derating_table(graph, claims):
    """Applied stress vs rated limit vs derating factor vs remaining margin."""
    rows = []
    by_cid = {c["cid"]: c for c in claims}
    for c in graph.claims:
        if c.kind != "derate":
            continue
        row = by_cid.get(c.cid)
        if not row:
            continue
        frac = _safe(lambda: c._frac_fn(graph.nominal_env)) if c._frac_fn else 1.0
        rated = _safe(lambda: c._rhs_fn(graph.nominal_env))
        dim = graph.dim_of(c.lhs_ast, c.lineno)
        unit = row["unit"]
        rows.append({
            "cid": c.cid, "policy": c.name or "derate", "lineno": c.lineno,
            "applied_nominal_str": row["lhs_nominal_str"],
            "applied_wc_str": row["lhs_wc_hi_str"],
            "rated_str": _fmt(rated, dim, unit),
            "derating_factor": frac,
            "limit_str": row["limit_hi_str"],
            "utilization": row["utilization"],
            "margin": row["margin"],
            "margin_str": row["margin_abs_str"],
            "status": row["status"],
            "note": c.note,
        })
    return rows


# ==========================================================================
# Requirements view
# ==========================================================================

def requirements(graph, claims):
    """The claim set restated as a requirements register."""
    out = []
    for row in claims:
        out.append({
            "id": row["cid"],
            "requirement": row["note"] or row["src"],
            "expression": row["src"],
            "required": _req_str(row),
            "calculated": "%s … %s" % (row["lhs_wc_lo_str"], row["lhs_wc_hi_str"]),
            "status": row["status"],
            "margin": row["margin"],
            "yield": row["yield"],
        })
    return out


def _req_str(row):
    lo, hi = row["limit_lo_str"], row["limit_hi_str"]
    if lo and hi:
        return "%s … %s" % (lo, hi)
    if hi:
        return "< %s" % hi
    if lo:
        return "> %s" % lo
    return "—"


# ==========================================================================
# Sweeps
# ==========================================================================

def _to_display(si_vals, unit):
    if not unit:
        return list(si_vals), None
    try:
        return [U.from_si(v, unit)[0] for v in si_vals], U._disp(unit)
    except Exception:
        return list(si_vals), None


def _scale_only(si_vals, unit):
    if not unit:
        return list(si_vals)
    try:
        from .parser import eval_unit_string
        scale, _, _ = eval_unit_string(unit)
        return [v / scale for v in si_vals]
    except Exception:
        return list(si_vals)


def sweeps(graph, ctx, space):
    """Parametric sweeps with a locally-recomputed +/-3 sigma band, so the
    band widens where the design is actually more sensitive."""
    from .engine import _static_eval
    out = []
    for s in graph.sweeps:
        lo, hi = _static_eval(s.lo_ast), _static_eval(s.hi_ast)
        unit = graph.units.get(s.var)
        base = space.nominal()
        others = [n for n in space.names if n != s.var]
        xs = []
        ys = {t: [] for t in s.targets}
        sig = {t: [] for t in s.targets}
        step = max(1, s.steps // 12)
        cache = {}
        for i in range(s.steps):
            x = lo + (hi - lo) * i / (s.steps - 1)
            vals = dict(base)
            vals[s.var] = x
            env = ctx.try_run(vals)
            if env is None:
                continue
            xs.append(x)
            for t in s.targets:
                ys[t].append(env[t])
            if i % step == 0 or i == s.steps - 1:
                loc = {}
                for t in s.targets:
                    fn = graph.compiled[t]
                    sens = _sens_at(ctx, space, fn, others, vals)
                    loc[t] = rss_sigma(space, sens)[0]
                cache[len(xs) - 1] = loc
            for t in s.targets:
                sig[t].append(None)
        # linear interpolation of the band between recomputed anchors
        keys = sorted(cache)
        for t in s.targets:
            for j in range(len(xs)):
                sig[t][j] = _interp(keys, cache, t, j)
        xs_d, x_unit = _to_display(xs, unit)
        targets = []
        for t in s.targets:
            t_unit = graph.units.get(t)
            ys_d, y_unit = _to_display(ys[t], t_unit)
            targets.append({"name": t, "unit": y_unit or U.dim_str(graph.dims[t]),
                            "ys": ys_d, "sigma": _scale_only(sig[t], t_unit)})
        out.append({"var": s.var, "unit": x_unit, "xs": xs_d, "targets": targets,
                    "x_label": "%s (%s)" % (s.var, x_unit or ""), "src": s.src})
    return out


def _sens_at(ctx, space, fn, inputs, at):
    out = {}
    for name in inputs:
        h = space.step(name)
        up, dn = dict(at), dict(at)
        up[name] = at[name] + h
        dn[name] = at[name] - h
        eu, ed = ctx.try_run(up), ctx.try_run(dn)
        if eu is None or ed is None:
            continue
        vu, vd = _safe(lambda: fn(eu)), _safe(lambda: fn(ed))
        if vu is None or vd is None:
            continue
        out[name] = ((vu - vd) / (2 * h)) * space.sigma(name)
    return out


def _interp(keys, cache, t, j):
    if not keys:
        return 0.0
    if j <= keys[0]:
        return cache[keys[0]][t]
    if j >= keys[-1]:
        return cache[keys[-1]][t]
    for a, b in zip(keys, keys[1:]):
        if a <= j <= b:
            f = (j - a) / (b - a) if b > a else 0.0
            return cache[a][t] * (1 - f) + cache[b][t] * f
    return cache[keys[-1]][t]


# ==========================================================================
# Provenance
# ==========================================================================

def _canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def component_dataset_hash():
    """Hash of the built-in engineering dataset: E-series tables, function
    signatures, validity domains, physical constants.  It changes when the
    science changes, which is exactly when a stored result stops being
    reproducible."""
    payload = {
        "eseries": {k: v for k, v in F.SERIES.items()},
        "funcs": sorted((k, e["sig"]) for k, e in F.REGISTRY.items()),
        "validity": sorted(F.VALIDITY.keys()),
        "constants": sorted((k, repr(v[0])) for k, v in F.CONSTANTS.items()),
    }
    return hashlib.sha256(_canon(payload).encode()).hexdigest()


def _attach_provenance(graph, results):
    model_hash = hashlib.sha256(graph.source.encode()).hexdigest()
    ds_hash = component_dataset_hash()
    config = {
        "mc_runs": graph.meta.get("mc", MC_DEFAULT),
        "seed": graph.meta.get("seed", 1),
        "wc_enum_limit": WC_ENUM_LIMIT,
        "wc_sample_corners": WC_SAMPLE_CORNERS,
        "solver": SOLVER,
        "engine": ENGINE_VERSION,
    }
    imported_hashes = getattr(graph, "imported_hashes", {})
    digest = _canon({
        "config": config, "model": model_hash, "dataset": ds_hash,
        "verdict": results["verdict"],
        "imported": sorted(imported_hashes.items()),
        "claims": [(c["cid"], c["status"],
                    round(c["yield"], 6) if c["yield"] is not None else None)
                   for c in results["claims"]],
        "yield": (round(results["overall_yield"], 6)
                  if results["overall_yield"] is not None else None),
    })
    results["provenance"] = {
        "model_hash": model_hash,
        "dataset_hash": ds_hash,
        "analysis_hash": hashlib.sha256(digest.encode()).hexdigest(),
        "imported_hashes": imported_hashes,
        "config": config,
        "seed": config["seed"],
        "engine": ENGINE_VERSION,
        "solver": SOLVER,
        "revision": str(graph.meta.get("rev", "-")),
        "project": graph.meta.get("title", "Untitled"),
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


# ==========================================================================
# Top level
# ==========================================================================

def analyze(graph):
    ctx = EvalCtx(graph)
    space = graph.space
    nominal_env = ctx.run(space.nominal())

    validity = check_validity(graph, ctx, space)
    validity_by_symbol = {}
    for v in validity:
        validity_by_symbol.setdefault(v["owner"], []).append(v)

    judges = [claim_judge(graph, c) for c in graph.claims]
    mc = monte_carlo(graph, ctx, space, judges=judges)

    claims = [judge_claim(graph, ctx, space, c, i, nominal_env, mc,
                          validity_by_symbol)
              for i, c in enumerate(graph.claims)]

    ivs = interventions(graph, ctx, space, claims, mc)
    for row in claims:
        row["actions"] = corrective_actions(graph, row, ivs)

    # graph.derived holds every non-toleranced declaration; constants are
    # reported separately so the DERIVED table stays what an engineer means
    # by it - results, not restated inputs.
    derived = [_derived_row(graph, ctx, space, d, nominal_env, mc)
               for d in graph.derived
               if graph.kind.get(d.name) == "derived"]

    inputs_table = [_input_row(graph, space, n) for n in space.names]
    constants_table = [_constant_row(graph, nominal_env, d) for d in graph.decls
                       if graph.kind.get(d.name) == "constant"]

    exports = {}
    for exp in getattr(graph, "exports", []):
        row = next((r for r in derived if r["name"] == exp.name), None)
        if not row:
            row = next((r for r in inputs_table if r["name"] == exp.name), None)
        if not row:
            row = next((r for r in constants_table if r["name"] == exp.name), None)
        if not row:
            continue

        b_kind = exp.bound_kind
        nom_val = row.get("nominal")
        if b_kind == "worst_case":
            lo_val = row.get("wc_lo", nom_val)
            hi_val = row.get("wc_hi", nom_val)
            is_pass = (row.get("wc_lo") is not None and not row.get("unbounded_leaves"))
        elif b_kind == "rss_3sigma":
            sig = row.get("rss_sigma") or (abs(nom_val) * 0.01 if nom_val else 0.0)
            lo_val = (nom_val - 3 * sig) if nom_val is not None else None
            hi_val = (nom_val + 3 * sig) if nom_val is not None else None
            is_pass = (not row.get("unbounded_leaves"))
        elif b_kind == "mc_p99":
            lo_val = row.get("mc_p1", nom_val)
            hi_val = row.get("mc_p99", nom_val)
            is_pass = (row.get("mc_p1") is not None and not row.get("unbounded_leaves"))
        else:
            lo_val = hi_val = nom_val
            is_pass = True

        raw_dim = graph.dims.get(exp.name, U.DIMLESS)
        exports[exp.name] = {
            "name": exp.name,
            "bound_kind": b_kind,
            "nominal": nom_val,
            "lo": lo_val,
            "hi": hi_val,
            "sigma": row.get("rss_sigma") or row.get("mc_sigma", 0.0),
            "status": "PASS" if is_pass else "UNKNOWN",
            "unit": row.get("unit"),
            "dim": raw_dim,
            "dim_str": U.dim_str(raw_dim),
            "note": exp.note,
        }

    results = {
        "engine": ENGINE_VERSION,
        "solver": SOLVER,
        "meta": graph.meta,
        "inputs": inputs_table,
        "constants": constants_table,
        "derived": derived,
        "exports": exports,
        "claims": claims,
        "requirements": requirements(graph, claims),
        "derating": derating_table(graph, claims),
        "validity": validity,
        "interventions": ivs,
        "sweeps": sweeps(graph, ctx, space),
        "correlation": _correlation_summary(space),
        "mc_runs": mc["runs"],
        "mc_evaluated": mc["evaluated"],
        "mc_errors": mc["faults"],
        "overall_yield": mc["overall_yield"],
        "failure_probability": mc["failure_probability"],
        "wc_method": _wc_method(space),
        "eval_faults": ctx.faults,
    }
    results["verdict"] = _verdict(claims)
    results["counts"] = _counts(claims)
    results["health"] = _health(claims, mc)
    results["lints"] = graph.lints
    results["prose"] = [{"lineno": ln, "text": t} for ln, t in graph.prose]

    from .redteam import run_redteam
    results["redteam"] = run_redteam(graph, ctx, space, results)

    _attach_provenance(graph, results)
    return results


def _verdict(claims):
    if not claims:
        return "NO CLAIMS"
    if any(c["status"] == "FAIL" for c in claims):
        return "FAIL"
    if any(c["status"] == "UNKNOWN" for c in claims):
        return "UNKNOWN"
    return "PASS"


def _counts(claims):
    return {
        "total": len(claims),
        "pass": sum(1 for c in claims if c["status"] == "PASS"),
        "fail": sum(1 for c in claims if c["status"] == "FAIL"),
        "unknown": sum(1 for c in claims if c["status"] == "UNKNOWN"),
    }


def _wc_method(space):
    n = len(space)
    if n == 0:
        return "no toleranced inputs - nominal only"
    if n <= WC_ENUM_LIMIT:
        return ("exhaustive corner enumeration, %d corners over %d correlation "
                "group%s" % (1 << n, n, "" if n == 1 else "s"))
    return ("sampled corners (%d of 2^%d) - not exhaustive, so a clean result "
            "is UNKNOWN rather than PASS" % (WC_SAMPLE_CORNERS, n))


def _correlation_summary(space):
    groups = []
    for g in space.group_names:
        members = space.groups[g]
        if len(members) > 1:
            groups.append({"name": g.lstrip("="), "members": members})
    return {"n_inputs": len(space.names), "n_groups": len(space),
            "correlated_groups": groups}


def _health(claims, mc):
    judged = [c for c in claims if c["margin"] is not None]
    binding = min(judged, key=lambda c: c["margin"]) if judged else None
    return {
        "binding_claim": binding["cid"] if binding else None,
        "binding_margin": binding["margin"] if binding else None,
        "min_margin": binding["margin"] if binding else None,
        "contributors": binding["contributors"] if binding else [],
        "overall_yield": mc["overall_yield"],
        "failure_probability": mc["failure_probability"],
    }


def _input_row(graph, space, name):
    s = space.specs[name]
    dim, unit = graph.dims[name], graph.units.get(name)
    d = graph.by_name[name]
    tags = d.tags or {}
    return {
        "name": name, "lineno": d.lineno, "kind": "input",
        "nominal": s["nominal"], "lo": s["lo"], "hi": s["hi"],
        "sigma": space.sigma(name), "dist": s["dist"],
        "group": space.group_of[name],
        "correlated": len(space.groups[space.group_of[name]]) > 1,
        "co_members": [m for m in space.groups[space.group_of[name]] if m != name],
        "nominal_str": U.eng_format(s["nominal"], dim, unit),
        "lo_str": U.eng_format(s["lo"], dim, unit),
        "hi_str": U.eng_format(s["hi"], dim, unit),
        "sigma_str": U.eng_format(space.sigma(name), dim, unit),
        "tol_str": _tol_str(s),
        "src": graph.src_tag.get(name), "ref": tags.get("ref"),
        "cond": tags.get("cond"), "part": tags.get("part"),
        "note": d.note, "bounded": True,
        "ratings": {k: U.eng_format(v[0], v[1], v[2])
                    for (sym, k), v in graph.meta_values.items() if sym == name},
    }


def _constant_row(graph, env, d):
    dim, unit = graph.dims[d.name], graph.units.get(d.name)
    tags = d.tags or {}
    return {
        "name": d.name, "lineno": d.lineno, "kind": "constant",
        "value": env[d.name],
        "value_str": U.eng_format(env[d.name], dim, unit),
        "src": graph.src_tag.get(d.name), "ref": tags.get("ref"),
        "cond": tags.get("cond"), "note": d.note,
        "bounded": graph.bounded.get(d.name, False),
        "ratings": {k: U.eng_format(v[0], v[1], v[2])
                    for (sym, k), v in graph.meta_values.items() if sym == d.name},
    }


def _tol_str(s):
    """How the spread was declared.

    An operating envelope (`lo .. hi`) is not a tolerance: it is a range the
    design must work across, and reporting it as "±29%" invites someone to
    read a deliberate operating condition as component uncertainty.
    """
    if s.get("envelope"):
        return "envelope"
    n, lo, hi = s["nominal"], s["lo"], s["hi"]
    if n != 0 and abs((hi - n) - (n - lo)) < 1e-12 * max(abs(hi), abs(lo), 1e-300):
        rel = (hi - n) / abs(n)
        if 1e-12 < abs(rel) < 1:
            return "±%s%%" % U._sig(rel * 100, 3)
        if rel == 0:
            return "exact"
    return "range"


def _derived_row(graph, ctx, space, d, nominal_env, mc):
    name = d.name
    dim, unit = graph.dims[name], graph.units.get(name)
    fn = graph.compiled[name]
    cone = graph.leaves_of([name])
    tol_inputs = [n for n in space.names if n in cone]
    groups = space.groups_for(tol_inputs)
    lo, hi, exhaustive, faults, interior = corner_extremes(
        ctx, space, fn, groups, scale=abs(nominal_env[name]))
    sens = sensitivities(ctx, space, fn, tol_inputs)
    sigma, contributors = attribute(space, sens)
    st = mc["stats"].get(name)
    row = {
        "name": name, "lineno": d.lineno, "note": d.note, "kind": "derived",
        "nominal": nominal_env[name],
        "nominal_str": U.eng_format(nominal_env[name], dim, unit),
        "dim": U.dim_str(dim), "unit": unit,
        "wc_lo": lo, "wc_hi": hi,
        "wc_lo_str": _fmt(lo, dim, unit), "wc_hi_str": _fmt(hi, dim, unit),
        "wc_exhaustive": exhaustive,
        "wc_interior": interior,
        "rss_sigma": sigma, "rss_sigma_str": _fmt(sigma, dim, unit),
        "rss_lo_str": _fmt(nominal_env[name] - 3 * sigma, dim, unit),
        "rss_hi_str": _fmt(nominal_env[name] + 3 * sigma, dim, unit),
        "contributors": [dict(r, share_pct=100 * r["share"])
                         for r in contributors if r["share"] >= 0.001][:8],
        "unbounded_leaves": graph.unbounded_leaves([name]),
        "depends_on": sorted(cone),
        "faults": faults,
    }
    if st:
        row.update(
            mc_mean=st["mean"], mc_sigma=st["sigma"],
            mc_mean_str=_fmt(st["mean"], dim, unit),
            mc_sigma_str=_fmt(st["sigma"], dim, unit),
            mc_min_str=_fmt(st["min"], dim, unit),
            mc_max_str=_fmt(st["max"], dim, unit),
            mc_p01_str=_fmt(st["p01"], dim, unit),
            mc_p1_str=_fmt(st["p1"], dim, unit),
            mc_p50_str=_fmt(st["p50"], dim, unit),
            mc_p99_str=_fmt(st["p99"], dim, unit),
            mc_p999_str=_fmt(st["p999"], dim, unit),
            hist=st["hist"])
    return row
