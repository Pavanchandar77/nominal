#!/usr/bin/env python3
"""
NOMINAL - the verification OS for physical engineering.
100% local. Zero dependencies beyond the Python 3 standard library.

    python3 run.py                             start the web app and open your browser
    python3 run.py --port 5000                 choose a custom port

    python3 run.py verify FILE.nom             run verification in terminal (CI-friendly)
    python3 run.py report FILE.nom             print text Design Verification Record
    python3 run.py report FILE.nom --html      generate standalone printable HTML report

    Model Acquisition (Zero-Friction Ingestion):
    python3 run.py import-excel WORKBOOK.xlsx  translate Excel formulas & cells to .nom
    python3 run.py import-bom BOM.csv          translate KiCad/Altium BOM to .nom
    python3 run.py import-kicad BOARD.kicad_sch extract KiCad schematic symbols to .nom
"""

import sys
import os
import webbrowser
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nominal.engine import verify as _verify, SheetError
from nominal.report import render_text


def cli_verify(path, full=False, html_format=False, out_path=None):
    try:
        with open(path) as f:
            src = f.read()
    except OSError as e:
        print("cannot read %s: %s" % (path, e))
        return 2
    try:
        results = _verify(src)
    except SheetError as e:
        loc = (" (%s)" % e.where()) if e.where() else ""
        print("SHEET ERROR%s: %s" % (loc, e.msg))
        caret = e.caret()
        if caret:
            print()
            for line in caret.splitlines():
                print("    " + line)
        return 2

    if html_format:
        from nominal.report_html import render_html
        doc = render_html(results)
        if out_path:
            try:
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write(doc)
                print("Generated HTML report to %s from %s" % (out_path, path))
                return 0
            except OSError as e:
                print("cannot write %s: %s" % (out_path, e))
                return 2
        print(doc)
        return 0 if results["verdict"] == "PASS" else 1

    if full:
        print(render_text(results))
        return 0 if results["verdict"] == "PASS" else 1

    v = results["verdict"]
    k = results["counts"]
    y = results.get("overall_yield")
    print("%-8s %d pass  %d fail  %d unknown  of %d claims%s"
          % (v, k["pass"], k["fail"], k["unknown"], k["total"],
             ("   yield %.3f%%" % (100 * y)) if y is not None else ""))
    mark = {"PASS": "PASS", "FAIL": "FAIL", "UNKNOWN": "  ??"}
    for c in results["claims"]:
        print("  [%s] %s %s" % (mark[c["status"]], c["cid"], c["src"]))
        for u in c["unknown_reasons"]:
            print("         cannot establish (%s): %s" % (u["code"], u["msg"]))
    rt = results["redteam"]["counts"]
    if rt["critical"] or rt["major"]:
        print("  red team: %d critical, %d major, %d minor, %d note"
              % (rt["critical"], rt["major"], rt["minor"], rt["note"]))
        for f in results["redteam"]["findings"]:
            if f["severity"] in ("critical", "major"):
                print("    [%-8s] %s  %s" % (f["severity"], f["code"], f["title"]))
    return 0 if results["verdict"] == "PASS" else 1


