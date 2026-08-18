"""
Dependency and provenance tracing.

Selecting a result should answer, without leaving the tool: where did this
number come from, what does it rest on, how much of its uncertainty comes
from each branch, and which parts of that chain are things somebody assumed
rather than things somebody knows.

    Tj = 117 degC
     ├── Tamb   10 .. 55 degC      spec       33.1%
     └── P_ldo  198 mW ± 12%                  66.9%
          ├── Vin    5 V ±3%       datasheet  11.2%
          ├── Vout   3.3 V ±1.5%   datasheet   4.4%
          └── Iload  120 .. 220 mA spec       51.3%

The share on each branch is the fraction of the root's variance contributed
by the leaves beneath it.  Where a correlation group straddles two branches
the split is approximate - correlated contributions add linearly rather than
in quadrature, so they cannot be attributed to one branch alone - and the
trace says so rather than pretending otherwise.
"""

from . import units as U
from .engine import free_symbols
from .analysis import EvalCtx, sensitivities, rss_sigma


def build_trace(graph, symbol, max_depth=8):
    if symbol not in graph.by_name:
        return {"error": "unknown symbol %r" % symbol}

    ctx = EvalCtx(graph)
    space = graph.space
    env = ctx.run(space.nominal())

    root_leaves = graph.leaves_of([symbol])
    tol_inputs = [n for n in space.names if n in root_leaves]
    sens = {}
    total_var = 0.0
    if symbol in graph.compiled and tol_inputs:
        sens = sensitivities(ctx, space, graph.compiled[symbol], tol_inputs)
        sigma, _ = rss_sigma(space, sens)
        total_var = sigma * sigma

    straddling = _straddling_groups(graph, space, symbol)

    node = _node(graph, space, env, symbol, sens, total_var, set(), 0, max_depth)
    node["straddling_groups"] = straddling
    node["dependents"] = _dependents(graph, symbol)
    node["assumption_count"] = sum(
        1 for s in root_leaves if not graph.bounded.get(s, True))
    return node


def _node(graph, space, env, name, sens, total_var, seen, depth, max_depth):
    d = graph.by_name.get(name)
    kind = graph.kind.get(name, "derived")
    dim = graph.dims.get(name)
    unit = graph.units.get(name)
    tags = (d.tags or {}) if d else {}

    leaves = graph.leaves_of([name]) if name in graph.by_name else {name}
    share = _share(space, sens, leaves, total_var)

    out = {
        "symbol": name,
        "kind": kind,
        "lineno": d.lineno if d else None,
        "value": env.get(name),
        "value_str": U.eng_format(env[name], dim, unit) if name in env else "—",
        "unit": unit,
        "dim": U.dim_str(dim) if dim else None,
        "src": graph.src_tag.get(name),
        "ref": tags.get("ref"),
        "cond": tags.get("cond"),
        "part": tags.get("part"),
        "note": d.note if d else None,
        "bounded": graph.bounded.get(name, True),
        "share": share,
        "share_pct": 100 * share if share is not None else None,
        "expression": _expr_text(d) if d else None,
        "children": [],
        "truncated": False,
    }
    if kind == "input":
        s = space.specs[name]
        out.update(
            lo_str=U.eng_format(s["lo"], dim, unit),
            hi_str=U.eng_format(s["hi"], dim, unit),
            dist=s["dist"],
            envelope=bool(s.get("envelope")),
            group=space.group_of[name],
            co_members=[m for m in space.groups[space.group_of[name]]
                        if m != name],
            sigma_str=U.eng_format(space.sigma(name), dim, unit))
    if kind == "derived" and d is not None and d.ast is not None:
        if depth >= max_depth:
            out["truncated"] = True
            return out
        if name in seen:
            out["truncated"] = True
            return out
        seen = seen | {name}
        refs = [s for s in sorted(free_symbols(d.ast)) if s in graph.by_name]
        out["children"] = [
            _node(graph, space, env, r, sens, total_var, seen, depth + 1, max_depth)
            for r in refs]
        out["children"].sort(key=lambda c: -(c["share"] or 0))
    return out


def _share(space, sens, leaves, total_var):
    """Fraction of the root's variance contributed by these leaves."""
    if not total_var or not sens:
        return None
    acc = 0.0
    for g in space.group_names:
        members = [m for m in space.groups[g] if m in leaves]
        if not members:
            continue
        s = sum(sens.get(m, 0.0) for m in members)
        acc += s * s
    return min(1.0, acc / total_var)


def _straddling_groups(graph, space, symbol):
    """Correlation groups whose members enter the root through different
    branches - the case where per-branch attribution is not exact."""
    d = graph.by_name.get(symbol)
    if d is None or d.ast is None or graph.kind.get(symbol) != "derived":
        return []
    branches = [graph.leaves_of([r]) for r in sorted(free_symbols(d.ast))
                if r in graph.by_name]
    out = []
    for g in space.group_names:
        members = set(space.groups[g])
        if len(members) < 2:
            continue
        hit = sum(1 for b in branches if members & b)
        if hit > 1:
            out.append({"group": g.lstrip("="), "members": sorted(members)})
    return out


def _dependents(graph, symbol):
    """What would be invalidated if this value changed."""
    out = []
    for d in graph.decls:
        if d.ast is not None and symbol in free_symbols(d.ast):
            out.append({"symbol": d.name, "lineno": d.lineno,
                        "kind": graph.kind.get(d.name)})
    for c in graph.claims:
        if symbol in c._deps:
            out.append({"symbol": c.cid, "lineno": c.lineno, "kind": "claim",
                        "src": c.src})
    return out


def _expr_text(d):
    if d.src and "=" in d.src:
        return d.src.split("=", 1)[1].strip()
    return d.src


def render_tree(node, lines=None, prefix="", branch=""):
    """ASCII rendering, for the terminal report and as a fallback view."""
    lines = lines if lines is not None else []
    share = ("%5.1f%%" % node["share_pct"]) if node["share_pct"] is not None else "     "
    detail = node["value_str"]
    if node["kind"] == "input":
        detail = "%s .. %s" % (node["lo_str"], node["hi_str"])
    label = prefix + branch + node["symbol"]
    flag = "" if node.get("bounded", True) else "   <- UNBOUNDED"
    trunc = "  …" if node.get("truncated") else ""
    lines.append("%-34s %-24s %-11s %s%s%s"
                 % (label, detail, node.get("src") or "", share, flag, trunc))
    kids = node.get("children") or []
    child_prefix = prefix + ("" if not branch else
                             ("    " if branch.startswith("└") else "│   "))
    for i, k in enumerate(kids):
        render_tree(k, lines, child_prefix,
                    "└── " if i == len(kids) - 1 else "├── ")
    return lines
