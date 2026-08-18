"""
Dimensional analysis engine.

Every quantity in NOMINAL carries a dimension vector over the seven SI base
units.  Arithmetic that would produce a dimensional nonsense (volts + watts,
sqrt of an odd power) raises DimensionError before any number is computed.

This is the layer that makes the Mars Climate Orbiter class of error
structurally impossible rather than merely unlikely.
"""

import re as _re
from fractions import Fraction

BASE = ("m", "kg", "s", "A", "K", "mol", "cd")
NDIM = len(BASE)
DIMLESS = (Fraction(0),) * NDIM


class DimensionError(Exception):
    pass


class UnknownUnit(Exception):
    pass


def dim_mul(a, b):
    return tuple(x + y for x, y in zip(a, b))


def dim_div(a, b):
    return tuple(x - y for x, y in zip(a, b))


def dim_pow(a, n):
    n = Fraction(n).limit_denominator(1000)
    return tuple(x * n for x in a)


def is_dimless(d):
    return all(x == 0 for x in d)


def dim_str(d):
    """Render a dimension vector as a readable SI-base expression."""
    if is_dimless(d):
        return "1"
    num, den = [], []
    for sym, e in zip(BASE, d):
        if e == 0:
            continue
        exp = abs(e)
        txt = sym if exp == 1 else "%s^%s" % (sym, _fmt_exp(exp))
        (num if e > 0 else den).append(txt)
    n = "*".join(num) if num else "1"
    return n if not den else "%s/%s" % (n, "*".join(den))


def _fmt_exp(e):
    e = Fraction(e)
    return str(e.numerator) if e.denominator == 1 else "%d/%d" % (e.numerator, e.denominator)


def _d(**kw):
    v = [Fraction(0)] * NDIM
    for k, e in kw.items():
        v[BASE.index(k)] = Fraction(e)
    return tuple(v)


# --------------------------------------------------------------------------
# Unit registry.  Each entry maps a symbol to (scale_to_SI, dimension, offset)
# `offset` is only non-zero for affine temperature scales.
# --------------------------------------------------------------------------

D_LENGTH = _d(m=1)
D_MASS = _d(kg=1)
D_TIME = _d(s=1)
D_CURRENT = _d(A=1)
D_TEMP = _d(K=1)
D_AMOUNT = _d(mol=1)
D_LUM = _d(cd=1)

D_AREA = _d(m=2)
D_VOLUME = _d(m=3)
D_FREQ = _d(s=-1)
D_VELOCITY = _d(m=1, s=-1)
D_ACCEL = _d(m=1, s=-2)
D_FORCE = _d(kg=1, m=1, s=-2)
D_PRESSURE = _d(kg=1, m=-1, s=-2)
D_ENERGY = _d(kg=1, m=2, s=-2)
D_POWER = _d(kg=1, m=2, s=-3)
D_CHARGE = _d(s=1, A=1)
D_VOLTAGE = _d(kg=1, m=2, s=-3, A=-1)
D_CAPACITANCE = _d(kg=-1, m=-2, s=4, A=2)
D_RESISTANCE = _d(kg=1, m=2, s=-3, A=-2)
D_CONDUCTANCE = _d(kg=-1, m=-2, s=3, A=2)
D_FLUX = _d(kg=1, m=2, s=-2, A=-1)
D_FLUXDENSITY = _d(kg=1, s=-2, A=-1)
D_INDUCTANCE = _d(kg=1, m=2, s=-2, A=-2)
D_THERMAL_RES = _d(K=1, kg=-1, m=-2, s=3)