def cli_import_bom(csv_path, out_path=None):
    from nominal.bom import import_bom_csv
    try:
        with open(csv_path, encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError as e:
        print("cannot read %s: %s" % (csv_path, e))
        return 2
    title = os.path.splitext(os.path.basename(csv_path))[0].replace("_", " ").title()
    nom_text = import_bom_csv(content, title=title)
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(nom_text)
            print("Generated %s successfully from %s" % (out_path, csv_path))
            return 0
        except OSError as e:
            print("cannot write %s: %s" % (out_path, e))
            return 2
    print(nom_text)
    return 0


def cli_import_kicad(sch_path, out_path=None):
    from nominal.kicad import parse_kicad_schematic
    try:
        with open(sch_path, encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError as e:
        print("cannot read %s: %s" % (sch_path, e))
        return 2
    title = os.path.splitext(os.path.basename(sch_path))[0].replace("_", " ").title()
    nom_text = parse_kicad_schematic(content, title=title)
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(nom_text)
            print("Generated %s successfully from %s" % (out_path, sch_path))
            return 0
        except OSError as e:
            print("cannot write %s: %s" % (out_path, e))
            return 2
    print(nom_text)
    return 0


def cli_export_spice(nom_path, out_path=None):
    from nominal.spice import export_spice_deck
    try:
        with open(nom_path, encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError as e:
        print("cannot read %s: %s" % (nom_path, e))
        return 2
    title = os.path.splitext(os.path.basename(nom_path))[0].replace("_", " ").title()
    spice_text = export_spice_deck(content, title=title)
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(spice_text)
            print("Exported SPICE deck to %s from %s" % (out_path, nom_path))
            return 0
        except OSError as e:
            print("cannot write %s: %s" % (out_path, e))
            return 2
    print(spice_text)
    return 0


def cli_import_excel(xlsx_path, out_path=None):
    from nominal.excel import convert_excel_to_nom
    try:
        with open(xlsx_path, "rb") as f:
            content = f.read()
    except OSError as e:
        print("cannot read %s: %s" % (xlsx_path, e))
        return 2
    title = os.path.splitext(os.path.basename(xlsx_path))[0].replace("_", " ").title()
    nom_text = convert_excel_to_nom(content, title=title)
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(nom_text)
            print("Generated %s successfully from %s" % (out_path, xlsx_path))
            return 0
        except OSError as e:
            print("cannot write %s: %s" % (out_path, e))
            return 2
    print(nom_text)
    return 0


def main():
    args = sys.argv[1:]
    if args and args[0] in ("verify", "report"):
        if len(args) < 2:
            print(__doc__)
            return 2
        file_path = args[1]
        html_fmt = "--html" in args
        out_path = None
        if "-o" in args:
            out_path = args[args.index("-o") + 1]
        elif "--out" in args:
            out_path = args[args.index("--out") + 1]
        return cli_verify(file_path, full=(args[0] == "report"), html_format=html_fmt, out_path=out_path)

    if args and args[0] == "import-bom":
        if len(args) < 2:
            print("usage: python run.py import-bom <BOM.csv> [-o output.nom]")
            return 2
        csv_path = args[1]
        out_path = None
        if "-o" in args:
            out_path = args[args.index("-o") + 1]
        elif "--out" in args:
            out_path = args[args.index("--out") + 1]
        return cli_import_bom(csv_path, out_path)

    if args and args[0] == "import-excel":
        if len(args) < 2:
            print("usage: python run.py import-excel <workbook.xlsx> [-o output.nom]")
            return 2
        xlsx_path = args[1]
        out_path = None
        if "-o" in args:
            out_path = args[args.index("-o") + 1]
        elif "--out" in args:
            out_path = args[args.index("--out") + 1]
        return cli_import_excel(xlsx_path, out_path)

    if args and args[0] == "import-kicad":
        if len(args) < 2:
            print("usage: python run.py import-kicad <schematic.kicad_sch> [-o output.nom]")
            return 2
        sch_path = args[1]
        out_path = None
        if "-o" in args:
            out_path = args[args.index("-o") + 1]
        elif "--out" in args:
            out_path = args[args.index("--out") + 1]
        return cli_import_kicad(sch_path, out_path)

    if args and args[0] == "export-spice":
        if len(args) < 2:
            print("usage: python run.py export-spice <sheet.nom> [-o output.cir]")
            return 2
        nom_path = args[1]
        out_path = None
        if "-o" in args:
            out_path = args[args.index("-o") + 1]
        elif "--out" in args:
            out_path = args[args.index("--out") + 1]
        return cli_export_spice(nom_path, out_path)

    port = 4770
    if "--port" in args:
        port = int(args[args.index("--port") + 1])

    from nominal.server import serve
    httpd = serve(port=port)
    url = "http://127.0.0.1:%d" % port
    print()
    print("  NOMINAL is running at %s" % url)
    print("  All computation and storage is local. Nothing leaves this machine.")
    print("  Ctrl-C to stop.")
    print()
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
