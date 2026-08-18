"""
Tokeniser and Pratt parser for the NOMINAL sheet language.

The language is deliberately tiny.  A sheet is a sequence of lines:

    # comment
    > prose that ends up in the report
    @title  Buck converter feedback divider
    @mc     50000

    Vin  = 12 V +-5% ~normal
    R1   = 10 kohm +-1% {pmax: 250 mW}
    R2   = 3.3 kohm +-1%
    Vout = Vin * R2 / (R1 + R2)
    Tj   = (25 degC + 50 K/W * 1.2 W) -> degC

    assert Vout in 3.0 V +-5% : "feedback node must stay in regulation window"
    derate Vin^2/R1 < 250 mW as resistor_power
    sweep Vin from 9 V to 16 V steps 40 of Vout

Everything is evaluated with units.  Tolerances may only be attached to
literal declarations, because a derived quantity's spread is *computed*,
never asserted.
"""

import re
from fractions import Fraction
from . import units as U


class ParseError(Exception):
    def __init__(self, msg, line=None, col=None):
        super().__init__(msg)
        self.msg = msg
        self.line = line
        self.col = col


# --------------------------------------------------------------------------
# Tokeniser
# --------------------------------------------------------------------------

NUM_RE = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
PLUSMINUS = ("±", "+-", "+/-")

TOK_NUM, TOK_NAME, TOK_OP, TOK_STR, TOK_END = "num", "name", "op", "str", "end"

MULTI_OPS = ["+/-", "->", "..", "+-", "<=", ">=", "==", "!=", "±"]
SINGLE_OPS = set("+-*/^()[]{},:%<>=~.")


class Tok:
    __slots__ = ("kind", "val", "col")

    def __init__(self, kind, val, col):
        self.kind, self.val, self.col = kind, val, col

    def __repr__(self):
        return "Tok(%s,%r)" % (self.kind, self.val)


def tokenize(src, col_offset=0):
    """Tokenise `src`, reporting columns relative to the original line.

    Statements are parsed from a substring (the right-hand side of an
    assignment, the body of an assert), so without an offset every recorded
    column would point at the wrong place in the line the user sees.
    """
    toks, i, n = [], 0, len(src)
    while i < n:
        ch = src[i]
        if ch in " \t":
            i += 1
            continue
        if ch == "#":
            break
        if ch == '"':
            j = src.find('"', i + 1)
            if j < 0:
                raise ParseError("unterminated string", col=i)
            toks.append(Tok(TOK_STR, src[i + 1:j], i + col_offset))
            i = j + 1
            continue
        m = NUM_RE.match(src, i)
        if m and (ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit())):
            toks.append(Tok(TOK_NUM, float(m.group()), i + col_offset))
            i = m.end()
            continue
        m = NAME_RE.match(src, i)
        if m:
            toks.append(Tok(TOK_NAME, m.group(), i + col_offset))
            i = m.end()
            continue
        matched = False
        for op in MULTI_OPS:
            if src.startswith(op, i):
                toks.append(Tok(TOK_OP, op, i + col_offset))
                i += len(op)
                matched = True
                break
        if matched:
            continue
        if ch in SINGLE_OPS:
            toks.append(Tok(TOK_OP, ch, i + col_offset))
            i += 1
            continue
        if ch in ("Ω", "Ω"):           # ohm sign
            toks.append(Tok(TOK_NAME, "ohm", i + col_offset))
            i += 1
            continue
        if ch in ("µ", "μ"):           # micro sign starting a unit
            m2 = NAME_RE.match(src, i + 1)
            if m2:
                toks.append(Tok(TOK_NAME, "u" + m2.group(), i + col_offset))
                i = m2.end()
                continue
        if ch == "°":                        # degree sign
            m2 = NAME_RE.match(src, i + 1)
            if m2 and m2.group() in ("C", "F"):
                toks.append(Tok(TOK_NAME, "deg" + m2.group(), i + col_offset))
                i = m2.end()
                continue
            toks.append(Tok(TOK_NAME, "deg", i + col_offset))
            i += 1
            continue
        raise ParseError("unexpected character %r" % ch, col=i)
    toks.append(Tok(TOK_END, None, len(src) + col_offset))
    return toks


