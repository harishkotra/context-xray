from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .discovery import discover
from .models import Report, RuleResult
from .reporter import _grade
from .rules.engine import run_rules
from .surgeon import apply_patch, propose_patches


@dataclass
class ScanResult:
    report: Report
    results: list[RuleResult]


def score_results(results: list[RuleResult]) -> int:
    return sum(r.earned for r in results)


def _arithmetic(results: list[RuleResult]) -> str:
    parts = " + ".join(f"r{r.id}({r.status})={r.earned}/{r.weight}" for r in results)
    return f"score = {parts} = {sum(r.earned for r in results)}/100 (pass=full weight, warn=half, fail=0)"


def build_report(repo: Path, cfg: dict, run_date: date | None = None,
                 model_confirmation: str = "not requested (deterministic run)") -> ScanResult:
    cmap = discover(repo, run_date=run_date)
    results = run_rules(cmap, cfg.get("weights"))
    score = score_results(results)
    always = cmap.always_files
    always_tokens = cmap.always_tokens()
    report = Report(
        repo_path=str(repo.resolve()), run_date=cmap.run_date, score=score, grade=_grade(score),
        token_method=cmap.token_method, always_loaded_tokens=always_tokens,
        always_loaded_chars=sum(f.chars for f in always),
        pct_of_200k_window=round(always_tokens / 200_000 * 100, 3),
        tokens_per_turn=always_tokens, files_found=len(cmap.files),
        files_always=len(always), files_lazy=len(cmap.lazy_files),
        arithmetic=_arithmetic(results), rules=results,
        files=[{k: getattr(f, k) for k in ("path", "kind", "loaded_mode", "chars", "tokens", "token_method", "lines", "frontmatter", "referenced_paths")} for f in cmap.files],
        patches=propose_patches(cmap, results),
        model_confirmation=model_confirmation,
        weights={str(k): v for k, v in cfg.get("weights", {}).items()},
    )
    return ScanResult(report=report, results=results)


def apply_and_rescore(repo: Path, cfg: dict, scan: ScanResult, run_date: date | None = None) -> tuple[ScanResult, bool]:
    """Apply patches, re-run; revert if the score drops. Returns (new_scan, reverted)."""
    repo = repo.resolve()
    backups: dict[Path, str] = {}
    for p in scan.report.patches:
        t = repo / p.target_file
        if t not in backups:
            backups[t] = t.read_text(encoding="utf-8", errors="ignore")
    try:
        for p in scan.report.patches:
            apply_patch(repo, p)
    except Exception:
        for t, text in backups.items():
            t.write_text(text, encoding="utf-8")
        raise
    new_scan = build_report(repo, cfg, run_date=run_date)
    if new_scan.report.score < scan.report.score:
        for t, text in backups.items():
            t.write_text(text, encoding="utf-8")
        return scan, True
    return new_scan, False
