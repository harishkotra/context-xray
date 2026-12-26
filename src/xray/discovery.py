from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from .models import ContextMap, FileEntry
from .tokens import count_tokens, token_method

IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".tox", "dist", "build", ".mypy_cache"}
MAX_FILE_BYTES = 512 * 1024

INSTRUCTION_FILES = [
    "CLAUDE.md",
    "AGENTS.md",
    "GEMINI.md",
    ".cursorrules",
    ".github/copilot-instructions.md",
]
CONFIG_FILES = [".claude/settings.json", "mcp.json", ".mcp.json"]

_PATH_RE = re.compile(
    r"`([^`\n]{1,120})`"
    r"|\]\(([^)\n]{1,120})\)"
)


def extract_references(text: str) -> list[str]:
    refs: list[str] = []
    for m in _PATH_RE.finditer(text):
        cand = next((g for g in m.groups() if g), "").strip()
        if not cand or " " in cand or "<" in cand or ">" in cand or "$" in cand or "(" in cand or ")" in cand:
            continue
        if cand.startswith(("http://", "https://", "mailto:", "#")):
            continue
        cand = cand.split("#")[0].rstrip(".,;:)")
        if not cand or cand in refs:
            continue
        # bare word.command style backtick tokens are not paths
        if "/" not in cand and "." not in cand:
            continue
        refs.append(cand)
    return refs


def _read(path: Path) -> str | None:
    try:
        if path.is_file() and path.stat().st_size <= MAX_FILE_BYTES:
            return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    return None


def _parse_frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out = {}
    for line in text[3:end].splitlines():
        if ":" in line and not line.startswith((" ", "\t", "-")):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip("\"'")
    return out


def _readme_agent_section(text: str) -> tuple[str, int] | None:
    """Return (section_text, line_offset) for a section that addresses agents, else None."""
    lines = text.splitlines()
    heading_idx = [i for i, l in enumerate(lines) if re.match(r"^#{1,4}\s", l)]
    agent_re = re.compile(r"\b(agent|ai assistant|coding agent|for ai|instructions for agents)\b", re.I)
    for n, start in enumerate(heading_idx):
        end = heading_idx[n + 1] if n + 1 < len(heading_idx) else len(lines)
        header = lines[start]
        body = "\n".join(lines[start:end])
        if agent_re.search(header) or ("agent" in header.lower() and len(body) > 40):
            return "\n".join(lines[start:end]), start
    return None


def discover(repo: Path, run_date: date | None = None) -> ContextMap:
    repo = repo.resolve()
    run_date = run_date or date.today()
    cmap = ContextMap(repo_path=str(repo), run_date=run_date.isoformat(), token_method=token_method())
    seen: set[str] = set()

    def add(rel: str, kind: str, mode: str, text: str, line_offset: int = 0) -> FileEntry:
        toks, method = count_tokens(text)
        e = FileEntry(
            path=rel.replace("\\", "/"),
            kind=kind,
            loaded_mode=mode,
            chars=len(text),
            tokens=toks,
            token_method=method,
            lines=len(text.splitlines()),
            frontmatter=_parse_frontmatter(text) if kind == "skill" else {},
            referenced_paths=extract_references(text),
            text=text,
            line_offset=line_offset,
        )
        cmap.files.append(e)
        seen.add(e.path)
        return e

    # 1. instruction files (always loaded), in spec order
    for rel in INSTRUCTION_FILES:
        p = repo / rel
        txt = _read(p)
        if txt is None:
            cmap.missing_expected.append(rel)
            continue
        add(rel, "instruction", "always", txt)

    for p in sorted((repo / ".cursor" / "rules").glob("*")) if (repo / ".cursor" / "rules").is_dir() else []:
        txt = _read(p)
        if txt is not None:
            add(str(p.relative_to(repo)), "instruction", "always", txt)

    # README: only its agent-instructions section
    readme = repo / "README.md"
    txt = _read(readme)
    if txt is not None:
        sec = _readme_agent_section(txt)
        if sec is not None:
            add("README.md", "readme_section", "always", sec[0], line_offset=sec[1])
        else:
            cmap.missing_expected.append("README.md(agent-section)")

    # 2. skills (lazy). `fixtures/` holds test data, not this repo's harness,
    # unless the repo being scanned IS inside a fixtures tree.
    in_fixtures = "fixtures" in repo.parts
    for p in sorted(repo.rglob("SKILL.md")):
        parts = p.relative_to(repo).parts
        if any(part in IGNORED_DIRS for part in parts):
            continue
        if not in_fixtures and parts and parts[0] == "fixtures":
            continue
        txt = _read(p)
        if txt is None:
            continue
        add(str(p.relative_to(repo)), "skill", "lazy", txt)

    # 3. hooks + config (always)
    hooks = repo / "hooks"
    if hooks.is_dir():
        for p in sorted(hooks.rglob("*")):
            if p.is_file():
                txt = _read(p)
                if txt is not None:
                    add(str(p.relative_to(repo)), "hook", "always", txt)
    for rel in CONFIG_FILES:
        txt = _read(repo / rel)
        if txt is not None and rel not in seen:
            add(rel, "config", "always", txt)
    settings = repo / ".claude" / "settings.json"
    # (already covered by CONFIG_FILES)

    # 4. tool docs referenced by configs/hooks (lazy, existing files only)
    extra: list[Path] = []
    for f in list(cmap.files):
        if f.kind not in ("config", "hook"):
            continue
        for ref in f.referenced_paths:
            cand = (repo / ref.split("*")[0]).resolve() if "/" in ref else (repo / ref)
            try:
                cand = cand.resolve()
                cand.relative_to(repo)
            except (ValueError, RuntimeError):
                continue
            if cand.is_file() and str(cand.relative_to(repo)).replace("\\", "/") not in seen:
                extra.append(cand)
    for p in extra:
        rel = str(p.relative_to(repo)).replace("\\", "/")
        if rel in seen:
            continue
        txt = _read(p)
        if txt is not None and p.suffix.lower() in {".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".sh", ".py"}:
            add(rel, "tool_doc", "lazy", txt)

    return cmap


def parse_json_safe(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None