# --------------------------------------------------------------------------
# AST
#   ('num',  si_value, dim, display_unit, col)
#   ('sym',  name, col)
#   ('bin',  op, left, right, col)
#   ('neg',  expr, col)
#   ('call', fname, [args], col)
#   ('conv', expr, unit_string, col)
#   ('attr', base, key, col)
#   ('str',  text, col)
#
# Every node records the source column of its first token. Consumers index
# positionally and never take len(), so the trailing column is invisible to
# them - but it lets a dimension error point at the offending argument rather
# than at the whole line, which matters once a sheet is 50 lines long.
# --------------------------------------------------------------------------

BIN_PREC = {"+": 10, "-": 10, "*": 20, "/": 20, "^": 30}


def node_col(node):
    """Source column recorded on a node, or None for hand-built nodes."""
    if not isinstance(node, tuple):
        return None
    tail = node[-1]
    return tail if isinstance(tail, int) else None


def strip_cols(node):
    """A node stripped of column information, for structural comparison."""
    if not isinstance(node, tuple):
        return node
    kind = node[0]
    if kind == "num":
        return node[:4]
    if kind in ("sym", "str"):
        return node[:2]
    if kind == "neg":
        return (kind, strip_cols(node[1]))
    if kind in ("conv", "attr"):
        return (kind, strip_cols(node[1]), node[2])
    if kind == "bin":
        return (kind, node[1], strip_cols(node[2]), strip_cols(node[3]))
    if kind == "call":
        return (kind, node[1], tuple(strip_cols(a) for a in node[2]))
    return node
RIGHT_ASSOC = {"^"}


