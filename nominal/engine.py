"""
The verification engine.

A sheet is compiled into a dependency graph of inputs (quantities with
tolerance/range/distribution) and derived quantities (pure functions of
inputs).  Claims - assertions and derating checks - are predicates over that
graph.  The engine then proves or refutes every claim four independent ways:

  nominal      everything at its declared centre value
  worst-case   exhaustive corner enumeration of the toleranced inputs
  RSS          first-order propagation via finite-difference sensitivities
  Monte Carlo  seeded sampling of the declared distributions

and emits a Design Verification Record carrying enough provenance (model
hash, component-dataset hash, analysis hash, seed, engine version) that any
reviewer can regenerate the identical result bit for bit.

Every run is therefore automatically a *prediction record*: when a physical
build is measured later, the measurement pairs against these predictions and
the residual feeds the calibration layer (store.py).
"""

import ast as pyast
import math
import re

from . import units as U
from . import funcs as F
from .parser import (Parser, ParseError, tokenize, parse_expression,
                     eval_unit_string, node_col, strip_cols,
                     TOK_NAME, TOK_OP, TOK_NUM, TOK_END, TOK_STR)
from .version import ENGINE_VERSION, SOLVER


WC_ENUM_LIMIT = 13          # exhaustive corner enumeration up to 2^13 corners
WC_SAMPLE_CORNERS = 4096    # random corner samples beyond that
MC_DEFAULT = 20000
MC_MAX = 200000


class SheetError(Exception):
    """A problem in the sheet, located as precisely as the parser can manage.

    Line numbers alone are not enough once expressions get long: a dimension
    error in the third argument of a nested call should point at that
    argument, not at the whole line.
    """

    def __init__(self, msg, lineno=None, col=None, source_line=None):
        super().__init__(msg)
        self.msg = msg
        self.lineno = lineno
        self.col = col
        self.source_line = source_line

    def where(self):
        if self.lineno is None:
            return ""
        return "line %d" % self.lineno if self.col is None \
            else "line %d, column %d" % (self.lineno, self.col + 1)

    def caret(self):
        """The offending source line with a caret under the problem."""
        if not self.source_line or self.col is None:
            return None
        col = max(0, min(self.col, len(self.source_line)))
        return "%s\n%s^" % (self.source_line.rstrip(), " " * col)

    def __str__(self):
        w = self.where()
        return "%s: %s" % (w, self.msg) if w else self.msg


# ==========================================================================
# Statement parsing
# ==========================================================================

# --------------------------------------------------------------------------
# Value provenance.  A number in an engineering model is not just a number -
# it matters enormously whether it came from a datasheet guarantee, a
# requirement, a measurement, or somebody's judgement.  The engine treats
# these differently when deciding whether a claim can be established at all.
# --------------------------------------------------------------------------

SRC_DATASHEET = "datasheet"    # a manufacturer guarantee: bounded by contract
SRC_SPEC = "spec"              # a requirement we impose: bounded by definition
SRC_MEASURED = "measured"      # empirical observation: needs its own uncertainty
SRC_ASSUMPTION = "assumption"  # engineering judgement: unbounded until stated
SRC_GIVEN = "given"            # untagged user value: treated as an assumption
SRC_CONTRACT = "contract"      # cross-sheet contract guarantee

SOURCES = (SRC_DATASHEET, SRC_SPEC, SRC_MEASURED, SRC_ASSUMPTION, SRC_GIVEN, SRC_CONTRACT)

# Tags whose value is a bare word rather than a physical quantity.
TAG_KEYS = ("src", "ref", "cond", "lot", "part", "dielectric", "case", "class", "bound", "required")

# Sources that carry their own bound even without an explicit tolerance.
BOUNDED_SOURCES = (SRC_DATASHEET, SRC_SPEC, SRC_CONTRACT)

RATING_KEYS = ("pmax", "vmax", "imax", "tjmax", "tmax", "absmax", "prated",
               "vrated", "irated", "trated", "isat", "vgsmax", "vdsmax")


def _validate_tags(tags, lineno):
    src = tags.get("src")
    if src is not None and src not in SOURCES:
        raise SheetError(
            "unknown src %r - use one of: %s" % (src, ", ".join(SOURCES)), lineno)


DECL_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.+)$")
META_RE = re.compile(r"^\s*@([A-Za-z_]+)\s*(.*)$")

KEYWORDS = ("assert", "derate", "sweep", "export", "import")


class _Node:
    """Base for parsed statements.

    These deliberately define no __eq__/__hash__. They are mutable graph
    nodes with identity semantics - the same declaration written twice is two
    distinct declarations, at two lines, that the engine must report on
    separately. Value equality would silently merge them and would also make
    them unhashable-by-default in the dict lookups the graph relies on. A
    readable __repr__ is what was actually missing.
    """

    def __repr__(self):
        bits = []
        for k in ("name", "cid", "kind", "var", "lineno", "remote_name", "local_name", "bound_kind"):
            v = getattr(self, k, None)
            if v is not None:
                bits.append("%s=%r" % (k, v))
        return "<%s %s>" % (type(self).__name__, " ".join(bits))


