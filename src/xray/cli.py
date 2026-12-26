from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path

from rich.console import Console
from rich.table import Table

from . import __version__
from .config import PRESETS, api_key, load_config, masked_config, write_default_config
from .pipeline import apply_and_rescore, build_report
from .reporter import write_outputs

console = Console()


def _print_summary(report, patches_dir: str | None = None):
    console.print(f"[bold]context-xray {__version__}[/]  score [bold]{report.score}/100[/]  grade {report.grade}")
    console.print(f"repo: {report.repo_path}  run_date: {report.run_date}  tokens: {report.token_method}")
    console.print(f"always-loaded: {report.always_loaded_tokens} tokens ({report.always_loaded_chars} chars) = "
                  f"{report.pct_of_200k_window}% of 200k, {report.tokens_per_turn} tokens/turn; "
                  f"files {report.files_found} (always {report.files_always}, on-demand {report.files_lazy})")
    deductions = sorted([r for r in report.rules if r.status != "pass"], key=lambda r: -(r.weight - r.earned))
    if deductions:
        console.print("[bold]Top deductions[/]")
        for r in deductions[:3]:
            ev = r.evidence[0] if r.evidence else None
            loc = f"{ev.file}:{ev.line}" if ev else "(no evidence)"
            console.print(f"  rule {r.id} {r.name}: {r.status} (-{r.weight - r.earned}) at {loc} — {r.detail}")
    else:
        console.print("No deductions.")
    if report.patches:
        console.print("[bold]Patches proposed[/] (apply with --apply)")
        for p in report.patches:
            console.print(f"  rule {p.rule_id} {p.rule_name}: {p.target_file} — {p.description}")
        if patches_dir:
            console.print(f"  diffs in {patches_dir}")
    console.print(report.arithmetic)


def _cmd_scan(args) -> int:
    repo = Path(args.repo or args.path or ".").expanduser()
    if not repo.is_dir():
        console.print(f"[red]repo not found:[/] {repo}")
        return 2
    cfg_path = Path(args.config) if args.config else None
    if args.init_config:
        target = Path(args.init_config)
        write_default_config(target)
        console.print(f"wrote {target}")
        return 0
    cfg = load_config(cfg_path)
    baseline_score = None
    if args.baseline:
        data = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        baseline_score = int(data.get("score", data.get("report", {}).get("score", 0)))
    model_note = "not requested (deterministic run)"
    scan = build_report(repo, cfg)
    if args.use_model:
        from .agents import confirm_with_model
        if not api_key(cfg):
            console.print("[yellow]--use-model given but no API key set "
                          f"(env var {cfg['api_key_env']}); keeping deterministic result.[/]")
            model_note = "requested but no API key; deterministic result kept"
        else:
            model_note = confirm_with_model(cfg, repo, scan.results)
            scan = build_report(repo, cfg, model_confirmation=model_note) if False else scan
            # rebuild report fields affected by a downgrade without re-running rules blindly:
            from .pipeline import score_results
            from .reporter import _grade
            scan.report.score = score_results(scan.results)
            scan.report.grade = _grade(scan.report.score)
            scan.report.arithmetic = ("score = " + " + ".join(f"r{r.id}({r.status})={r.earned}/{r.weight}" for r in scan.results)
                                      + f" = {scan.report.score}/100")
            scan.report.model_confirmation = model_note
            scan.report.rules = scan.results
    out_dir = Path(args.out or "xray-out")
    outputs = write_outputs(scan.report, out_dir, baseline_score=baseline_score)
    _print_summary(scan.report, outputs["patches_dir"])
    console.print(f"report: {outputs['html']} ({outputs['html_bytes']} bytes)")
    console.print(f"json:   {outputs['json']}")

    if args.apply:
        if not scan.report.patches:
            console.print("No patches to apply.")
        else:
            before = scan.report.score
            new_scan, reverted = apply_and_rescore(repo, cfg, scan)
            if reverted:
                console.print(f"[red]Patch lowered the score ({before} -> {new_scan.report.score}); reverted.[/]")
            else:
                console.print(f"[green]Applied {len(scan.report.patches)} patch(es): {before} -> {new_scan.report.score} "
                              f"(delta {new_scan.report.score - before:+d})[/]")
                outputs2 = write_outputs(new_scan.report, out_dir, baseline_score=before)
                # the applied report replaces the pre-patch one; keep baseline for the bar
                console.print(f"post-apply report: {outputs2['html']}")
                scan = new_scan
    if args.open:
        webbrowser.open(Path(outputs["html"]).resolve().as_uri())
    return 0


def _cmd_config(args) -> int:
    if args.preset:
        if args.preset not in PRESETS:
            console.print(f"unknown preset {args.preset}; choices: {', '.join(PRESETS)}")
            return 2
        console.print_json(data=PRESETS[args.preset])
        return 0
    cfg = load_config(Path(args.config) if args.config else None)
    console.print_json(data=masked_config(cfg))
    return 0


def _cmd_test_connection(args) -> int:
    import httpx
    cfg = load_config(Path(args.config) if args.config else None)
    key = api_key(cfg)
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}
    console.print(f"POST {url} model={cfg['model']} api_key={'set' if key else 'NOT SET (env ' + cfg['api_key_env'] + ')'}")
    try:
        resp = httpx.post(url, json=body, headers=headers, timeout=20)
    except Exception as exc:
        console.print(f"[red]connection error:[/] {type(exc).__name__}: {exc}")
        return 1
    console.print(f"HTTP {resp.status_code}")
    console.print(resp.text[:2000])
    return 0 if resp.status_code == 200 else 1


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # subcommands first; otherwise treat argv as scan args (python -m xray /path/to/repo)
    if argv and argv[0] in ("config", "test-connection"):
        cmd, rest = argv[0], argv[1:]
    else:
        cmd, rest = "scan", argv

    p = argparse.ArgumentParser(prog="context-xray", description="X-ray a repo's agent context and score it /100.")
    p.add_argument("--version", action="version", version=f"context-xray {__version__}")
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("scan", help="scan a repo (default)")
    s.add_argument("path", nargs="?", help="repo path")
    s.add_argument("--repo", help="repo path")
    s.add_argument("--out", default="xray-out", help="output directory (default xray-out)")
    s.add_argument("--baseline", help="previous report.json for before/after bar")
    s.add_argument("--apply", action="store_true", help="apply patches, re-run, revert if score drops")
    s.add_argument("--open", action="store_true", help="open xray.html in a browser")
    s.add_argument("--config", help="path to xray.toml")
    s.add_argument("--init-config", nargs="?", const="xray.toml", help="write a default xray.toml and exit")
    s.add_argument("--use-model", action="store_true", help="ask the model to confirm rules 1/9 (downgrade-only)")

    c = sub.add_parser("config", help="print effective config (secrets masked)")
    c.add_argument("--config", help="path to xray.toml")
    c.add_argument("--preset", choices=sorted(PRESETS), help="print a preset instead")

    t = sub.add_parser("test-connection", help="make one real API call and print the real result")
    t.add_argument("--config", help="path to xray.toml")

    if cmd == "scan":
        args = p.parse_args(["scan", *rest])
        return _cmd_scan(args)
    args = p.parse_args([cmd, *rest])
    return _cmd_config(args) if cmd == "config" else _cmd_test_connection(args)


if __name__ == "__main__":
    raise SystemExit(main())