UNITS = {
    # base
    "m":   (1.0, D_LENGTH, 0.0),
    "g":   (1e-3, D_MASS, 0.0),
    "s":   (1.0, D_TIME, 0.0),
    "A":   (1.0, D_CURRENT, 0.0),
    "K":   (1.0, D_TEMP, 0.0),
    "mol": (1.0, D_AMOUNT, 0.0),
    "cd":  (1.0, D_LUM, 0.0),

    # derived SI
    "Hz":  (1.0, D_FREQ, 0.0),
    "N":   (1.0, D_FORCE, 0.0),
    "Pa":  (1.0, D_PRESSURE, 0.0),
    "J":   (1.0, D_ENERGY, 0.0),
    "W":   (1.0, D_POWER, 0.0),
    "C":   (1.0, D_CHARGE, 0.0),
    "V":   (1.0, D_VOLTAGE, 0.0),
    "F":   (1.0, D_CAPACITANCE, 0.0),
    "ohm": (1.0, D_RESISTANCE, 0.0),
    "S":   (1.0, D_CONDUCTANCE, 0.0),
    "Wb":  (1.0, D_FLUX, 0.0),
    "T":   (1.0, D_FLUXDENSITY, 0.0),
    "H":   (1.0, D_INDUCTANCE, 0.0),
    "lm":  (1.0, D_LUM, 0.0),
    "lx":  (1.0, _d(cd=1, m=-2), 0.0),

    # electronics / engineering conveniences
    "VA":  (1.0, D_POWER, 0.0),
    "var": (1.0, D_POWER, 0.0),
    "Ah":  (3600.0, D_CHARGE, 0.0),
    "Wh":  (3600.0, D_ENERGY, 0.0),
    "eV":  (1.602176634e-19, D_ENERGY, 0.0),
    "bit": (1.0, DIMLESS, 0.0),
    "B":   (8.0, DIMLESS, 0.0),

    # time
    "min":  (60.0, D_TIME, 0.0),
    "hr":   (3600.0, D_TIME, 0.0),
    "h":    (3600.0, D_TIME, 0.0),
    "day":  (86400.0, D_TIME, 0.0),
    "week": (604800.0, D_TIME, 0.0),
    "yr":   (31557600.0, D_TIME, 0.0),

    # length / volume / mass extras
    "in":   (0.0254, D_LENGTH, 0.0),
    "mil":  (2.54e-5, D_LENGTH, 0.0),
    "ft":   (0.3048, D_LENGTH, 0.0),
    "L":    (1e-3, D_VOLUME, 0.0),
    "t":    (1000.0, D_MASS, 0.0),
    "lb":   (0.45359237, D_MASS, 0.0),
    "oz":   (0.028349523125, D_MASS, 0.0),

    # pressure
    "bar": (1e5, D_PRESSURE, 0.0),
    "atm": (101325.0, D_PRESSURE, 0.0),
    "psi": (6894.757293168, D_PRESSURE, 0.0),

    # temperature (affine)
    "degC": (1.0, D_TEMP, 273.15),
    "degF": (5.0 / 9.0, D_TEMP, 255.3722222222222),
    "Cel":  (1.0, D_TEMP, 273.15),

    # angle & dimensionless
    "rad": (1.0, DIMLESS, 0.0),
    "deg": (0.017453292519943295, DIMLESS, 0.0),
    "sr":  (1.0, DIMLESS, 0.0),
    "pct": (0.01, DIMLESS, 0.0),
    "%":   (0.01, DIMLESS, 0.0),
    "ppm": (1e-6, DIMLESS, 0.0),
    "ppb": (1e-9, DIMLESS, 0.0),
}

# Aliases resolved before prefix decomposition.
ALIASES = {
    "Ohm": "ohm", "OHM": "ohm", "ohms": "ohm", "R": "ohm",
    "Ω": "ohm", "Ω": "ohm",
    "sec": "s", "secs": "s", "seconds": "s", "second": "s",
    "hz": "Hz", "HZ": "Hz",
    "volt": "V", "volts": "V", "amp": "A", "amps": "A", "ampere": "A",
    "watt": "W", "watts": "W", "farad": "F", "henry": "H", "henries": "H",
    "joule": "J", "coulomb": "C", "siemens": "S", "tesla": "T", "weber": "Wb",
    "gram": "g", "grams": "g", "metre": "m", "meter": "m", "meters": "m",
    "litre": "L", "liter": "L", "l": "L",
    "C_deg": "degC", "degc": "degC", "degf": "degF",
    "°C": "degC", "°F": "degF", "°": "deg",
    "percent": "pct", "hour": "hr", "hours": "hr", "minute": "min", "minutes": "min",
    "days": "day", "inch": "in", "inches": "in", "feet": "ft", "thou": "mil",
    "celsius": "degC", "kelvin": "K",
}