class Decl(_Node):
    __slots__ = ("name", "ast", "tol", "dist", "meta", "unit", "lineno",
                 "src", "is_input", "range_si", "note", "tags")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class ExportDecl(_Node):
    __slots__ = ("name", "bound_kind", "note", "lineno", "src")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class ImportDecl(_Node):
    __slots__ = ("remote_name", "local_name", "path", "required_bound", "note", "lineno", "src")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class Claim(_Node):
    """An assert or derate statement - the central object of the system."""
    __slots__ = ("kind", "cid", "lineno", "src", "note",
                 "lhs_ast", "op", "rhs_ast", "lo_ast", "hi_ast",
                 "frac", "name",
                 "_lhs_fn", "_rhs_fn", "_lo_fn", "_hi_fn", "_frac_fn", "_deps")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class Sweep(_Node):
    __slots__ = ("var", "lo_ast", "hi_ast", "steps", "targets", "lineno", "src")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def parse_sheet(source):
    """Parse sheet text into (meta, decls, claims, sweeps, prose, lints, exports, imports)."""
    meta = {"title": "Untitled design", "rev": "1", "mc": MC_DEFAULT, "seed": 1}
    decls, claims, sweeps, prose = [], [], [], []
    exports, imports = [], []
    lints = []
    order = {}

    for lineno, raw in enumerate(source.splitlines(), 1):
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(">"):
            prose.append((lineno, stripped[1:].strip()))
            continue

        m = META_RE.match(stripped)
        if m:
            key, val = m.group(1).lower(), m.group(2).strip()
            if key in ("mc", "seed"):
                try:
                    meta[key] = int(float(val))
                except ValueError:
                    raise SheetError("@%s needs an integer" % key, lineno)
                if key == "mc":
                    meta["mc"] = max(100, min(MC_MAX, meta["mc"]))
            else:
                meta[key] = val
            continue

        first = stripped.split(None, 1)[0]
        try:
            if first == "assert":
                claims.append(_parse_assert(line, lineno, order))
            elif first == "derate":
                claims.append(_parse_derate(line, lineno, order))
            elif first == "sweep":
                sweeps.append(_parse_sweep(line, lineno, order))
            elif first == "export":
                exports.append(_parse_export(line, lineno, order))
            elif first == "import":
                imp = _parse_import(line, lineno, order)
                imports.append(imp)
                order[imp.local_name] = len(decls) + len(imports)
            else:
                d = _parse_decl(line, lineno, order)
                if d.name in order:
                    raise SheetError("symbol %r is defined twice" % d.name, lineno)
                order[d.name] = len(decls) + len(imports)
                decls.append(d)
        except ParseError as e:
            raise SheetError(str(e.msg if hasattr(e, "msg") else e), lineno,
                             getattr(e, "col", None), raw)
        except U.UnknownUnit as e:
            raise SheetError("unknown unit %r" % str(e), lineno)

    _number_claims(claims)
    return meta, decls, claims, sweeps, prose, lints, exports, imports


def _number_claims(claims):
    for i, c in enumerate(claims, 1):
        c.cid = "%s%d" % ("A" if c.kind == "assert" else "D", i)


def _mk_parser(text, order, lineno, col_offset=0):
    return Parser(tokenize(text, col_offset), set(order.keys()), lineno)


def _parse_decl(text, lineno, order):
    m = DECL_RE.match(text)
    if not m:
        raise SheetError("cannot parse line - expected 'name = expression', "
                         "assert, derate, sweep, @directive or comment", lineno)
    name, rhs = m.group(1), m.group(2)
    rhs_at = m.start(2)
    if name in F.NUMFUNCS or name in F.CONSTANTS:
        raise SheetError("%r is a built-in name and cannot be redefined" % name, lineno)

    note = None
    p = _mk_parser(rhs, order, lineno, rhs_at)
    ast = p.parse_expr()

    tol = None
    dist = "uniform"
    rng = None
    unit_hint = _display_unit_of(ast)

    # range form:  a .. b
    if p.at_op(".."):
        p.next()
        hi = p.parse_expr()
        rng = (ast, hi)
        ast = None

    # tolerance:  +- x%   |  +- 50 mV
    if p.at_op("+-", "+/-", "±"):
        p.next()
        t = p.parse_expr()
        tol = t

    # distribution: ~normal ~uniform ~triangular
    if p.at_op("~"):
        p.next()
        t = p.next()
        if t.kind != TOK_NAME or t.val not in ("normal", "uniform", "triangular", "gauss"):
            raise SheetError("unknown distribution after '~' (use normal, "
                             "uniform or triangular)", lineno)
        dist = "normal" if t.val == "gauss" else t.val

    # metadata block {key: expr, ...}
    metadata = {}
    tags = {}
    if p.at_op("{"):
        p.next()
        while not p.at_op("}"):
            kt = p.next()
            if kt.kind != TOK_NAME:
                raise SheetError("metadata key must be an identifier", lineno)
            p.expect_op(":")
            vt = p.peek()
            nxt = p.peek(1)
            is_bare_tag = (vt.kind == TOK_NAME and
                           (nxt.kind == TOK_OP and nxt.val in (",", "}")))
            if vt.kind == TOK_STR:
                p.next()
                tags[kt.val] = vt.val
            elif is_bare_tag and kt.val in TAG_KEYS:
                p.next()
                tags[kt.val] = vt.val
            else:
                metadata[kt.val] = p.parse_expr()
            if p.at_op(","):
                p.next()
        p.expect_op("}")
        _validate_tags(tags, lineno)

    if p.peek().kind == TOK_STR:
        note = p.next().val
    if p.peek().kind != TOK_END:
        raise SheetError("unexpected trailing input %r after declaration"
                         % (p.peek().val,), lineno)

    return Decl(name=name, ast=ast, tol=tol, dist=dist, meta=metadata,
                unit=unit_hint, lineno=lineno, src=text, tags=tags,
                is_input=(tol is not None or rng is not None),
                range_si=rng, note=note)


def _display_unit_of(ast):
    if ast is None:
        return None
    if ast[0] == "num":
        return ast[3]
    if ast[0] == "conv":
        return ast[2]
    return None


