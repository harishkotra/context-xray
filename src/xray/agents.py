"""ADK multi-agent surface (Google ADK 2.16.1).

Cartographer / Auditor / Surgeon / Reporter are real ADK `Agent`s with explicit
tool lists and a LiteLLM model (OpenAI-compatible `api_base`). The deterministic
pipeline in `pipeline.py` does the scoring; the model is only consulted, on
explicit request (`--use-model`), to *downgrade* judgement-heavy hits (rules 1
and 9). It can never invent a hit or upgrade a pass, so a default (no-model)
run is bit-for-bit deterministic.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from .config import api_key
from .discovery import IGNORED_DIRS, discover
from .models import RuleResult

try:  # ADK is a hard dependency, but keep import errors legible in --help paths
    from google.adk.agents import Agent
    from google.adk.models.lite_llm import LiteLlm
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    _ADK_OK = True
except Exception:  # pragma: no cover
    _ADK_OK = False


def _model(cfg: dict):
    key = api_key(cfg)
    kwargs = {"api_base": cfg["base_url"]}
    if key:
        kwargs["api_key"] = key
    return LiteLlm(model=f"openai/{cfg['model']}", **kwargs)


def make_toolset(repo: Path):
    """Cartographer tools bound to one repo root."""
    root = repo.resolve()

    def list_files() -> dict:
        """List candidate agent-context files under the repo root."""
        found = []
        for rel in ["CLAUDE.md", "AGENTS.md", "GEMINI.md", ".cursorrules", ".cursor/rules",
                    ".github/copilot-instructions.md", "README.md", ".claude/settings.json",
                    "mcp.json", ".mcp.json", "hooks"]:
            if (root / rel).exists():
                found.append(rel)
        found += [str(p.relative_to(root)) for p in sorted(root.rglob("SKILL.md"))
                  if not any(x in IGNORED_DIRS for x in p.relative_to(root).parts)]
        return {"files": found}

    def read_file(path: str) -> dict:
        """Read a repo-relative file (rejects paths outside the repo)."""
        p = (root / path).resolve()
        if root not in p.parents and p != root:
            return {"error": "path outside repo"}
        return {"text": p.read_text(encoding="utf-8", errors="ignore")[:20000]} if p.is_file() else {"error": "not found"}

    def stat_path(path: str) -> dict:
        p = (root / path).resolve()
        if root not in p.parents and p != root:
            return {"error": "path outside repo"}
        return {"exists": p.exists(), "chars": len(p.read_text(encoding="utf-8", errors="ignore")) if p.is_file() else 0}

    return [list_files, read_file, stat_path]


def build_agents(cfg: dict, repo: Path) -> dict:
    """Construct the four ADK agents. Raises if ADK/LiteLLM extras are unavailable."""
    if not _ADK_OK:
        raise RuntimeError("google-adk[extensions] not importable; pip install 'google-adk[extensions]==2.16.1'")
    tools = make_toolset(repo)
    model = _model(cfg)
    agents = {
        "cartographer": Agent(name="Cartographer", model=model,
                              description="Walks the repo and fills a ContextMap.",
                              instruction="Use list_files, read_file and stat_path to inventory agent-context files. Report paths, sizes and loaded mode.",
                              tools=tools),
        "auditor": Agent(name="Auditor", model=model,
                         description="Confirms judgement-heavy rule hits (1 and 9) only; may downgrade, never invent.",
                         instruction="You are given deterministic rule hits with quoted evidence. Reply with JSON: {\"downgrade\": [rule_ids]} listing only hits that are clearly false positives. Never add new hits.",
                         tools=[]),
        "surgeon": Agent(name="Surgeon", model=model,
                         description="Proposes minimal unified-diff patches for fails.",
                         instruction="Propose minimal unified diffs against real files. No new files, no whole-file rewrites.",
                         tools=tools),
        "reporter": Agent(name="Reporter", model=model,
                          description="Writes xray.html and report.json from a scored report.",
                          instruction="Summarise the score, top deductions with file:line, and the patch list.",
                          tools=[]),
    }
    return agents


async def _run_auditor(cfg: dict, repo: Path, results: list[RuleResult]) -> str:
    agents = build_agents(cfg, repo)
    hits = [r for r in results if r.id in (1, 9) and r.status in ("warn", "fail") and r.evidence]
    if not hits:
        return "model confirmation skipped: no rule 1/9 hits"
    payload = [{"rule": r.id, "status": r.status,
                "evidence": [{"file": e.file, "line": e.line, "quote": e.quote} for e in r.evidence]} for r in hits]
    prompt = ("These hits were produced by deterministic rules. Reply ONLY with JSON "
              "{\"downgrade\": [<rule ids that are clearly false positives>]}. Never invent hits.\n" + json.dumps(payload))
    session_service = InMemorySessionService()
    await session_service.create_session(app_name="context-xray", user_id="xray", session_id="s1")
    runner = Runner(agent=agents["auditor"], app_name="context-xray", session_service=session_service)
    from google.genai import types
    final_text = ""
    async for event in runner.run_async(user_id="xray", session_id="s1",
                                        new_message=types.Content(role="user", parts=[types.Part(text=prompt)])):
        if event.is_final_response() and event.content and event.content.parts:
            final_text = "".join(p.text or "" for p in event.content.parts)
    downgrade: list[int] = []
    try:
        start, end = final_text.index("{"), final_text.rindex("}") + 1
        downgrade = json.loads(final_text[start:end]).get("downgrade", [])
    except Exception:
        return f"model confirmation: could not parse reply, no downgrade applied ({final_text[:120]!r})"
    changed = []
    for r in results:
        if r.id in downgrade and r.status == "fail":
            r.status = "warn"; r.earned = r.weight // 2
            r.detail += " [model-confirmed false positive: downgraded fail->warn]"
            changed.append(r.id)
    return f"model confirmation applied; downgraded rules: {changed or 'none'}"


def confirm_with_model(cfg: dict, repo: Path, results: list[RuleResult]) -> str:
    """Synchronous wrapper; any failure leaves deterministic results untouched."""
    try:
        return asyncio.run(_run_auditor(cfg, repo, results))
    except Exception as exc:  # model/network errors must never change the score
        return f"model confirmation failed ({type(exc).__name__}: {exc}); deterministic result kept"
