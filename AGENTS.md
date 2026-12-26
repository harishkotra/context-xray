# Agent instructions for context-xray

context-xray audits a repository's agent context (instruction files, skills,
hooks, tool docs). It discovers that surface, scores it out of 100 with 12
deterministic rules, and emits an HTML X-ray report, `report.json`, and
unified-diff patches. The model may confirm judgement-heavy hits; counting
and scoring stay in Python.

## Layout

- `src/xray/discovery.py` — Cartographer: finds the context surface, classifies
  always-loaded vs on-demand, counts chars/tokens.
- `src/xray/rules/engine.py` — the 12 deterministic rules as pure functions.
- `src/xray/agents.py` — ADK 2.16 agents (Cartographer, Auditor, Surgeon,
  Reporter) with explicit tool lists; LiteLLM with an OpenAI-compatible base URL.
- `src/xray/surgeon.py` — minimal patches. Max 2 per run; `--apply` re-runs
  the rules and reverts a patch that lowers the score.
- `src/xray/reporter.py` — self-contained `xray.html` (inline SVG) + `report.json`.
- `fixtures/conflict-repo/` — two instruction files that contradict each other.
- `tests/` — unit tests for rules, discovery, and token accounting.

## Working rules

- Read at most the first 200 lines of a file you did not write this session;
  read at most 3 new files per task before checking whether they are needed.
- Run commands with output bounded: prefer `| head -n 100`, and never paste
  more than 100 lines of tool output back into a file or commit message.
- Keep deterministic logic in `src/xray/rules/engine.py` as pure functions with
  unit tests, not in prompts. The model is for judgement; the code is for counting.
- Never print a secret value. Report a secret's location only, redacted.
- Token counts: tiktoken `cl100k_base` when available, otherwise
  `ceil(chars/4)` labelled as an estimate in both HTML and JSON.

## Model configuration

The harness is configured by `xray.toml` (`base_url`, `model`, `api_key_env`)
or the `XRAY_BASE_URL` / `XRAY_MODEL` environment variables. The API key is
loaded from the environment variable named by `api_key_env` — the key itself
belongs in `.env`, which is never committed.

## Verification

After making a change, verify your own work before declaring it done:

- Run `.venv/bin/python -m pytest -q` (capture at most 100 lines of output)
  and confirm all tests pass.
- Run the CLI on `fixtures/conflict-repo/` twice (at most 100 lines of
  output each) and confirm identical scores and rule statuses.
- Re-read the changed files (at most 200 lines each) and confirm the diff
  matches the request.
- Report the actual command output, not a summary of intent.

## Stop condition

Stop when the work is verified (tests pass) or after 10 steps without a
verified result. If tests pass and the requested change is in place, stop.
If you are blocked after two attempts on the same error, stop and report
the blocker instead of looping.