def _parse_assert(text, lineno, order):
    m0 = re.match(r"^(\s*assert\s+)(.*)$", text)
    body = m0.group(2) if m0 else ""
    body_at = m0.start(2) if m0 else 0
    note = None
    if ":" in body:
        # a trailing  : "note"  (only if the colon is followed by a string)
        idx = body.rfind(":")
        tail = body[idx + 1:].strip()
        if tail.startswith('"'):
            note = tail.strip('"')
            body = body[:idx]

    p = _mk_parser(body, order, lineno, body_at)
    lhs = p.parse_expr()

    if p.at_name("in"):
        p.next()
        centre = p.parse_expr()
        if p.at_op(".."):
            p.next()
            hi = p.parse_expr()
            return Claim(kind="assert", lineno=lineno, src=text.strip(), note=note,
                         lhs_ast=lhs, op="range", lo_ast=centre, hi_ast=hi)
        if p.at_op("+-", "+/-", "±"):
            p.next()
            tol = p.parse_expr()
            return Claim(kind="assert", lineno=lineno, src=text.strip(), note=note,
                         lhs_ast=lhs, op="window", lo_ast=centre, hi_ast=tol)
        raise SheetError("assert ... in needs either 'lo .. hi' or 'centre +- tol'",
                         lineno)

    t = p.peek()
    if t.kind == TOK_OP and t.val in ("<", "<=", ">", ">=", "=="):
        op = p.next().val
        rhs = p.parse_expr()
        if p.peek().kind != TOK_END:
            raise SheetError("unexpected trailing input in assert", lineno)
        return Claim(kind="assert", lineno=lineno, src=text.strip(), note=note,
                     lhs_ast=lhs, op=op, rhs_ast=rhs)
    raise SheetError("assert needs a comparison (<, <=, >, >=, ==, in)", lineno)


def _parse_derate(text, lineno, order):
    m0 = re.match(r"^(\s*derate\s+)(.*)$", text)
    body = m0.group(2) if m0 else ""
    body_at = m0.start(2) if m0 else 0
    note = None
    m = re.search(r'"([^"]*)"\s*$', body)
    if m:
        note = m.group(1)
        body = body[:m.start()].rstrip().rstrip(":").rstrip()

    name = None
    m = re.search(r"\bas\s+([A-Za-z_][A-Za-z_0-9]*)\s*$", body)
    if m:
        name = m.group(1)
        body = body[:m.start()]

    p = _mk_parser(body, order, lineno, body_at)
    lhs = p.parse_expr()
    if not p.at_op("<", "<="):
        raise SheetError("derate needs '<': derate <expr> < [frac of] <limit> as name",
                         lineno)
    p.next()
    frac_ast = None
    first = p.parse_expr()
    if p.at_name("of"):
        p.next()
        frac_ast = first
        limit = p.parse_expr()
    else:
        limit = first
    if p.peek().kind != TOK_END:
        raise SheetError("unexpected trailing input in derate", lineno)
    return Claim(kind="derate", lineno=lineno, src=text.strip(), note=note,
                 lhs_ast=lhs, op="<", rhs_ast=limit, frac=frac_ast, name=name)


def _parse_sweep(text, lineno, order):
    m = re.match(r"^\s*sweep\s+([A-Za-z_][A-Za-z_0-9]*)\s+from\s+(.+?)\s+to\s+(.+?)"
                 r"\s+steps\s+(\d+)\s+of\s+(.+)$", text)
    if not m:
        raise SheetError("sweep syntax: sweep X from <lo> to <hi> steps N of Y[, Z]",
                         lineno)
    var, lo_s, hi_s, steps, targets_s = m.groups()
    lo = parse_expression(lo_s, set(order.keys()), lineno)
    hi = parse_expression(hi_s, set(order.keys()), lineno)
    targets = [t.strip() for t in targets_s.split(",") if t.strip()]
    return Sweep(var=var, lo_ast=lo, hi_ast=hi, steps=max(2, min(500, int(steps))),
                 targets=targets, lineno=lineno, src=text.strip())


EXPORT_RE = re.compile(
    r"^\s*export\s+([A-Za-z_][A-Za-z_0-9]*)"
    r"(?:\s+as\s+([A-Za-z_0-9]+))?"
    r"(?:\s*:\s*\"([^\"]*)\")?\s*$"
)

IMPORT_RE = re.compile(
    r"^\s*import\s+([A-Za-z_][A-Za-z_0-9]*)"
    r"(?:\s+as\s+([A-Za-z_][A-Za-z_0-9]*))?"
    r"\s+from\s+\"([^\"]+)\""
    r"(?:\s+require\s+([A-Za-z_0-9]+))?"
    r"(?:\s*:\s*\"([^\"]*)\")?\s*$"
)


def _parse_export(text, lineno, order):
    m = EXPORT_RE.match(text)
    if not m:
        raise SheetError("export syntax: export <name> [as worst_case|rss_3sigma|mc_p99] [: \"note\"]", lineno)
    name, bound_kind, note = m.groups()
    bound_kind = (bound_kind or "worst_case").lower()
    if bound_kind not in ("worst_case", "rss_3sigma", "mc_p99", "nominal"):
        raise SheetError("unknown bound kind %r - choose worst_case, rss_3sigma, mc_p99, or nominal" % bound_kind, lineno)
    return ExportDecl(name=name, bound_kind=bound_kind, note=note, lineno=lineno, src=text.strip())


def _parse_import(text, lineno, order):
    m = IMPORT_RE.match(text)
    if not m:
        raise SheetError("import syntax: import <remote> [as <local>] from \"<sheet.nom>\" [require worst_case|rss_3sigma|mc_p99] [: \"note\"]", lineno)
    remote, local, path, required, note = m.groups()
    local = local or remote
    if required:
        required = required.lower()
        if required not in ("worst_case", "rss_3sigma", "mc_p99", "nominal"):
            raise SheetError("unknown require bound %r - choose worst_case, rss_3sigma, mc_p99, or nominal" % required, lineno)
    return ImportDecl(remote_name=remote, local_name=local, path=path, required_bound=required, note=note, lineno=lineno, src=text.strip())


# ==========================================================================
# Static analysis: dimensions, dependencies, compilation
# ==========================================================================

def free_symbols(ast, acc=None):
    acc = acc if acc is not None else set()
    kind = ast[0]
    if kind == "sym":
        acc.add(ast[1])
    elif kind == "bin":
        free_symbols(ast[2], acc)
        free_symbols(ast[3], acc)
    elif kind == "neg":
        free_symbols(ast[1], acc)
    elif kind == "call":
        for a in ast[2]:
            free_symbols(a, acc)
    elif kind == "conv":
        free_symbols(ast[1], acc)
    elif kind == "attr":
        free_symbols(ast[1], acc)
    return acc


