"""Surgeon: minimal unified-diff patches for fails. Max 2 per run, no new files."""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from .models import ContextMap, Patch, RuleResult

VERIFY_BLOCK = """
## Verification

After making a change, verify your own work before declaring it done:

- Run the project's test suite and the type checker/linter if configured.
- Re-read the changed files and confirm the diff matches the request.
- Report the actual command output, not a summary of intent.
"""

STOP_BLOCK = """
## Stop condition

Stop when the work is verified (tests pass) or after 10 steps without a
verified result. If you are blocked after two attempts on the same error,
stop and report the blocker instead of looping.
"""


def _primary_instruction_file(cmap: ContextMap) -> Path | None:
    repo = Path(cmap.repo_path)
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        if (repo / name).is_file():
            return repo / name
    for f in cmap.always_files:
        if f.kind == "instruction" and f.path.endswith(".md"):
            return repo / f.path
    return None


def _diff(repo: Path, target: Path, new_text: str, rule: RuleResult, desc: str) -> Patch:
    rel = str(target.relative_to(repo)).replace("\\", "/")
    old = target.read_text(encoding="utf-8", errors="ignore")
    diff = "".join(difflib.unified_diff(old.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                        fromfile=f"a/{rel}", tofile=f"b/{rel}"))
    return Patch(rule_id=rule.id, rule_name=rule.name, target_file=rel, diff=diff, description=desc)


def propose_patches(cmap: ContextMap, results: list[RuleResult], max_patches: int = 2) -> list[Patch]:
    repo = Path(cmap.repo_path)
    fails = sorted([r for r in results if r.status == "fail"], key=lambda r: -r.weight)
    patches: list[Patch] = []
    used_targets: set[str] = set()

    def append_block(rule: RuleResult, block: str, desc: str):
        target = _primary_instruction_file(cmap)
        if target is None or str(target) in used_targets:
            return
        old = target.read_text(encoding="utf-8", errors="ignore")
        if old.rstrip().endswith(block.strip().splitlines()[-1][:30]):
            return
        patches.append(_diff(repo, target, old.rstrip("\n") + "\n" + block, rule, desc))
        used_targets.add(str(target))

    # Rule 5 & 6: append the missing section (each counts as its own patch, same target allowed
    # only once, so combine: handle 5 first, then 6 re-reads the patched text via used_targets skip)
    handled_append = False
    for r in fails:
        if len(patches) >= max_patches:
            break
        if r.id == 5 and not handled_append:
            target = _primary_instruction_file(cmap)
            if target is None:
                continue
            old = target.read_text(encoding="utf-8", errors="ignore")
            blocks = VERIFY_BLOCK
            # if rule 6 also failed and we have patch budget, fold both blocks into one diff
            if any(x.id == 6 for x in fails) and max_patches >= 1:
                blocks += STOP_BLOCK
                handled_append = True
            patches.append(_diff(repo, target, old.rstrip("\n") + "\n" + blocks, r,
                                 "Append Verification (+ Stop condition) section."))
            used_targets.add(str(target))
        elif r.id == 6 and not handled_append:
            target = _primary_instruction_file(cmap)
            if target is None:
                continue
            old = target.read_text(encoding="utf-8", errors="ignore")
            patches.append(_diff(repo, target, old.rstrip("\n") + "\n" + STOP_BLOCK, r,
                                 "Append Stop condition section."))
            handled_append = True
            used_targets.add(str(target))
        elif r.id == 1 and r.evidence:
            # neutralise the second contradicting line
            ev = r.evidence[1] if len(r.evidence) > 1 else r.evidence[0]
            target = repo / ev.file
            if not target.is_file() or str(target) in used_targets:
                continue
            old_lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
            idx = ev.line - 1
            if 0 <= idx < len(old_lines):
                new_lines = list(old_lines)
                new_lines[idx] = f"<!-- TODO(context-xray): removed rule contradicting {r.evidence[0].file}:{r.evidence[0].line}; resolve manually. -->"
                patches.append(_diff(repo, target, "\n".join(new_lines) + "\n", r,
                                     f"Comment out contradicting line {ev.file}:{ev.line} for manual resolution."))
                used_targets.add(str(target))
        elif r.id == 2 and r.evidence:
            ev = r.evidence[0]
            target = repo / ev.file
            if not target.is_file() or str(target) in used_targets:
                continue
            old = target.read_text(encoding="utf-8", errors="ignore")
            new = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "the current release date", old, count=3)
            new = re.sub(r"(current year is)\s*20\d\d", r"\1 (verify at run time)", new, count=3)
            new = re.sub(r"\b(as of|since)\s+20\d\d\b", r"\1 the current release", new, count=3)
            if new != old:
                patches.append(_diff(repo, target, new, r, "Replace stale hardcoded date(s) with a non-dated reference."))
                used_targets.add(str(target))
        elif r.id == 11 and r.evidence:
            ev = r.evidence[0]
            target = repo / ev.file
            if not target.is_file() or str(target) in used_targets:
                continue
            from .discovery import extract_references
            old_lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
            idx = ev.line - 1
            if 0 <= idx < len(old_lines):
                new_line = old_lines[idx]
                for ref in extract_references(new_line):
                    if "/" in ref and not (repo / ref.split("*")[0]).exists():
                        new_line = new_line.replace(ref, "docs/removed-missing-file.md")
                if new_line != old_lines[idx]:
                    new_lines = list(old_lines); new_lines[idx] = new_line
                    patches.append(_diff(repo, target, "\n".join(new_lines) + "\n", r,
                                         f"Point dead reference at {ev.file}:{ev.line} to a placeholder to fix manually."))
                    used_targets.add(str(target))
    return patches[:max_patches]


def apply_patch(repo: Path, patch: Patch) -> None:
    """Apply by re-deriving target content from the diff's +/- lines (simple, single-hunk-safe)."""
    # Our generated diffs are multi-line but we apply via `patch` semantics on the
    # exact old lines: parse removed/added lines in order.
    target = repo / patch.target_file
    old_lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
    removed, added = [], []
    for line in patch.diff.splitlines():
        if line.startswith("---") or line.startswith("+++") or line.startswith("@@"):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    if not removed and added:
        # pure append (verification/stop blocks)
        new = old_lines
        # added lines follow the retained old text; find insertion by appending non-context tail
        # difflib kept all old lines as context, so new = old with added inserted at end of hunk:
        # simplest correct for our appends: old.rstrip + added block (added lines are exactly the block)
        new = old_lines + added
        # dedupe: if we appended at end but hunk inserted before trailing blank lines, fine for markdown
        target.write_text("\n".join(new) + "\n", encoding="utf-8")
        return
    # replace removed sequence with added sequence (contiguous for our patches)
    start = None
    for i in range(len(old_lines) - len(removed) + 1):
        if old_lines[i:i + len(removed)] == removed:
            start = i; break
    if start is None:
        raise ValueError(f"patch does not apply cleanly to {patch.target_file}")
    new = old_lines[:start] + added + old_lines[start + len(removed):]
    target.write_text("\n".join(new) + "\n", encoding="utf-8")
