# context-xray

Point it at any repo and it X-rays the agent context, scores it out of 100
with cited evidence, and ships the patches that raise the score.

Everyone is tuning their agent harness by feel. This produces a number, a
picture, and a patch. Every rule is deterministic — the same repo gets the
same score twice — and every deduction quotes the real `file:line` that
caused it. The HTML report draws the context window as a stack of layers,
with the expensive, stale, and contradictory parts lit up like a cross-section.

## The score loop

```
$ python -m xray /path/to/repo
context-xray 0.1.0  score 42/100  grade D
always-loaded: 5123 tokens (20492 chars) = 2.562% of 200k, 5123 tokens/turn; files 9 (always 4, on-demand 5)
Top deductions
  rule 1 Conflicting instructions: fail (-15) at CLAUDE.md:3 — ...
  rule 4 Token bloat on the always-loaded path: fail (-14) at AGENTS.md:1 — ...
  ...
report: xray-out/xray.html (12345 bytes)
```

Apply the two proposed patches, re-run with `--baseline xray-out/report.json`:

```
$ python -m xray /path/to/repo --apply --baseline xray-out/report.json
```

`--apply` writes at most 2 patches, re-runs the rules, and prints the score
delta. If a patch lowers the score it is reverted and the tool says so.

Outputs per run: a single self-contained `xray.html` (inline SVG, no server,
no build), `report.json`, and `patches/*.diff`.

## The 12 rules

Weights sum to 100. Pass earns the full weight, warn earns half, fail earns 0;
the arithmetic is printed in the HTML and JSON so the number cannot be
hand-waved.

| # | Rule | Weight |
|---|------|-------:|
| 1 | Conflicting instructions (allow vs forbid the same action, across files) | 15 |
| 2 | Stale facts (hardcoded dates / "current year" older than 90 days) | 12 |
| 3 | Duplicated rules (same normalised rule in 2+ always-loaded files) | 10 |
| 4 | Token bloat on the always-loaded path (<1500 excellent, 1500–4000 warn, >4000 fail) | 14 |
| 5 | No verification section | 8 |
| 6 | No stop condition | 8 |
| 7 | Unbounded tool output (read/run/call with no size or pagination limit) | 7 |
| 8 | Secrets in context (location only, value never echoed) | 10 |
| 9 | Unfalsifiable claims ("always", "100%", "guaranteed" with no measurable check) | 5 |
| 10 | Tool description overload (>400 chars, or >20 tools in one config) | 6 |
| 11 | Dead references (paths named in context that do not exist) | 5 |
| 12 | Model config absent (no documented endpoint, or a hardcoded model name) | 5 |

## What it reads

Discovery, in order, recording what was actually found:

- Instruction files: `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `.cursorrules`,
  `.cursor/rules/*`, `.github/copilot-instructions.md`, and the
  agent-instructions section of `README.md`.
- Skills: `**/SKILL.md` with frontmatter parsed (lazily loaded).
- Hooks and config: `.claude/settings.json`, `hooks/*`, `mcp.json`, `.mcp.json`.
- Tool docs: files referenced by those configs.

Every file is classified always-loaded (instruction files, hooks) or
lazily loaded (skills, references), because that distinction is what the
score is about.

## Agents (Google ADK 2.16)

Four ADK agents with explicit tool lists (`google-adk==2.16.1`):

- **Cartographer** — `list_files`, `read_file`, `stat_path`; fills the `ContextMap`.
- **Auditor** — runs the 12 deterministic rules in `src/xray/rules/engine.py` as pure functions;
  for the two judgement-heavy rules (1 and 9) it may ask the model to confirm,
  and the model may only *downgrade* a hit, never invent one (`--use-model`).
  A default run makes no model call, so scoring is deterministic.
- **Surgeon** — minimal unified-diff patches for fails. No new files, no
  whole-file rewrites, max 2 per run.
- **Reporter** — writes `xray.html` and `report.json`.

The model connection uses ADK's LiteLLM path with an OpenAI-compatible
`api_base` from config (default `https://api.particle.ai/v1`,
`deepseek-v4.1-flash`).

## Token accounting

Tokens use tiktoken `cl100k_base` when installed. Otherwise the tool reports
`ceil(chars/4)` and labels it an estimate in both the HTML and the JSON.
An estimate is never presented as a measurement. The report also gives
"tokens per turn" for the always-loaded set and its percentage of a 200k window.

## Configuration

There is no server UI; configuration is a CLI plus a persisted file:

```
$ python -m xray config                 # effective config, secrets masked
$ python -m xray test-connection        # one real API call, real error text
$ python -m xray scan --init-config     # write a default xray.toml
```

`xray.toml` holds `base_url`, `model`, `api_key_env` (the *name* of the env
var, never the key), and per-rule `[weights]`. `.env` stays out of git
(`.env.example` shows the shape). Presets: `particle` (default), `lmstudio`
(`http://localhost:1234/v1`), `ollama` (`http://localhost:11434/v1`), and
`gemini` (Gemini's OpenAI-compatible endpoint) — see `python -m xray config --preset ollama`.

## Install

Requires Python 3.11+ (developed on 3.12; note `google-adk[extensions]`
pins a LiteLLM that does not yet support Python 3.15, so use 3.11–3.13).

```
python3.12 -m venv .venv
.venv/bin/pip install "google-adk[extensions]==2.16.1" httpx pydantic rich jinja2 tiktoken
.venv/bin/pip install -e .   # or run with PYTHONPATH=src
```

## Instructions for coding agents

This section is what context-xray itself reads when it scans this repo: the
rules above are the harness, and they apply here too. Keep instruction
changes minimal, verify with `.venv/bin/python -m pytest -q`, and stop when
the tests pass — see `AGENTS.md` for the full working rules and stop condition.

![X-ray report for fixtures/conflict-repo](docs/xray-screenshot.png)

## Verification evidence

See `reports/` for the three HTML reports kept as evidence (this repo, a
public OSS repo, and `fixtures/conflict-repo/`), plus the determinism,
token-accounting, dead-reference, and apply/revert outputs recorded in the
accompanying verification log.