class Graph:
    """Compiled sheet: dimension-checked, topologically ordered, executable."""

    def __init__(self, meta, decls, claims, sweeps, prose, source, exports=(), imports=(), loader=None):
        self.meta = meta
        self.decls = list(decls)
        self.claims = claims
        self.sweeps = sweeps
        self.prose = prose
        self.source = source
        self.exports = list(exports)
        self.imports = list(imports)
        self.loader = loader
        self.imported_hashes = {}
        self.contract_violations = []
        self.by_name = {d.name: d for d in self.decls}
        self.dims = {}          # symbol -> dim
        self.units = {}         # symbol -> display unit hint
        self.compiled = {}      # symbol -> python fn(env)
        self.inputs = []        # ordered input Decls
        self.derived = []       # ordered derived Decls
        self.input_spec = {}    # name -> dict(nominal, lo, hi, sigma, dist)
        self.meta_values = {}   # (symbol, key) -> (si, dim, unit)
        self.kind = {}          # symbol -> "input" | "constant" | "derived"
        self.src_tag = {}       # symbol -> provenance tag
        self.bounded = {}       # symbol -> is this leaf bounded?
        self.space = None       # SampleSpace, built at the end of _analyze
        self.lints = []
        self._resolve_imports()
        self._analyze()

    def _resolve_imports(self):
        if not self.imports:
            return
        STRENGTH = {"worst_case": 3, "rss_3sigma": 2, "mc_p99": 1, "nominal": 0}
        for imp in self.imports:
            upstream_src = None
            if self.loader:
                try:
                    upstream_src = self.loader(imp.path) if callable(self.loader) else self.loader.get(imp.path)
                except Exception as ex:
                    raise SheetError("failed to load imported sheet %r: %s" % (imp.path, ex), imp.lineno)
            else:
                try:
                    with open(imp.path, encoding="utf-8") as f:
                        upstream_src = f.read()
                except OSError as ex:
                    raise SheetError("cannot read imported sheet %r: %s" % (imp.path, ex), imp.lineno)

            if not upstream_src:
                raise SheetError("imported sheet %r is empty or not found" % imp.path, imp.lineno)

            from .analysis import analyze
            upstream_g = build_graph(upstream_src, loader=self.loader)
            upstream_res = analyze(upstream_g)
            self.imported_hashes[imp.path] = upstream_res["provenance"]["analysis_hash"]

            exports = upstream_res.get("exports", {})
            if imp.remote_name not in exports:
                avail = ", ".join(exports.keys()) if exports else "none"
                raise SheetError(
                    "sheet %r does not export symbol %r (available exports: %s)"
                    % (imp.path, imp.remote_name, avail),
                    imp.lineno)

            exp = exports[imp.remote_name]
            req_bound = (imp.required_bound or exp["bound_kind"]).lower()
            exp_bound = exp["bound_kind"].lower()
            exp_str = STRENGTH.get(exp_bound, 0)
            req_str = STRENGTH.get(req_bound, 0)
            contract_ok = True

            if exp_str < req_str:
                contract_ok = False
                msg = ("contract bound mismatch: '%s' from '%s' guarantees '%s' (strength %d), "
                       "but '%s' requires '%s' (strength %d)"
                       % (imp.remote_name, imp.path, exp_bound, exp_str,
                          imp.local_name, req_bound, req_str))
                self.contract_violations.append({
                    "symbol": imp.local_name,
                    "remote": imp.remote_name,
                    "path": imp.path,
                    "guaranteed": exp_bound,
                    "required": req_bound,
                    "msg": msg,
                    "lineno": imp.lineno,
                })
            elif exp.get("status") != "PASS":
                contract_ok = False
                msg = ("contract cannot be established: upstream export '%s' in '%s' resolved %s"
                       % (imp.remote_name, imp.path, exp.get("status")))
                self.contract_violations.append({
                    "symbol": imp.local_name,
                    "remote": imp.remote_name,
                    "path": imp.path,
                    "guaranteed": exp_bound,
                    "required": req_bound,
                    "msg": msg,
                    "lineno": imp.lineno,
                })

            nom_val = exp["nominal"]
            lo_val = exp["lo"]
            hi_val = exp["hi"]
            dim_val = exp.get("dim")
            if isinstance(dim_val, str) or dim_val is None:
                try:
                    from .parser import eval_unit_string
                    _, dim_val, _ = eval_unit_string(exp.get("unit") or "")
                except Exception:
                    dim_val = U.DIMLESS
            if dim_val is None:
                dim_val = U.DIMLESS
            unit_val = exp["unit"]

            half_w = (hi_val - lo_val) / 2.0 if hi_val is not None and lo_val is not None else 0.0
            tol_ast = ("num", half_w, dim_val, unit_val) if half_w > 0 else None

            tags = {
                "src": "contract",
                "ref": "%s#%s" % (imp.path, imp.remote_name),
                "bound": exp_bound,
            }
            if imp.required_bound:
                tags["required"] = imp.required_bound

            synth_decl = Decl(
                name=imp.local_name,
                ast=("num", nom_val, dim_val, unit_val),
                tol=tol_ast,
                dist="normal" if exp_bound == "rss_3sigma" else "uniform",
                meta={},
                unit=unit_val,
                lineno=imp.lineno,
                src=imp.src,
                is_input=True,
                range_si=(("num", lo_val, dim_val, unit_val), ("num", hi_val, dim_val, unit_val)) if lo_val is not None and hi_val is not None and lo_val != hi_val else None,
                note=imp.note,
                tags=tags,
            )

            self.decls.insert(0, synth_decl)
            self.by_name[imp.local_name] = synth_decl
            self.dims[imp.local_name] = dim_val
            self.units[imp.local_name] = unit_val
            self.kind[imp.local_name] = "input"
            self.src_tag[imp.local_name] = "contract"
            self.bounded[imp.local_name] = contract_ok

    # -- dimension inference ------------------------------------------------
    def _err(self, msg, lineno, node=None):
        return SheetError(msg, lineno, node_col(node) if node is not None else None,
                          self._line_text(lineno))

    def _line_text(self, lineno):
        if not lineno:
            return None
        lines = self.source.splitlines()
        return lines[lineno - 1] if 0 < lineno <= len(lines) else None

    def dim_of(self, ast, lineno):
        kind = ast[0]
        if kind == "num":
            return ast[2]
        if kind == "str":
            return F.STR
        if kind == "sym":
            name = ast[1]
            if name in self.dims:
                return self.dims[name]
            if name in F.CONSTANTS:
                return F.CONSTANTS[name][1]
            raise self._err("undefined symbol %r" % name, lineno, ast)
        if kind == "attr":
            base, key = ast[1], ast[2]
            if base[0] != "sym":
                raise SheetError("metadata access must be name.key", lineno)
            mk = (base[1], key)
            if mk not in self.meta_values:
                raise self._err("%s has no metadata key %r - declare it as "
                                "%s = ... {%s: <value>}" % (base[1], key, base[1], key),
                                lineno, ast)
            return self.meta_values[mk][1]
        if kind == "neg":
            return self.dim_of(ast[1], lineno)
        if kind == "conv":
            d = self.dim_of(ast[1], lineno)
            try:
                _, udim, _ = eval_unit_string(ast[2])
            except U.UnknownUnit as e:
                raise SheetError("unknown unit %r" % str(e), lineno)
            if d != udim:
                raise self._err(
                    "cannot convert [%s] to %r which is [%s]"
                    % (U.dim_str(d), ast[2], U.dim_str(udim)), lineno, ast)
            return d
        if kind == "bin":
            op, l, r = ast[1], ast[2], ast[3]
            dl, dr = self.dim_of(l, lineno), self.dim_of(r, lineno)
            if dl is F.STR or dr is F.STR:
                raise SheetError("strings cannot appear in arithmetic", lineno)
            if op in ("+", "-"):
                if dl != dr:
                    raise self._err(
                        "dimension mismatch: cannot %s [%s] and [%s]"
                        % ("add" if op == "+" else "subtract",
                           U.dim_str(dl), U.dim_str(dr)), lineno, ast)
                return dl
            if op == "*":
                return U.dim_mul(dl, dr)
            if op == "/":
                return U.dim_div(dl, dr)
            if op == "^":
                if dr != U.DIMLESS:
                    raise self._err("an exponent must be dimensionless", lineno, r)
                n = _static_value(r)
                if U.is_dimless(dl):
                    return U.DIMLESS
                if n is None:
                    raise SheetError(
                        "raising a dimensioned quantity to a non-constant power "
                        "is dimensionally undefined", lineno)
                return U.dim_pow(dl, n)
        if kind == "call":
            fname, args = ast[1], ast[2]
            if fname not in F.REGISTRY:
                near = _nearest_name(fname, F.REGISTRY.keys())
                hint = (" - did you mean %s()?" % near) if near else ""
                raise self._err("unknown function %r%s" % (fname, hint), lineno, ast)
            e = F.REGISTRY[fname]
            if not (e["min"] <= len(args) <= e["max"]):
                raise SheetError(
                    "%s() takes %s arguments, got %d - signature: %s"
                    % (fname, e["min"] if e["min"] == e["max"]
                       else "%d..%d" % (e["min"], e["max"]), len(args), e["sig"]),
                    lineno)
            adims = [self.dim_of(a, lineno) for a in args]
            try:
                return e["dims"](adims)
            except U.DimensionError as ex:
                # Point at the offending argument when the message names one.
                m = re.search(r"argument (\d+) of", str(ex))
                node = ast
                if m:
                    i = int(m.group(1)) - 1
                    if 0 <= i < len(args):
                        node = args[i]
                raise self._err("%s - signature: %s" % (ex, e["sig"]), lineno, node)
        raise SheetError("internal: unknown AST node %r" % kind, lineno)

    # -- compilation --------------------------------------------------------
    def compile_ast(self, node):
        """Compile a sheet expression to Python bytecode.

        This builds a Python *AST* directly rather than emitting source text
        and calling eval() on it. The distinction matters: a string-emitting
        compiler has a syntax-injection surface - if any identifier, unit or
        literal ever escapes its quoting, arbitrary code executes. Constructing
        `ast` nodes makes that class of bug unrepresentable, because a symbol
        name is a Constant node, not characters that could close a quote and
        open a call.

        The generated bytecode is identical to what the string path produced,
        so there is no performance cost - which matters, because Monte Carlo
        evaluates this chain up to 200,000 times per run and a tree-walking
        interpreter would be several times slower.
        """
        tree = pyast.Expression(body=_to_pyast(node))
        pyast.fix_missing_locations(tree)
        code = compile(tree, "<nominal>", "eval")
        consts = {k: v[0] for k, v in F.CONSTANTS.items()}
        metavals = {"%s.%s" % (s, k): v[0] for (s, k), v in self.meta_values.items()}
        fns = F.NUMFUNCS
        # No builtins are reachable: the only names bound are the four tables
        # below, and the compiler never emits a bare Name outside them.
        glb = {"__builtins__": {}}

        def fn(env, _code=code, _g=glb, _c=consts, _m=metavals, _f=fns):
            return eval(_code, _g, {"env": env, "C": _c, "M": _m, "F": _f})
        return fn

    # -- analysis pipeline --------------------------------------------------
    def _analyze(self):
        # metadata first: values must be static
        for d in self.decls:
            for key, mast in (d.meta or {}).items():
                try:
                    sdim = self.dim_of(mast, d.lineno) if not _uses_symbols(mast) else None
                except SheetError:
                    sdim = None
                if _uses_symbols(mast) or sdim is None:
                    raise SheetError(
                        "metadata %s.%s must be a literal quantity (it is part "
                        "of the component's rating, not a computed value)"
                        % (d.name, key), d.lineno)
                val = _static_eval(mast)
                self.meta_values[(d.name, key)] = (val, sdim, _display_unit_of(mast))

        for d in self.decls:
            if d.range_si is not None:
                lo_ast, hi_ast = d.range_si
                dlo = self.dim_of(lo_ast, d.lineno)
                dhi = self.dim_of(hi_ast, d.lineno)
                if dlo != dhi:
                    raise SheetError(
                        "range ends of %s have different dimensions [%s] and [%s]"
                        % (d.name, U.dim_str(dlo), U.dim_str(dhi)), d.lineno)
                if _uses_symbols(lo_ast) or _uses_symbols(hi_ast):
                    raise SheetError(
                        "range ends of %s must be literal quantities" % d.name,
                        d.lineno)
                self.dims[d.name] = dlo
                self.units[d.name] = _display_unit_of(lo_ast)
                lo, hi = _static_eval(lo_ast), _static_eval(hi_ast)
                if hi < lo:
                    lo, hi = hi, lo
                nominal = 0.5 * (lo + hi)
                # `lo .. hi` is an operating envelope - a range the design must
                # work across - not an uncertainty about one true value.
                self.input_spec[d.name] = _spec(nominal, lo, hi, d.dist,
                                                (d.tags or {}).get("lot"),
                                                envelope=True)
                self.inputs.append(d)
                continue

            dim = self.dim_of(d.ast, d.lineno)
            if dim is F.STR:
                raise SheetError("%s cannot be a bare string" % d.name, d.lineno)
            self.dims[d.name] = dim
            self.units[d.name] = d.unit or U.preferred_unit(dim)

            if d.tol is not None:
                # An input: nominal = static or derived-at-nominal value.
                # A tolerance is RELATIVE when written as a percentage (5%,
                # 100 ppm) or when it is a bare number on a dimensioned
                # quantity.  On a dimensionless quantity (dB, ratios, counts)
                # a bare number is ABSOLUTE - "20 +- 1" dBm means 19..21.
                tdim = self.dim_of(d.tol, d.lineno)
                pct_marked = _is_pct_marked(d.tol)
                rel = tdim == U.DIMLESS and (pct_marked or dim != U.DIMLESS)
                if not rel and tdim != dim:
                    raise SheetError(
                        "tolerance of %s is [%s] but the quantity is [%s] - use "
                        "a percentage or a matching absolute tolerance"
                        % (d.name, U.dim_str(tdim), U.dim_str(dim)), d.lineno)
                if _uses_symbols(d.tol):
                    raise SheetError("tolerance of %s must be a literal" % d.name,
                                     d.lineno)
                if rel and _is_affine_decl(d):
                    raise SheetError(
                        "%s is declared in an offset unit (degC/degF); a percent "
                        "tolerance would apply to the absolute kelvin value, which "
                        "is almost never what you mean. Use an absolute tolerance "
                        "(e.g. +- 5 K) or a range (lo .. hi)" % d.name, d.lineno)
                self.inputs.append(d)
            else:
                self.derived.append(d)

        # dependency closure + cycle check over derived decls
        self._order_derived()

        # compile everything
        for d in self.decls:
            if d.range_si is None:
                self.compiled[d.name] = self.compile_ast(d.ast)

        # resolve input nominals in declaration order (inputs may reference
        # earlier symbols at nominal, e.g. R1 = e96(Vref/Iled) +- 1%)
        env = {}
        for d in self.decls:
            if d.range_si is not None:
                env[d.name] = self.input_spec[d.name]["nominal"]
                continue
            try:
                val = self.compiled[d.name](env)
            except ZeroDivisionError:
                culprits = [s for s in free_symbols(d.ast)
                            if s in self.input_spec
                            and self.input_spec[s]["lo"] <= 0 <= self.input_spec[s]["hi"]]
                hint = ""
                if culprits:
                    hint = (" - %s span%s zero, so the nominal operating point "
                            "is undefined. Split the model at the sign change, "
                            "or exclude zero from the declared range."
                            % (", ".join(culprits),
                               "" if len(culprits) > 1 else "s"))
                raise SheetError("division by zero while evaluating %s%s"
                                 % (d.name, hint), d.lineno)
            except (ValueError, OverflowError) as e:
                raise SheetError("math error in %s: %s" % (d.name, e), d.lineno)
            env[d.name] = val
            if d.tol is not None:
                tval = _static_eval(d.tol)
                tdim = self.dim_of(d.tol, d.lineno)
                rel = tdim == U.DIMLESS and (
                    _is_pct_marked(d.tol) or self.dims[d.name] != U.DIMLESS)
                half = abs(val) * tval if rel else tval
                self.input_spec[d.name] = _spec(val, val - half, val + half,
                                                d.dist, (d.tags or {}).get("lot"))

        self.nominal_env = env
        self._classify()

        # claims: dimension-check both sides
        for c in self.claims:
            self._check_claim(c)

        # sweeps
        for s in self.sweeps:
            if s.var not in self.input_spec:
                raise SheetError(
                    "sweep variable %r must be a toleranced or ranged input" % s.var,
                    s.lineno)
            for t in s.targets:
                if t not in self.by_name or self.by_name[t].is_input:
                    raise SheetError(
                        "sweep target %r must be a derived quantity" % t, s.lineno)
            dlo = self.dim_of(s.lo_ast, s.lineno)
            dhi = self.dim_of(s.hi_ast, s.lineno)
            if dlo != self.dims[s.var] or dhi != self.dims[s.var]:
                raise SheetError("sweep bounds must match the dimension of %s [%s]"
                                 % (s.var, U.dim_str(self.dims[s.var])), s.lineno)

        from .sampling import SampleSpace
        self.space = SampleSpace(self.input_spec)
        self._lint()

    # -- value classification ----------------------------------------------
    def _classify(self):
        """Label every symbol input / constant / derived, record its
        provenance, and decide whether it is *bounded*.

        A bounded leaf is one whose value the engine may treat as
        established: it either carries an explicit tolerance or range, or it
        is tagged as a datasheet guarantee or an imposed specification.  An
        untagged bare number is an engineering assumption with no stated
        uncertainty - the engine will not build a PASS on top of it.
        """
        for d in self.decls:
            tags = d.tags or {}
            src = tags.get("src")
            if d.name in self.input_spec:
                self.kind[d.name] = "input"
                self.src_tag[d.name] = src or SRC_GIVEN
                self.bounded[d.name] = True
            elif d.ast is not None and not free_symbols(d.ast):
                self.kind[d.name] = "constant"
                self.src_tag[d.name] = src or SRC_GIVEN
                self.bounded[d.name] = src in BOUNDED_SOURCES
            else:
                self.kind[d.name] = "derived"
                self.src_tag[d.name] = src or "derived"
                self.bounded[d.name] = True

    def leaves_of(self, symbols):
        """Every leaf (input or constant) feeding the given symbols."""
        out, todo, seen = set(), list(symbols), set()
        while todo:
            s = todo.pop()
            if s in seen:
                continue
            seen.add(s)
            if s not in self.by_name:
                continue
            if self.kind.get(s) in ("input", "constant"):
                out.add(s)
                continue
            d = self.by_name[s]
            if d.ast is not None:
                todo.extend(free_symbols(d.ast))
        return out

    def closure_of(self, symbols):
        """Every symbol - leaf or derived - in the dependency cone."""
        out, todo, seen = set(), list(symbols), set()
        while todo:
            s = todo.pop()
            if s in seen or s not in self.by_name:
                continue
            seen.add(s)
            out.add(s)
            d = self.by_name[s]
            if d.ast is not None and self.kind.get(s) == "derived":
                todo.extend(free_symbols(d.ast))
        return out

    def unbounded_leaves(self, symbols):
        return sorted(s for s in self.leaves_of(symbols) if not self.bounded.get(s, True))

    def _check_claim(self, c):
        dl = self.dim_of(c.lhs_ast, c.lineno)
        if c.op in ("range", "window"):
            dlo = self.dim_of(c.lo_ast, c.lineno)
            if dlo != dl:
                raise self._err(
                    "assert compares [%s] against [%s]" % (U.dim_str(dl), U.dim_str(dlo)),
                    c.lineno, c.lo_ast)
            dhi = self.dim_of(c.hi_ast, c.lineno)
            if c.op == "range" and dhi != dl:
                raise self._err(
                    "assert range ends have different dimensions", c.lineno, c.hi_ast)
            if c.op == "window" and dhi not in (U.DIMLESS, dl):
                raise self._err(
                    "assert window tolerance must be a percentage or [%s]"
                    % U.dim_str(dl), c.lineno, c.hi_ast)
        else:
            dr = self.dim_of(c.rhs_ast, c.lineno)
            if dl != dr:
                raise self._err(
                    "%s compares [%s] against [%s] - these are different physical "
                    "quantities" % (c.kind, U.dim_str(dl), U.dim_str(dr)),
                    c.lineno, c.rhs_ast)
            if c.kind == "derate" and c.frac is not None:
                df = self.dim_of(c.frac, c.lineno)
                if df != U.DIMLESS:
                    raise self._err("derating fraction must be dimensionless "
                                    "(e.g. 80%%)", c.lineno, c.frac)
        c._lhs_fn = self.compile_ast(c.lhs_ast)
        c._rhs_fn = self.compile_ast(c.rhs_ast) if c.rhs_ast is not None else None
        c._lo_fn = self.compile_ast(c.lo_ast) if c.lo_ast is not None else None
        c._hi_fn = self.compile_ast(c.hi_ast) if c.hi_ast is not None else None
        c._frac_fn = self.compile_ast(c.frac) if c.frac is not None else None
        c._deps = free_symbols(c.lhs_ast) | (
            free_symbols(c.rhs_ast) if c.rhs_ast is not None else set())

    def _order_derived(self):
        deps = {}
        for d in self.derived:
            deps[d.name] = {s for s in free_symbols(d.ast)
                            if s in self.by_name and not self.by_name[s].is_input
                            and self.by_name[s].range_si is None}
        # declaration order is already an evaluation order iff no forward refs
        seen = set(n for n in self.by_name if self.by_name[n].is_input
                   or self.by_name[n].range_si is not None)
        for d in self.decls:
            for s in free_symbols(d.ast) if d.ast is not None else ():
                if s in self.by_name and s not in seen and s != d.name:
                    raise SheetError(
                        "%s references %s before it is defined" % (d.name, s),
                        d.lineno)
                if s == d.name:
                    raise SheetError("%s cannot reference itself" % d.name, d.lineno)
            seen.add(d.name)

    def _lint(self):
        used = set()
        for d in self.derived:
            used |= free_symbols(d.ast)
        for c in self.claims:
            used |= c._deps
        for s in self.sweeps:
            used.add(s.var)
            used.update(s.targets)
        for d in self.decls:
            if d.name not in used and not any(
                    d.name == t for s in self.sweeps for t in s.targets):
                if d.name not in [c.name for c in self.claims if c.kind == "derate"]:
                    if all(d.name not in free_symbols(x.ast) for x in self.derived):
                        pass
        # rating declared but never checked
        checked_syms = set()
        for c in self.claims:
            checked_syms |= c._deps
        for (sym, key), _ in self.meta_values.items():
            if key in ("pmax", "vmax", "imax", "tjmax", "absmax", "prated",
                       "vrated", "irated"):
                if sym not in checked_syms:
                    self.lints.append(
                        {"level": "warn", "lineno": self.by_name[sym].lineno,
                         "msg": "%s declares a rating (%s) but no assert or derate "
                                "ever checks it - an unchecked rating is how boards "
                                "burn" % (sym, key)})
        if not self.claims:
            self.lints.append(
                {"level": "warn", "lineno": None,
                 "msg": "this sheet has no assertions - it computes numbers but "
                        "claims nothing, so nothing can fail loudly. Add asserts."})
        for name, spec in self.input_spec.items():
            if spec["lo"] == spec["hi"]:
                self.lints.append(
                    {"level": "info", "lineno": self.by_name[name].lineno,
                     "msg": "%s has zero-width tolerance - it will not contribute "
                            "to any spread" % name})


