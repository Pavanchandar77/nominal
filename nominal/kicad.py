"""
KiCad Schematic (.kicad_sch) Parser for NOMINAL.

Parses KiCad 6, 7, and 8 S-expression schematic files directly, extracting
components (symbols), designators, values, tolerances, voltage/power ratings,
and footprints without requiring any manual CSV/BOM export step.
"""

import re
from .bom import parse_value_with_unit, parse_tolerance, parse_rating_tag


def _tokenize_sexpr(text):
    """Tokenize S-expression string into atoms and parentheses."""
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ' \t\r\n':
            i += 1
            continue
        if c == '(':
            tokens.append('(')
            i += 1
            continue
        if c == ')':
            tokens.append(')')
            i += 1
            continue
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == '\\':
                    j += 2
                else:
                    j += 1
            tokens.append(text[i + 1:j].replace('\\"', '"').replace('\\\\', '\\'))
            i = j + 1
            continue
        # Unquoted atom
        j = i
        while j < n and text[j] not in ' \t\r\n()':
            j += 1
        tokens.append(text[j:i] if j < i else text[i:j])
        i = j
    return tokens


def _parse_sexpr_tokens(tokens, idx=0):
    """Parse list of S-expression tokens into nested Python lists."""
    if idx >= len(tokens):
        return None, idx
    if tokens[idx] != '(':
        return tokens[idx], idx + 1

    idx += 1  # Skip '('
    res = []
    while idx < len(tokens) and tokens[idx] != ')':
        item, idx = _parse_sexpr_tokens(tokens, idx)
        if item is not None:
            res.append(item)
    return res, idx + 1  # Skip ')'


def parse_kicad_schematic(sch_text, title=None):
    """Parse a KiCad .kicad_sch file text and generate an idiomatic .nom sheet."""
    tokens = _tokenize_sexpr(sch_text)
    root, _ = _parse_sexpr_tokens(tokens)
    if not root or not isinstance(root, list) or root[0] != 'kicad_sch':
        # Fallback to regex-based extraction if S-expr tree has minor dialect variances
        return _parse_kicad_sch_regex(sch_text, title=title)

    components = []
    seen_refs = set()

    for item in root:
        if not isinstance(item, list) or item[0] != 'symbol':
            continue

        props = {}
        for sub in item:
            if isinstance(sub, list) and sub[0] == 'property' and len(sub) >= 3:
                props[sub[1].lower()] = sub[2]

        ref = props.get('reference', '')
        val = props.get('value', '')
        footprint = props.get('footprint', '')
        rating = props.get('rating', '') or props.get('voltage', '') or props.get('power', '')
        tolerance = props.get('tolerance', '') or props.get('tol', '')
        mpn = props.get('mpn', '') or props.get('part', '') or props.get('part number', '')

        # Skip power symbols (#PWR, GND, VCC) and test points / mounting holes
        if not ref or ref.startswith('#') or ref in seen_refs:
            continue
        if any(ref.startswith(p) for p in ('GND', 'VCC', 'VDD', 'TP', 'H', 'LOGO', 'FID')):
            continue

        clean_r = re.sub(r'[^A-Za-z0-9_]', '_', ref)
        seen_refs.add(ref)

        num, unit = parse_value_with_unit(val, clean_r)
        if not num:
            continue

        tol = parse_tolerance(tolerance, clean_r)
        tags = ['src: datasheet']
        if mpn:
            tags.append('part: "%s"' % mpn.replace('"', '\\"'))
        if rating:
            k, v = parse_rating_tag(rating, clean_r)
            tags.append('%s: %s' % (k, v))
        if footprint:
            case_m = re.search(r'\b(0201|0402|0603|0805|1206|1210|1812|2220|SOT-?\d+|SOIC-?\d+)\b', footprint, re.I)
            case = case_m.group(1) if case_m else footprint.split(':')[-1]
            tags.append('case: "%s"' % case.replace('"', '\\"'))

        components.append({
            'ref': clean_r,
            'num': num,
            'unit': unit,
            'tol': tol,
            'tags': tags,
        })

    return _format_components_to_nom(components, title or "KiCad Schematic")


def _parse_kicad_sch_regex(text, title=None):
    """Fast, robust regex extractor for KiCad symbols across KiCad 5/6/7/8."""
    components = []
    seen_refs = set()

    # Match symbol blocks
    sym_blocks = re.findall(r'\(symbol\s+.*?\n\s*\)', text, re.DOTALL)
    for block in sym_blocks:
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block, re.I)
        val_m = re.search(r'\(property\s+"Value"\s+"([^"]+)"', block, re.I)
        foot_m = re.search(r'\(property\s+"Footprint"\s+"([^"]+)"', block, re.I)
        rat_m = re.search(r'\(property\s+"(?:Rating|Voltage|Power)"\s+"([^"]+)"', block, re.I)
        tol_m = re.search(r'\(property\s+"(?:Tolerance|Tol)"\s+"([^"]+)"', block, re.I)
        mpn_m = re.search(r'\(property\s+"(?:MPN|Part Number|Part)"\s+"([^"]+)"', block, re.I)

        if not ref_m or not val_m:
            continue
        ref = ref_m.group(1)
        val = val_m.group(1)
        if not ref or ref.startswith('#') or ref in seen_refs:
            continue
        if any(ref.startswith(p) for p in ('GND', 'VCC', 'VDD', 'TP', 'H', 'LOGO', 'FID')):
            continue

        clean_r = re.sub(r'[^A-Za-z0-9_]', '_', ref)
        seen_refs.add(ref)

        num, unit = parse_value_with_unit(val, clean_r)
        if not num:
            continue

        tol = parse_tolerance(tol_m.group(1) if tol_m else '', clean_r)
        tags = ['src: datasheet']
        if mpn_m:
            tags.append('part: "%s"' % mpn_m.group(1).replace('"', '\\"'))
        if rat_m:
            k, v = parse_rating_tag(rat_m.group(1), clean_r)
            tags.append('%s: %s' % (k, v))
        if foot_m:
            foot = foot_m.group(1)
            case_m = re.search(r'\b(0201|0402|0603|0805|1206|1210|1812|2220|SOT-?\d+|SOIC-?\d+)\b', foot, re.I)
            case = case_m.group(1) if case_m else foot.split(':')[-1]
            tags.append('case: "%s"' % case.replace('"', '\\"'))

        components.append({
            'ref': clean_r,
            'num': num,
            'unit': unit,
            'tol': tol,
            'tags': tags,
        })

    return _format_components_to_nom(components, title or "KiCad Schematic")


def _format_components_to_nom(components, title):
    lines = [
        "@title " + title,
        "@rev   1",
        "@mc    20000",
        "@seed  1",
        "",
        "> Extracted directly from KiCad schematic.",
        "",
    ]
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
    lines.append("# assert Vout in 3.3 V +- 2.5% : \"downstream load window\"")
    lines.append("")
    return "\n".join(lines)
