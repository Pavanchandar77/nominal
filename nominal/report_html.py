"""
Interactive, printable HTML Design Verification Record (DVR) generator for NOMINAL.

Generates a standalone, dependency-free, publication-grade HTML report suitable for
Preliminary and Critical Design Reviews (PDR / CDR), complete with vector status
badges, sensitivity rankings, cryptographic provenance, and @media print styling.
"""

import html
from .engine import verify, build_graph, SheetError


def render_html(results):
    """Render verification results dict to a standalone, printable HTML document."""
    meta = results.get("meta", {})
    title = html.escape(str(meta.get("title", "Design Verification Record")))
    rev = html.escape(str(meta.get("rev", "1")))
    verdict = results.get("verdict", "UNKNOWN")
    counts = results.get("counts", {"total": 0, "pass": 0, "fail": 0, "unknown": 0})
    prov = results.get("provenance", {})
    yield_val = results.get("overall_yield")
    yield_str = ("%.3f%%" % (yield_val * 100)) if yield_val is not None else "—"

    v_color = {
        "PASS": "#0e703c",
        "FAIL": "#b42318",
        "UNKNOWN": "#b54708",
        "NO CLAIMS": "#475467"
    }.get(verdict, "#475467")

    v_bg = {
        "PASS": "#edfcf2",
        "FAIL": "#fef3f2",
        "UNKNOWN": "#fffaeb",
        "NO CLAIMS": "#f8f9fa"
    }.get(verdict, "#f8f9fa")

    claims_rows = []
    for c in results.get("claims", []):
        status = c.get("status", "UNKNOWN")
        s_cls = "pass" if status == "PASS" else ("fail" if status == "FAIL" else "unknown")
        req = c.get("limit_lo_str") or ""
        if c.get("limit_hi_str"):
            req = (req + " … " if req else "< ") + c.get("limit_hi_str")
        elif req:
            req = "> " + req

        calc = "%s … %s" % (c.get("lhs_wc_lo_str", "—"), c.get("lhs_wc_hi_str", "—"))
        margin = ("%.1f%%" % (c["margin"] * 100)) if c.get("margin") is not None else "—"
        y = ("%.2f%%" % (c["yield"] * 100)) if c.get("yield") is not None else "—"

        top_contrib = ""
        if c.get("contributors"):
            top = c["contributors"][0]
            top_contrib = "%s (%.0f%%)" % (top["label"], top["share_pct"])

        claims_rows.append(f"""
        <tr>
            <td><code>{html.escape(c.get('cid', ''))}</code></td>
            <td>
                <b>{html.escape(c.get('src', ''))}</b>
                {f'<div class="note">{html.escape(c["note"])}</div>' if c.get('note') else ''}
            </td>
            <td><code>{html.escape(req or '—')}</code></td>
            <td><code>{html.escape(calc)}</code></td>
            <td><code>{html.escape(margin)}</code></td>
            <td>{y}</td>
            <td><span class="badge {s_cls}">{status}</span></td>
            <td><small>{html.escape(top_contrib)}</small></td>
        </tr>
        """)

    rt = results.get("redteam", {})
    findings = rt.get("findings", [])
    findings_rows = []
    for f in findings:
        sev = f.get("severity", "note")
        findings_rows.append(f"""
        <div class="finding finding-{sev}">
            <div class="finding-header">
                <span class="sev-tag sev-{sev}">{sev.upper()}</span>
                <b>[{f.get('code', '')}] {html.escape(f.get('title', ''))}</b>
                {f'<span class="sym-tag">{html.escape(", ".join(f["symbols"]))}</span>' if f.get('symbols') else ''}
            </div>
            <p class="finding-detail">{html.escape(f.get('detail', ''))}</p>
            <div class="finding-fix"><b>Action:</b> {html.escape(f.get('fix', ''))}</div>
        </div>
        """)

    inputs_rows = []
    for inp in results.get("inputs", []):
        inputs_rows.append(f"""
        <tr>
            <td><b>{html.escape(inp.get('name', ''))}</b></td>
            <td><code>{html.escape(inp.get('nominal_str', ''))}</code></td>
            <td><code>{html.escape(inp.get('tol_str', ''))}</code></td>
            <td><code>{html.escape(inp.get('lo_str', ''))} … {html.escape(inp.get('hi_str', ''))}</code></td>
            <td><span class="tag">{html.escape(inp.get('src', 'given'))}</span></td>
            <td><small>{html.escape(inp.get('part', '') or inp.get('ref', '') or '—')}</small></td>
        </tr>
        """)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title} — Design Verification Record</title>