def _spec(nominal, lo, hi, dist, group=None, envelope=False):
    half = 0.5 * (hi - lo)
    if dist == "normal":
        sigma = half / 3.0
    elif dist == "triangular":
        sigma = half / math.sqrt(6.0)
    else:
        sigma = half / math.sqrt(3.0)
    return {"nominal": nominal, "lo": lo, "hi": hi, "sigma": sigma,
            "dist": dist, "group": group, "envelope": envelope}


def _is_pct_marked(ast):
    """True if a tolerance expression was written with %, pct, ppm or ppb."""
    kind = ast[0]
    if kind == "num":
        return ast[3] in ("%", "pct", "ppm", "ppb")
    if kind == "neg":
        return _is_pct_marked(ast[1])
    if kind == "bin":
        return _is_pct_marked(ast[2]) or _is_pct_marked(ast[3])
    return False


def _is_affine_decl(d):
    unit = _display_unit_of(d.ast) if d.ast is not None else None
    if not unit:
        return False
    try:
        _, _, off = eval_unit_string(unit)
        return off != 0.0
    except U.UnknownUnit:
        return False


def _uses_symbols(ast):
    return bool(free_symbols(ast))


def _static_value(ast):
    """Value of a constant expression, or None."""
    try:
        if _uses_symbols(ast):
            return None
        return _static_eval(ast)
    except Exception:
        return None


