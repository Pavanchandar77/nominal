"""
Zero-dependency Excel (.xlsx) Calculation Sheet Ingester for NOMINAL.

Parses Microsoft Excel .xlsx files directly using Python's standard `zipfile` and
`xml.etree.ElementTree` modules.

Translates Excel cell formulas (e.g. '=B2*B4/(B3+B4)') into clean, named
algebraic NOMINAL declarations by mapping cell coordinates to their variable
names, extracting tolerances, units, and bounds automatically.
"""

import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from .bom import parse_value_with_unit, parse_tolerance, parse_rating_tag

# XML Namespaces in OpenXML
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_MAP = {"": NS_MAIN, "x": NS_MAIN}


def _col_str_to_idx(col_str):
    """Convert Excel column letters (A, B, AA) to 0-indexed integer."""
    idx = 0
    for char in col_str.upper():
        idx = idx * 26 + (ord(char) - ord('A') + 1)
    return idx - 1


def _split_cell_ref(cell_ref):
    """'B4' -> ('B', 4)"""
    m = re.match(r"^([A-Za-z]+)(\d+)$", cell_ref.replace("$", ""))
    if m:
        return m.group(1).upper(), int(m.group(2))
    return None, None


class ExcelSheetParser:
    def __init__(self, file_data):
        self.zf = zipfile.ZipFile(file_data if hasattr(file_data, "read") else io.BytesIO(file_data))
        self.shared_strings = self._load_shared_strings()

    def _load_shared_strings(self):
        strings = []
        if "xl/sharedStrings.xml" not in self.zf.namelist():
            return strings
        tree = ET.fromstring(self.zf.read("xl/sharedStrings.xml"))
        for si in tree.findall(f"{{{NS_MAIN}}}si"):
            t = si.find(f"{{{NS_MAIN}}}t")
            if t is not None and t.text:
                strings.append(t.text)
            else:
                # Concatenate rich text runs
                txts = [r_t.text for r_t in si.findall(f".//{{{NS_MAIN}}}t") if r_t.text]
                strings.append("".join(txts))
        return strings

    def parse_first_worksheet(self):
        """Extract grid of cells: {(col, row): {'val': str, 'formula': str, 'type': str}}."""
        sheet_files = [f for f in self.zf.namelist() if f.startswith("xl/worksheets/sheet") and f.endswith(".xml")]
        if not sheet_files:
            return {}

        sheet_xml = self.zf.read(sheet_files[0])
        tree = ET.fromstring(sheet_xml)
        cells = {}

        for c in tree.findall(f".//{{{NS_MAIN}}}c"):
            r = c.attrib.get("r", "")
            col_str, row_idx = _split_cell_ref(r)
            if not col_str or not row_idx:
                continue

            t = c.attrib.get("t", "")
            f_elem = c.find(f"{{{NS_MAIN}}}f")
            v_elem = c.find(f"{{{NS_MAIN}}}v")

            formula = f_elem.text.strip() if (f_elem is not None and f_elem.text) else ""
            val = ""
            if t == "s" and v_elem is not None and v_elem.text:
                try:
                    s_idx = int(v_elem.text)
                    if 0 <= s_idx < len(self.shared_strings):
                        val = self.shared_strings[s_idx]
                except ValueError:
                    pass
            elif v_elem is not None and v_elem.text:
                val = v_elem.text.strip()

            cells[(col_str, row_idx)] = {
                "val": val,
                "formula": formula,
                "type": t,
                "ref": r,
            }
        return cells