PREFIXES = {
    "Q": 1e30, "R": 1e27, "Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15,
    "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "h": 1e2, "da": 1e1,
    "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
    "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18, "z": 1e-21, "y": 1e-24,
    "r": 1e-27, "q": 1e-30,
}

# Units that must never be prefixed (avoids "min" -> milli-inch style traps).
NO_PREFIX = {"min", "hr", "h", "day", "week", "yr", "in", "ft", "lb", "oz",
             "deg", "degC", "degF", "rad", "sr", "pct", "%", "ppm", "ppb",
             "atm", "psi", "mil", "mol", "cd", "bit"}


def lookup(sym):
    """Resolve a unit token to (scale, dimension, offset).

    Exact matches win over prefix decomposition, so `min` is minutes and
    `cd` is candela rather than centi-days.
    """
    if sym in UNITS:
        return UNITS[sym]
    if sym in ALIASES:
        return UNITS[ALIASES[sym]]

    # try two-character prefixes first ("da"), then one-character
    for plen in (2, 1):
        if len(sym) > plen:
            pre, rest = sym[:plen], sym[plen:]
            if pre not in PREFIXES:
                continue
            base = None
            if rest in UNITS:
                base = rest
            elif rest in ALIASES and ALIASES[rest] in UNITS:
                base = ALIASES[rest]
            if base is None or base in NO_PREFIX:
                continue
            scale, dim, off = UNITS[base]
            if off != 0.0:
                continue  # never prefix an affine unit
            return (scale * PREFIXES[pre], dim, 0.0)
    raise UnknownUnit(sym)


def known_unit(sym):
    try:
        parse_unit(sym)
        return True
    except UnknownUnit:
        return False


UNIT_TOKEN_RE = _re.compile(r"([A-Za-z_%µμ]+)(\^-?\d+)?")


def is_compound(text):
    return any(ch in text for ch in "*/^")


def parse_unit(text):
    """Resolve a possibly-compound unit such as K/W, m/s^2 or V/us.

    lookup() only understands single symbols; every display path needs the
    compound form too, otherwise a thermal resistance prints as raw SI base
    dimensions instead of the unit the engineer actually wrote.
    """
    if not is_compound(text):
        return lookup(text)
    scale, dim, off = 1.0, DIMLESS, 0.0
    pos, sign, seen = 0, 1, 0
    while pos < len(text):
        c = text[pos]
        if c == "*":
            sign, pos = 1, pos + 1
            continue
        if c == "/":
            sign, pos = -1, pos + 1
            continue
        m = UNIT_TOKEN_RE.match(text, pos)
        if not m:
            raise UnknownUnit(text[pos:])
        sym = m.group(1)
        exp = (int(m.group(2)[1:]) if m.group(2) else 1) * sign
        s, d, o = lookup(sym)
        if o != 0.0:
            if seen or exp != 1:
                raise UnknownUnit("offset unit %r cannot be combined" % sym)
            off = o
        scale *= s ** exp
        dim = dim_mul(dim, dim_pow(d, exp))
        seen += 1
        pos = m.end()
    return scale, dim, off


def to_si(value, unit):
    """Convert a magnitude expressed in `unit` into SI base units."""
    scale, dim, off = parse_unit(unit)
    return (value * scale + off, dim)


def from_si(si_value, unit):
    """Convert an SI-base magnitude into `unit`, checking dimensions."""
    scale, dim, off = parse_unit(unit)
    return (si_value - off) / scale, dim