def _static_eval(ast):
    kind = ast[0]
    if kind == "num":
        return ast[1]
    if kind == "neg":
        return -_static_eval(ast[1])
    if kind == "bin":
        a, b = _static_eval(ast[2]), _static_eval(ast[3])
        return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
                "/": lambda: a / b, "^": lambda: a ** b}[ast[1]]()
    if kind == "conv":
        return _static_eval(ast[1])
    if kind == "call":
        return F.NUMFUNCS[ast[1]](*[_static_eval(x) for x in ast[2]])
    raise ValueError("not static")


# --------------------------------------------------------------------------
# Code generation: sheet AST -> Python AST
#
# Every table lookup is a Subscript with a Constant key, so identifiers from
# the sheet can never be interpreted as code. Unknown node kinds raise rather
# than silently emitting anything.
# --------------------------------------------------------------------------

_BINOPS = {
    "+": pyast.Add, "-": pyast.Sub, "*": pyast.Mult,
    "/": pyast.Div, "^": pyast.Pow,
}


def _table(name, key):
    return pyast.Subscript(
        value=pyast.Name(id=name, ctx=pyast.Load()),
        slice=pyast.Constant(value=key),
        ctx=pyast.Load())


def _to_pyast(node):
    kind = node[0]
    if kind == "num" or kind == "str":
        return pyast.Constant(value=node[1])
    if kind == "sym":
        name = node[1]
        return _table("C" if name in F.CONSTANTS else "env", name)
    if kind == "attr":
        return _table("M", "%s.%s" % (node[1][1], node[2]))
    if kind == "neg":
        return pyast.UnaryOp(op=pyast.USub(), operand=_to_pyast(node[1]))
    if kind == "conv":
        return _to_pyast(node[1])
    if kind == "bin":
        op = _BINOPS.get(node[1])
        if op is None:
            raise SheetError("internal: unsupported operator %r" % (node[1],))
        return pyast.BinOp(left=_to_pyast(node[2]), op=op(),
                           right=_to_pyast(node[3]))
    if kind == "call":
        if node[1] not in F.NUMFUNCS:
            raise SheetError("internal: unknown function %r" % (node[1],))
        return pyast.Call(func=_table("F", node[1]),
                          args=[_to_pyast(a) for a in node[2]], keywords=[])
    raise SheetError("internal: unknown AST node %r" % (kind,))