def convert_excel_to_nom(file_path_or_bytes, title=None):
    """Convert an Excel calculation workbook (.xlsx) to a .nom sheet."""
    parser = ExcelSheetParser(file_path_or_bytes)
    cells = parser.parse_first_worksheet()
    if not cells:
        return "@title Empty Excel Workbook\n# No calculation data found in sheet1.xml\n"

    # 1. Build a mapping of cell coordinates -> variable names
    # Detect variable names in Column A or Header rows
    cell_to_var = {}
    row_data = {}  # row -> {col: cell_data}

    for (col, row), data in cells.items():
        row_data.setdefault(row, {})[col] = data

    # Look for variable names in Column A or B
    for row, cols in row_data.items():
        name_cand = cols.get("A", {}).get("val", "").strip()
        # Clean identifier
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name_cand) and name_cand.lower() not in ("name", "variable", "param", "item", "symbol"):
            cell_to_var[("B", row)] = name_cand
            cell_to_var[("A", row)] = name_cand

    lines = [
        "@title " + (title or "Imported Excel Calculation"),
        "@rev   1",
        "@mc    20000",
        "@seed  1",
        "",
        "> Equations and component definitions extracted from Excel workbook.",
        "",
    ]

    inputs = []
    derived = []
    assertions = []

    for row in sorted(row_data.keys()):
        cols = row_data[row]
        var_name = cols.get("A", {}).get("val", "").strip()
        if not var_name or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", var_name):
            continue
        if var_name.lower() in ("name", "variable", "param", "item", "symbol", "parameter", "description"):
            continue

        val_cell = cols.get("B", {})
        formula = val_cell.get("formula", "")
        raw_val = val_cell.get("val", "")

        unit_str = cols.get("C", {}).get("val", "").strip()
        tol_str = cols.get("D", {}).get("val", "").strip()
        note_str = cols.get("E", {}).get("val", "").strip()

        if formula:
            # Replace cell references in Excel formula with symbol names
            # e.g., 'B2*B4/(B3+B4)' -> 'Vin * R2 / (R1 + R2)'
            nom_formula = _translate_excel_formula(formula, cell_to_var)
            derived.append({
                "name": var_name,
                "expr": nom_formula,
                "unit": unit_str,
                "note": note_str,
            })
        else:
            if unit_str:
                num, _ = parse_value_with_unit(raw_val, "")
                u = unit_str
            else:
                num, u = parse_value_with_unit(raw_val, var_name)
            tol = parse_tolerance(tol_str, var_name)
            tags = ["src: datasheet" if not note_str else f"src: datasheet, ref: \"{note_str}\""]
            inputs.append({
                "name": var_name,
                "num": num or raw_val,
                "unit": u,
                "tol": tol,
                "tags": tags,
            })

    # Render inputs
    if inputs:
        lines.append("# --- Declared Inputs ---")
        for inp in inputs:
            val_str = f"{inp['num']} {inp['unit']}".strip() if inp["unit"] else str(inp["num"])
            tol_str = f" +- {inp['tol']}" if inp["tol"] else ""
            tag_str = f" {{{', '.join(inp['tags'])}}}" if inp["tags"] else ""
            lines.append(f"{inp['name']:<10} = {val_str}{tol_str}{tag_str}")
        lines.append("")

    # Render derived calculations
    if derived:
        lines.append("# --- Derived Equations ---")
        for der in derived:
            note = f' : "{der["note"]}"' if der["note"] else ""
            lines.append(f"{der['name']:<10} = {der['expr']}{note}")
        lines.append("")

    lines.append("# --- Assertions & Design Requirements ---")
    lines.append("# assert Vout in 3.3 V +- 2.5% : \"downstream load supply window\"")
    lines.append("")

    return "\n".join(lines)


def _translate_excel_formula(formula, cell_to_var):
    """Translate Excel formula syntax and cell references to NOMINAL syntax."""
    expr = formula.lstrip("=")

    # Replace cell references (e.g. B2, $B$2, AA14) with mapped variable names
    def repl_cell(match):
        c_str = match.group(1).upper()
        r_str = int(match.group(2))
        var = cell_to_var.get((c_str, r_str))
        if var:
            return var
        return match.group(0)

    expr = re.sub(r"\$?([A-Za-z]+)\$?(\d+)", repl_cell, expr)

    # Replace common Excel function names
    expr = re.sub(r"\bSQRT\(", "sqrt(", expr, flags=re.I)
    expr = re.sub(r"\bPOWER\(([^,]+),\s*([^)]+)\)", r"(\1 ^ \2)", expr, flags=re.I)
    expr = re.sub(r"\bLN\(", "ln(", expr, flags=re.I)
    expr = re.sub(r"\bLOG10\(", "log10(", expr, flags=re.I)
    expr = re.sub(r"\bABS\(", "abs(", expr, flags=re.I)
    expr = re.sub(r"\bMIN\(", "min(", expr, flags=re.I)
    expr = re.sub(r"\bMAX\(", "max(", expr, flags=re.I)

    return expr