# --------------------------------------------------------------------------
# Preferred display units, chosen per dimension.  Values are rendered with an
# engineering prefix so 0.0000047 F reads as 4.7 uF.
# --------------------------------------------------------------------------

PREFERRED = [
    (D_VOLTAGE, "V"), (D_CURRENT, "A"), (D_RESISTANCE, "ohm"),
    (D_CAPACITANCE, "F"), (D_INDUCTANCE, "H"), (D_POWER, "W"),
    (D_ENERGY, "J"), (D_CHARGE, "C"), (D_FREQ, "Hz"), (D_TIME, "s"),
    (D_TEMP, "K"), (D_LENGTH, "m"), (D_MASS, "kg"), (D_FORCE, "N"),
    (D_PRESSURE, "Pa"), (D_CONDUCTANCE, "S"), (D_FLUX, "Wb"),
    (D_FLUXDENSITY, "T"), (D_THERMAL_RES, "K/W"),
]

ENG_PREFIX = [
    (1e24, "Y"), (1e21, "Z"), (1e18, "E"), (1e15, "P"), (1e12, "T"),
    (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"),
    (1e-6, "u"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f"), (1e-18, "a"),
    (1e-21, "z"), (1e-24, "y"),
]


def _debase(unit):
    if unit and is_compound(unit):
        return unit
    """Normalise a prefixed display unit (kohm, uF, mV) to its base symbol so
    engineering-prefix rendering owns the scale.  Affine and no-prefix units
    pass through untouched."""
    if unit is None or unit in UNITS or unit in ALIASES:
        return unit
    for plen in (2, 1):
        if len(unit) > plen and unit[:plen] in PREFIXES:
            rest = unit[plen:]
            base = rest if rest in UNITS else ALIASES.get(rest)
            if base and base not in NO_PREFIX and UNITS[base][2] == 0.0:
                return base
    return unit


def preferred_unit(dim):
    for d, sym in PREFERRED:
        if d == dim:
            return sym
    return None


def eng_format(si_value, dim, unit_hint=None, sig=4):
    """Format an SI magnitude as an engineering-notation string with units."""
    if si_value != si_value:          # NaN
        return "NaN"
    if si_value in (float("inf"), float("-inf")):
        return ("-" if si_value < 0 else "") + "inf"

    unit = unit_hint or preferred_unit(dim)
    unit = _debase(unit)
    if unit is None:
        if is_dimless(dim):
            return _sig(si_value, sig)
        return "%s %s" % (_sig(si_value, sig), dim_str(dim))

    try:
        mag, udim = from_si(si_value, unit)
    except UnknownUnit:
        return "%s %s" % (_sig(si_value, sig), dim_str(dim))
    if udim != dim:
        return "%s %s" % (_sig(si_value, sig), dim_str(dim))

    _, _, off = parse_unit(unit)
    # A compound unit never takes an engineering prefix - nobody writes
    # "0.15 kK/W" - so it is printed at the magnitude the engineer declared.
    if off != 0.0 or unit in NO_PREFIX or is_compound(unit):
        return "%s %s" % (_sig(mag, sig), _disp(unit))

    if mag == 0:
        return "0 %s" % _disp(unit)
    a = abs(mag)
    for factor, pre in ENG_PREFIX:
        if a >= factor * 0.999999:
            return "%s %s%s" % (_sig(mag / factor, sig), pre, _disp(unit))
    factor, pre = ENG_PREFIX[-1]
    return "%s %s%s" % (_sig(mag / factor, sig), pre, _disp(unit))


def _disp(unit):
    return "Ω" if unit == "ohm" else unit


def _sig(x, sig=4):
    """Round to `sig` significant figures without exponent clutter."""
    if x == 0:
        return "0"
    from math import floor, log10
    try:
        d = sig - int(floor(log10(abs(x)))) - 1
    except ValueError:
        return str(x)
    d = max(min(d, 12), 0)
    s = ("%." + str(d) + "f") % x
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"
