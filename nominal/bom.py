"""
BOM (Bill of Materials) Importer for NOMINAL.

Parses CSV and TSV Bill of Materials exports from KiCad, Altium, and generic
spreadsheets, automatically recognizing component types (resistors, capacitors,
inductors, diodes, ICs), standard shorthand notation (e.g. '4k7', '100n', '0R05'),
tolerances, voltage/power ratings, package sizes, and generating a clean,
idiomatic .nom verification sheet.
"""

import csv
import io
import re

# Common column header synonyms
REF_HEADERS = ("reference", "ref", "designator", "designators", "refs", "item")
VAL_HEADERS = ("value", "val", "resistance", "capacitance", "inductance")
TOL_HEADERS = ("tolerance", "tol", "accuracy", "tol %", "tol(%)", "tolerance %")
RATING_HEADERS = ("rating", "voltage", "power", "vmax", "pmax", "imax", "voltage rating", "power rating")
FOOTPRINT_HEADERS = ("footprint", "package", "case", "housing")
PART_HEADERS = ("part", "mpn", "part number", "part_number", "manufacturer part number", "mfg part number")

# Engineering notation parser: '4k7' -> 4.7k, '100n' -> 100n, '0R05' -> 0.05
R_SHORTHAND = re.compile(r"^(\d+)[rRkKMmGg](\d*)$")
C_SHORTHAND = re.compile(r"^(\d+)[pPnNuUµuFf](\d*)$")
L_SHORTHAND = re.compile(r"^(\d+)[nNuUµumMhH](\d*)$")


def parse_value_with_unit(raw_val, designator=""):
    """Convert raw component value strings like '10k', '4u7', '0.1uF', '22pF'
    into a normalized (value_str, unit_str)."""
    v = str(raw_val).strip()
    if not v:
        return None, None

    des_type = designator[:1].upper() if designator else ""

    # Check for engineering shorthand with letter as decimal point (4k7, 2M2, 0R1)
    if des_type == "R" or des_type == "":
        m = R_SHORTHAND.match(v)
        if m:
            prefix = v[len(m.group(1))].lower()
            dec = ("." + m.group(2)) if m.group(2) else ""
            num = m.group(1) + dec
            unit_map = {"r": "ohm", "k": "kohm", "m": "Mohm", "g": "Gohm"}
            return num, unit_map.get(prefix, "ohm")

    if des_type == "C":
        m = C_SHORTHAND.match(v)
        if m:
            prefix = v[len(m.group(1))].lower()
            dec = ("." + m.group(2)) if m.group(2) else ""
            num = m.group(1) + dec
            unit_map = {"p": "pF", "n": "nF", "u": "uF", "µ": "uF", "f": "F"}
            return num, unit_map.get(prefix, "uF")

    if des_type == "L":
        m = L_SHORTHAND.match(v)
        if m:
            prefix = v[len(m.group(1))].lower()
            dec = ("." + m.group(2)) if m.group(2) else ""
            num = m.group(1) + dec
            unit_map = {"n": "nH", "u": "uH", "µ": "uH", "m": "mH", "h": "H"}
            return num, unit_map.get(prefix, "uH")

    # Match standard value + unit: e.g. "10k", "10 kohm", "4.7uF", "100nF", "12V"
    m = re.match(r"^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([A-Za-z_%Ωµμ]*)$", v)
    if m:
        num, u = m.group(1), m.group(2)
        if not u:
            if des_type == "R":
                u = "ohm"
            elif des_type == "C":
                u = "uF"
            elif des_type == "L":
                u = "uH"
            elif des_type == "V":
                u = "V"
        elif u.lower() in ("k", "kohm", "kΩ"):
            u = "kohm"
        elif u.lower() in ("m", "mohm", "mΩ"):
            u = "Mohm" if des_type == "R" else "m"
        elif u.lower() in ("r", "ohm", "Ω"):
            u = "ohm"
        elif u.lower() in ("uf", "µf", "u", "µ"):
            u = "uF"
        elif u.lower() in ("nf", "n"):
            u = "nF"
        elif u.lower() in ("pf", "p"):
            u = "pF"
        elif u.lower() in ("uh", "µh"):
            u = "uH"
        elif u.lower() in ("nh", "n"):
            u = "nH"
        elif u.lower() in ("mh",):
            u = "mH"
        return num, u

    return v, ""


def parse_tolerance(raw_tol, designator=""):
    """Normalize tolerance strings (e.g. '1%', '±5%', '0.1%') to '%', 'ppm', or absolute."""
    if not raw_tol:
        des_type = designator[:1].upper() if designator else ""
        if des_type == "R":
            return "1%"
        elif des_type == "C":
            return "10%"
        elif des_type == "L":
            return "20%"
        return None

    t = str(raw_tol).strip().replace("±", "").replace("+/-", "").replace("+-", "").strip()
    if not t:
        return None
    if not t.endswith("%") and not t.endswith("ppm") and re.match(r"^\d+(\.\d+)?$", t):
        return t + "%"
    return t