def _nearest_name(name, pool):
    best, score = None, 10 ** 9
    for p in pool:
        d = _lev(name.lower(), p.lower())
        if d < score:
            best, score = p, d
    return best if score <= 2 else None


def _lev(a, b):
    if abs(len(a) - len(b)) > 3:
        return 99
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# ==========================================================================
# Numeric analyses
# ==========================================================================


# ==========================================================================
# Public API
#
# engine.py owns parsing, dimensional analysis, the dependency graph and
# compilation.  analysis.py owns the numeric verification.  The split keeps
# "what did the engineer say" separate from "what can we prove about it".
# ==========================================================================

def build_graph(source, loader=None):
    meta, decls, claims, sweeps, prose, lints, exports, imports = parse_sheet(source)
    return Graph(meta, decls, claims, sweeps, prose, source, exports=exports, imports=imports, loader=loader)


def verify(source, loader=None):
    """Sheet text -> the full verification result.  Raises SheetError."""
    from .analysis import analyze
    return analyze(build_graph(source, loader=loader))


def predictions_from_results(results):
    """The prediction record a verification run implicitly files.

    These are what a physical measurement is later paired against.  A
    prediction carries the whole interval, not just the nominal, because
    "the measurement landed inside the predicted worst case" is a different
    and far more useful statement than "the measurement was close".
    """
    preds = []
    for d in results["derived"]:
        preds.append({
            "symbol": d["name"],
            "nominal": d["nominal"],
            "wc_lo": d.get("wc_lo"),
            "wc_hi": d.get("wc_hi"),
            "wc_exhaustive": d.get("wc_exhaustive"),
            "rss_sigma": d.get("rss_sigma"),
            "mc_mean": d.get("mc_mean"),
            "mc_sigma": d.get("mc_sigma"),
            "mc_p1": d.get("mc_p1"),
            "mc_p99": d.get("mc_p99"),
            "unit": d.get("unit"),
            "dim": d.get("dim"),
            "unbounded_leaves": d.get("unbounded_leaves", []),
        })
    return preds

