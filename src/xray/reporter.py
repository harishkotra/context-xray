from __future__ import annotations

import html
import json
from pathlib import Path

from jinja2 import Template

from .models import Report

TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>context-xray — {{ report.repo_path }}</title>
<style>
:root{--bg:#0B0D10;--panel:#12161B;--text:#E8ECEF;--muted:#7A8590;--fail:#FF5470;--warn:#F2B544;--pass:#2A2F36}
body{background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:0;padding:24px}
.panel{background:var(--panel);border:1px solid #1E242C;border-radius:8px;padding:20px 24px;margin-bottom:16px}
.score{font-size:64px;font-weight:700;line-height:1}
.grade{font-size:20px;color:var(--muted)}
.muted{color:var(--muted)} .mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;white-space:pre-wrap;word-break:break-word}
table{border-collapse:collapse;width:100%} th,td{border-bottom:1px solid #1E242C;padding:8px;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:600}
.st-fail{color:var(--fail)} .st-warn{color:var(--warn)} .st-pass{color:#8FE3B0}
svg text{fill:var(--text);font-family:ui-monospace,Menlo,monospace;font-size:11px}
.bar-bg{fill:#1E242C}.bar-fg{fill:#8FE3B0}.bar-base{fill:var(--muted)}
a{color:#7AB8FF}
</style></head><body>
<div class="panel"><div class="score">{{ report.score }}<span class="grade"> / 100 &nbsp;grade {{ report.grade }}</span></div>
<p class="muted">repo: {{ report.repo_path }} &nbsp;|&nbsp; run date: {{ report.run_date }} &nbsp;|&nbsp; token method: <strong>{{ report.token_method }}</strong> &nbsp;|&nbsp; always-loaded: {{ report.always_loaded_tokens }} tokens ({{ report.always_loaded_chars }} chars) = {{ report.pct_of_200k_window }}% of a 200k window, {{ report.tokens_per_turn }} tokens/turn</p>
<p class="mono muted">{{ report.arithmetic }}</p>
<p class="muted">files found: {{ report.files_found }} (always {{ report.files_always }}, on-demand {{ report.files_lazy }}) &nbsp;|&nbsp; model confirmation: {{ report.model_confirmation }}</p>
{% if baseline is not none %}
<svg width="640" height="54" role="img" aria-label="before after bar">
<rect class="bar-bg" x="0" y="4" width="600" height="14"/>
<rect class="bar-base" x="0" y="4" width="{{ (baseline.score*6)|int }}" height="14"/>
<text x="0" y="36">before {{ baseline.score }}</text>
<rect class="bar-bg" x="0" y="40" width="600" height="14" opacity="0"/>
{% if report.score != baseline.score %}<rect class="bar-fg" x="0" y="40" width="{{ (report.score*6)|int }}" height="0" opacity="0"/><text x="0" y="52">after {{ report.score }} (delta {{ report.score-baseline.score }})</text>{% endif %}
</svg>
<p class="muted">before {{ baseline.score }} → after {{ report.score }} (delta {{ report.score - baseline.score }})</p>
{% endif %}
</div>
<div class="panel"><h2>X-ray: context stack</h2>
<p class="muted">Solid = always-loaded, outlined = on-demand. Height ∝ token share. Hover a layer for path, tokens, rule hits.</p>
<svg width="760" height="{{ svg_h }}" role="img" aria-label="context stack">
{% for layer in layers %}
<g><title>{{ layer.title }}</title>
<rect x="180" y="{{ layer.y }}" width="420" height="{{ layer.h }}" fill="{{ layer.fill }}" {% if layer.outlined %}fill-opacity="0.08" stroke="{{ layer.stroke }}" stroke-width="1.5"{% endif %}/>
<text x="0" y="{{ layer.y + layer.h/2 + 4 }}">{{ layer.label }}</text>
<text x="612" y="{{ layer.y + layer.h/2 + 4 }}">{{ layer.tokens }} tok</text>
</g>
{% endfor %}
</svg></div>
<div class="panel"><h2>Rules (12, weights sum to 100)</h2>
<table><tr><th>#</th><th>Rule</th><th>Status</th><th>Weight</th><th>Earned</th><th>Evidence</th></tr>
{% for r in report.rules %}
<tr><td>{{ r.id }}</td><td>{{ r.name }}<br><span class="muted">{{ r.detail }}</span></td>
<td class="st-{{ r.status }}">{{ r.status }}</td><td>{{ r.weight }}</td><td>{{ r.earned }}</td>
<td class="mono">{% for e in r.evidence %}{{ e.file }}:{{ e.line }} — {{ e.quote }}{% if not loop.last %}<br>{% endif %}{% endfor %}{% if not r.evidence %}<span class="muted">—</span>{% endif %}</td></tr>
{% endfor %}
</table>
<p class="muted mono">{{ report.arithmetic }}</p></div>
{% if report.patches %}
<div class="panel"><h2>Patches</h2>
{% for p in report.patches %}<p><strong>Rule {{ p.rule_id }} ({{ p.rule_name }})</strong> — {{ p.description }} → <span class="mono">{{ p.target_file }}</span></p><pre class="mono">{{ p.diff }}</pre>{% endfor %}
</div>
{% endif %}
<div class="panel"><h2>Files</h2>
<table><tr><th>Path</th><th>Kind</th><th>Loaded</th><th>Chars</th><th>Tokens ({{ report.token_method }})</th></tr>
{% for f in report.files %}<tr><td class="mono">{{ f.path }}</td><td>{{ f.kind }}</td><td>{{ f.loaded_mode }}</td><td>{{ f.chars }}</td><td>{{ f.tokens }}</td></tr>{% endfor %}
</table></div>
</body></html>
"""


def _grade(score: int) -> str:
    return "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else "D" if score >= 40 else "F"


def build_layers(report: Report) -> tuple[list[dict], int]:
    total = sum(f["tokens"] for f in report.files) or 1
    stack_h = 480
    per_file_hits: dict[str, list[str]] = {}
    for r in report.rules:
        for e in r.evidence:
            per_file_hits.setdefault(e.file, []).append(f"rule {r.id} {r.status}")
    layers, y = [], 8
    for f in report.files:  # report order: always first (discovery), then lazy
        h = max(7, round(f["tokens"] / total * stack_h))
        hits = per_file_hits.get(f["path"], [])
        if any("fail" in h for h in hits):
            fill, stroke = "#FF5470", "#FF5470"
        elif any("warn" in h for h in hits):
            fill, stroke = "#F2B544", "#F2B544"
        else:
            fill, stroke = "#2A2F36", "#7A8590"
        label = f["path"]
        if len(label) > 34:
            label = "…" + label[-33:]
        layers.append({
            "y": y, "h": h, "fill": fill, "stroke": stroke,
            "outlined": f["loaded_mode"] == "lazy",
            "label": label, "tokens": f["tokens"],
            "title": f"{f['path']} | {f['tokens']} tokens | {f['loaded_mode']} | hits: {', '.join(hits) or 'none'}",
        })
        y += h + 4
    return layers, y + 8


def write_outputs(report: Report, out_dir: Path, baseline_score: int | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "patches").mkdir(exist_ok=True)
    for i, p in enumerate(report.patches):
        (out_dir / "patches" / f"{p.rule_id:02d}-{p.target_file.replace('/', '_')}.diff").write_text(p.diff, encoding="utf-8")
    data = report.model_dump()
    (out_dir / "report.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    layers, svg_h = build_layers(report)
    baseline = {"score": baseline_score} if baseline_score is not None else None
    rendered = Template(TEMPLATE).render(report=report, layers=layers, svg_h=svg_h, baseline=baseline)
    html_path = out_dir / "xray.html"
    html_path.write_text(rendered, encoding="utf-8")
    return {"html": str(html_path), "html_bytes": html_path.stat().st_size,
            "json": str(out_dir / "report.json"), "patches_dir": str(out_dir / "patches")}