<style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #101828; line-height: 1.5; margin: 0; padding: 32px; background: #f8f9fa; }}
    .page {{ max-width: 1080px; margin: 0 auto; background: #ffffff; padding: 48px; border-radius: 12px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); border: 1px solid #e4e7ec; }}
    h1, h2, h3 {{ color: #0f172a; margin-top: 0; }}
    .header-block {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #eaecf0; padding-bottom: 24px; margin-bottom: 32px; }}
    .verdict-banner {{ background: {v_bg}; border: 2px solid {v_color}; border-radius: 10px; padding: 20px 28px; display: flex; justify-content: space-between; align-items: center; margin-bottom: 32px; }}
    .verdict-title {{ font-size: 28px; font-weight: 800; color: {v_color}; letter-spacing: -0.5px; }}
    .verdict-stats {{ display: flex; gap: 24px; font-size: 14px; font-weight: 600; }}
    table {{ width: 100%; border-collapse: collapse; margin-bottom: 24px; font-size: 14px; }}
    th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #eaecf0; }}
    th {{ background: #f8fafc; font-weight: 600; color: #475467; }}
    code {{ font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 12.5px; background: #f1f5f9; padding: 2px 5px; border-radius: 4px; color: #0f172a; }}
    .badge {{ display: inline-block; padding: 3px 8px; border-radius: 6px; font-size: 11px; font-weight: 700; text-transform: uppercase; }}
    .badge.pass {{ background: #edfcf2; color: #0e703c; border: 1px solid #abefc6; }}
    .badge.fail {{ background: #fef3f2; color: #b42318; border: 1px solid #fecdca; }}
    .badge.unknown {{ background: #fffaeb; color: #b54708; border: 1px solid #fedf89; }}
    .finding {{ padding: 14px 18px; border-radius: 8px; margin-bottom: 12px; border-left: 4px solid #94a3b8; background: #f8fafc; }}
    .finding-critical {{ border-left-color: #ef4444; background: #fef2f2; }}
    .finding-major {{ border-left-color: #f97316; background: #fff7ed; }}
    .finding-minor {{ border-left-color: #eab308; background: #fefce8; }}
    .sev-tag {{ display: inline-block; padding: 2px 6px; font-size: 10px; font-weight: 800; border-radius: 4px; background: #1e293b; color: #fff; margin-right: 6px; }}
    .sev-critical {{ background: #b91c1c; }}
    .sev-major {{ background: #c2410c; }}
    .sev-minor {{ background: #a16207; }}
    .finding-fix {{ margin-top: 8px; font-size: 13px; color: #334155; }}
    .tag {{ background: #e0f2fe; color: #0369a1; padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: 600; }}
    .note {{ font-size: 12px; color: #64748b; margin-top: 2px; }}
    .provenance-card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px; font-family: monospace; font-size: 11.5px; color: #334155; display: grid; grid-template-columns: auto 1fr; gap: 6px 16px; }}
    @media print {{
        body {{ background: #fff; padding: 0; }}
        .page {{ border: none; box-shadow: none; padding: 0; }}
        .no-print {{ display: none; }}
    }}
</style>
</head>
<body>

<div class="page">
    <div class="header-block">
        <div>
            <h1>{title}</h1>
            <div style="color: #64748b; font-size: 14px;">
                <b>Revision:</b> {rev} &nbsp;·&nbsp; 
                <b>Generated:</b> {html.escape(prov.get('generated', '—'))} &nbsp;·&nbsp;
                <b>Engine:</b> NOMINAL v{html.escape(results.get('engine', '1.2.0'))}
            </div>
        </div>
        <div style="text-align: right;">
            <div style="font-size: 11px; text-transform: uppercase; color: #64748b; font-weight: 700; letter-spacing: 0.5px;">Design Verification Record</div>
            <div style="font-family: monospace; font-size: 12px; color: #0284c7; font-weight: 700;">{html.escape(prov.get('analysis_hash', '—')[:16])}...</div>
        </div>
    </div>

    <div class="verdict-banner">
        <div>
            <div class="verdict-title">{verdict}</div>
            <div style="color: #475467; font-size: 13px; margin-top: 4px;">Overall Statistical Yield: <b>{yield_str}</b></div>
        </div>
        <div class="verdict-stats">
            <span style="color: #0e703c;">{counts.get('pass', 0)} PASS</span>
            <span style="color: #b42318;">{counts.get('fail', 0)} FAIL</span>
            <span style="color: #b54708;">{counts.get('unknown', 0)} UNKNOWN</span>
        </div>
    </div>

    <h2>1. Verification Claims Matrix</h2>
    <table>
        <thead>
            <tr>
                <th>ID</th>
                <th>Requirement / Expression</th>
                <th>Required Limit</th>
                <th>Calculated Worst-Case</th>
                <th>Margin</th>
                <th>Yield</th>
                <th>Verdict</th>
                <th>Dominant Contributor</th>
            </tr>
        </thead>
        <tbody>
            {''.join(claims_rows) if claims_rows else '<tr><td colspan="8">No claims declared</td></tr>'}
        </tbody>
    </table>

    {'<h2>2. Red Team Findings (' + str(len(findings)) + ')</h2>' + ''.join(findings_rows) if findings_rows else ''}

    <h2>3. Declared Inputs &amp; Provenance</h2>
    <table>
        <thead>
            <tr>
                <th>Symbol</th>
                <th>Nominal</th>
                <th>Tolerance</th>
                <th>Operating Envelope</th>
                <th>Source</th>
                <th>Part / Ref</th>
            </tr>
        </thead>
        <tbody>
            {''.join(inputs_rows) if inputs_rows else '<tr><td colspan="6">No inputs</td></tr>'}
        </tbody>
    </table>

    <h2>4. Cryptographic Provenance Audit</h2>
    <div class="provenance-card">
        <b>Model Hash (SHA-256):</b> <span>{html.escape(prov.get('model_hash', '—'))}</span>
        <b>Component Dataset Hash:</b> <span>{html.escape(prov.get('dataset_hash', '—'))}</span>
        <b>Analysis Verification Hash:</b> <span>{html.escape(prov.get('analysis_hash', '—'))}</span>
        <b>Solver Version / Seed:</b> <span>{html.escape(prov.get('solver', 'nominal-core'))} / Seed {prov.get('seed', 1)} ({prov.get('config', {}).get('mc_runs', 20000)} MC runs)</span>
    </div>
</div>

</body>
</html>
"""