def parse_rating_tag(raw_rating, designator=""):
    """Normalize rating into appropriate metadata key: pmax, vmax, imax."""
    if not raw_rating:
        return None
    r = str(raw_rating).strip()
    des_type = designator[:1].upper() if designator else ""
    # Normalize space before unit: e.g. "100mW" -> "100 mW", "16V" -> "16 V"
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([A-Za-z]+)$", r)
    if m:
        r = "%s %s" % (m.group(1), m.group(2))

    if re.search(r"W|w|mW|mw", r) or des_type == "R":
        if re.match(r"^\d+(\.\d+)?$", r):
            r = r + " mW"
        return "pmax", r
    if re.search(r"V|v|kV|kv", r) or des_type in ("C", "D", "Q"):
        if re.match(r"^\d+(\.\d+)?$", r):
            r = r + " V"
        return "vmax", r
    if re.search(r"A|mA|ma", r) or des_type in ("L", "F"):
        if re.match(r"^\d+(\.\d+)?$", r):
            r = r + " A"
        return "imax", r
    return "rating", r


def _find_col(headers, candidates):
    for i, h in enumerate(headers):
        if h.lower().strip() in candidates:
            return i
    return None


def import_bom_csv(content, title="Imported BOM"):
    """Parse CSV text and emit a .nom document."""
    sample = content[:4096]
    dialect = csv.excel
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except Exception:
        pass

    reader = csv.reader(io.StringIO(content), dialect)
    rows = list(reader)
    if not rows:
        return "@title " + title + "\n# Empty BOM\n"

    # Locate header row
    header_idx = 0
    headers = [c.lower().strip() for c in rows[0]]
    if not any(h in REF_HEADERS for h in headers) and len(rows) > 1:
        for idx, r in enumerate(rows[:5]):
            h_cand = [c.lower().strip() for c in r]
            if any(h in REF_HEADERS for h in h_cand):
                header_idx = idx
                headers = h_cand
                break

    ref_col = _find_col(headers, REF_HEADERS)
    val_col = _find_col(headers, VAL_HEADERS)
    tol_col = _find_col(headers, TOL_HEADERS)
    rat_col = _find_col(headers, RATING_HEADERS)
    foot_col = _find_col(headers, FOOTPRINT_HEADERS)
    part_col = _find_col(headers, PART_HEADERS)

    if ref_col is None:
        ref_col = 0
    if val_col is None and len(headers) > 1:
        val_col = 1

    lines = [
        "@title " + title,
        "@rev   1",
        "@mc    20000",
        "@seed  1",
        "",
        "> Design components imported from Bill of Materials.",
        "",
    ]

    seen_refs = set()
    components = []

    for row in rows[header_idx + 1:]:
        if not row or not any(row):
            continue
        raw_ref = row[ref_col] if ref_col < len(row) else ""
        raw_val = row[val_col] if val_col is not None and val_col < len(row) else ""
        raw_tol = row[tol_col] if tol_col is not None and tol_col < len(row) else ""
        raw_rat = row[rat_col] if rat_col is not None and rat_col < len(row) else ""
        raw_foot = row[foot_col] if foot_col is not None and foot_col < len(row) else ""
        raw_part = row[part_col] if part_col is not None and part_col < len(row) else ""

        # Unpack multiple designators: e.g. "R1, R2, R3" or "R1 R2"
        refs = [r.strip() for r in re.split(r"[,;\s]+", raw_ref) if r.strip()]
        for r in refs:
            clean_r = re.sub(r"[^A-Za-z0-9_]", "_", r)
            if not clean_r or clean_r in seen_refs:
                continue
            seen_refs.add(clean_r)

            num, unit = parse_value_with_unit(raw_val, clean_r)
            if not num:
                continue

            tol = parse_tolerance(raw_tol, clean_r)

            tags = ['src: datasheet']
            if raw_part:
                tags.append('part: "%s"' % raw_part.strip().replace('"', '\\"'))
            if raw_rat:
                k, v = parse_rating_tag(raw_rat, clean_r)
                tags.append('%s: %s' % (k, v))
            if raw_foot:
                case_m = re.search(r"\b(0201|0402|0603|0805|1206|1210|1812|2220|SOT-?\d+|SOIC-?\d+)\b", raw_foot, re.I)
                case = case_m.group(1) if case_m else raw_foot.strip()
                tags.append('case: "%s"' % case.replace('"', '\\"'))

            components.append({
                "ref": clean_r,
                "num": num,
                "unit": unit,
                "tol": tol,
                "tags": tags,
            })

    # Group components by prefix (R, C, L, etc.)
    groups = {}
    for comp in components:
        prefix = re.match(r"^([A-Za-z]+)", comp["ref"]).group(1) if re.match(r"^([A-Za-z]+)", comp["ref"]) else "Misc"
        groups.setdefault(prefix, []).append(comp)

    for prefix in sorted(groups):
        lines.append("# --- %s Components ---" % prefix)
        for c in groups[prefix]:
            val_expr = "%s %s" % (c["num"], c["unit"]) if c["unit"] else str(c["num"])
            tol_expr = (" +- %s" % c["tol"]) if c["tol"] else ""
            tags_expr = (" {%s}" % ", ".join(c["tags"])) if c["tags"] else ""
            lines.append("%-8s = %s%s%s" % (c["ref"], val_expr, tol_expr, tags_expr))
        lines.append("")

    lines.append("# --- Assertions & Design Requirements ---")
    lines.append("# Add your design assertions below, e.g.:")
    lines.append("# assert Vout in 3.3 V +- 2.5% : \"supply rail regulation window\"")
    lines.append("")

    return "\n".join(lines)