class Parser:
    def __init__(self, toks, symbols=(), line=None):
        self.toks = toks
        self.i = 0
        self.symbols = set(symbols)
        self.line = line

    # -- helpers ----------------------------------------------------------
    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else self.toks[-1]

    def next(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def at_op(self, *vals):
        t = self.peek()
        return t.kind == TOK_OP and t.val in vals

    def at_name(self, *vals):
        t = self.peek()
        return t.kind == TOK_NAME and t.val in vals

    def expect_op(self, val):
        t = self.next()
        if t.kind != TOK_OP or t.val != val:
            raise ParseError("expected %r, found %r" % (val, t.val), self.line, t.col)
        return t

    def err(self, msg, tok=None):
        tok = tok or self.peek()
        raise ParseError(msg, self.line, tok.col)

    # -- expressions ------------------------------------------------------
    def parse_expr(self, min_prec=0):
        left = self.parse_unary()
        while True:
            t = self.peek()
            if t.kind != TOK_OP or t.val not in BIN_PREC:
                break
            prec = BIN_PREC[t.val]
            if prec < min_prec:
                break
            self.next()
            nxt = prec if t.val in RIGHT_ASSOC else prec + 1
            right = self.parse_expr(nxt)
            left = ("bin", t.val, left, right, t.col)
        return left

    def parse_unary(self):
        t0 = self.peek()
        if self.at_op("-"):
            self.next()
            t = self.peek()
            if t.kind == TOK_NUM:
                self.next()
                t = Tok(TOK_NUM, -t.val, t.col)
                return self.finish_number(t)
            return ("neg", self.parse_unary(), t0.col)
        if self.at_op("+"):
            self.next()
            return self.parse_unary()
        return self.parse_postfix()

    def parse_postfix(self):
        node = self.parse_primary()
        while True:
            if self.at_op("->"):
                self.next()
                unit = self.parse_unit_string(required=True)
                node = ("conv", node, unit, node_col(node))
                continue
            if self.at_op("."):
                if node[0] != "sym":
                    self.err("metadata access '.key' only applies to a symbol")
                self.next()
                t = self.next()
                if t.kind != TOK_NAME:
                    self.err("expected a metadata key after '.'")
                node = ("attr", node, t.val, node_col(node))
                continue
            break
        return node

    def parse_primary(self):
        t = self.next()
        if t.kind == TOK_NUM:
            return self.finish_number(t)
        if t.kind == TOK_STR:
            return ("str", t.val, t.col)
        if t.kind == TOK_NAME:
            if self.at_op("("):
                self.next()
                args = []
                if not self.at_op(")"):
                    while True:
                        args.append(self.parse_expr())
                        if self.at_op(","):
                            self.next()
                            continue
                        break
                self.expect_op(")")
                return ("call", t.val, args, t.col)
            return ("sym", t.val, t.col)
        if t.kind == TOK_OP and t.val == "(":
            e = self.parse_expr()
            self.expect_op(")")
            return e
        self.err("unexpected %r" % (t.val,), t)

    def finish_number(self, tok):
        """A number optionally followed by a unit expression."""
        val = tok.val
        if self.at_op("%"):
            self.next()
            return ("num", val * 0.01, U.DIMLESS, "%", tok.col)
        nt = self.peek()
        if nt.kind == TOK_NAME:
            if not U.known_unit(nt.val):
                if nt.val in self.symbols:
                    self.err("%r is a defined symbol, not a unit - write '%g * %s' "
                             "if you meant multiplication" % (nt.val, val, nt.val), nt)
                self.err("unknown unit %r" % nt.val, nt)
            unit = self.parse_unit_string(required=True)
            si, dim = self._unit_apply(val, unit, nt)
            return ("num", si, dim, unit, tok.col)
        return ("num", val, U.DIMLESS, None, tok.col)

    def _unit_apply(self, val, unit, tok):
        try:
            scale, dim, off = self.eval_unit(unit)
        except U.UnknownUnit as e:
            self.err("unknown unit %r" % str(e), tok)
        return val * scale + off, dim

    def parse_unit_string(self, required=False):
        """Parse a compound unit like  K/W  or  m/s^2  or  V/us.

        Continuation past * or / only happens when the following token is an
        identifier that is a known unit and is *not* a symbol in this sheet,
        so `100 W / R_load` divides by a variable rather than by ohms.
        """
        parts = []
        t = self.peek()
        if t.kind != TOK_NAME:
            if required:
                self.err("expected a unit")
            return None
        parts.append(self.next().val)
        parts.extend(self._unit_exponent())
        while True:
            if self.at_op("*", "/"):
                nt = self.peek(1)
                if nt.kind != TOK_NAME:
                    break
                if nt.val in self.symbols or not U.known_unit(nt.val):
                    break
                op = self.next().val
                parts.append(op)
                parts.append(self.next().val)
                parts.extend(self._unit_exponent())
                continue
            break
        return "".join(parts)

    def _unit_exponent(self):
        out = []
        if self.at_op("^"):
            save = self.i
            self.next()
            neg = False
            if self.at_op("-"):
                self.next()
                neg = True
            t = self.peek()
            if t.kind == TOK_NUM and float(t.val).is_integer():
                self.next()
                out.append("^" + ("-" if neg else "") + str(int(t.val)))
            else:
                self.i = save
        return out

    @staticmethod
    def eval_unit(text):
        """Evaluate a compound unit string to (scale, dim, offset)."""
        return eval_unit_string(text)


def eval_unit_string(text):
    """Evaluate a compound unit string to (scale, dim, offset)."""
    return U.parse_unit(text)


def parse_expression(text, symbols=(), line=None):
    p = Parser(tokenize(text), symbols, line)
    node = p.parse_expr()
    if p.peek().kind != TOK_END:
        p.err("unexpected trailing input %r" % (p.peek().val,))
    return node
