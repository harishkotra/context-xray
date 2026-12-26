# Verification log (real outputs, run date 2026-12-26)

## 1. Three repos

| Repo | Score | Grade | HTML |
|---|---:|---|---|
| this repo (`reports/own-repo/`) | 100/100 | A | 6,286 bytes |
| `google/adk-python` @ 229e79b, depth-1 clone (`reports/oss-adk-python/`) | 76/100 | B | 18,682 bytes |
| `fixtures/conflict-repo/` (`reports/conflict-repo/`) | 28/100 | F | 9,893 bytes |

Honest note on the own-repo 100: the first run scored 57 and exposed five
real false positives (rules 1, 7, 9, 11, 12 — e.g. `always-loaded` counting
as "always", `ceil(chars/4)` counted as a dead path, `model=model` counted
as a hardcoded model). Each was fixed with a narrower, evidence-based rule,
and the fixture scans were excluded from the parent repo scan (`fixtures/`
is test data, not this repo's harness). The remaining own-repo deductions
were fixed in the instructions themselves (bounded tool output). The OSS
76 stands as-is: `google/adk-python` has no verification section and no
stop condition in its `AGENTS.md` (-8, -8), and skill tables use
package-relative module shorthand that rule 11 cannot resolve (-5).

Rule 1 on the fixture cites both lines:

```
rule 1 Conflicting instructions: fail (-14) at CLAUDE.md:3 —
  Contradictory clauses in two always-loaded files share
  ['committing', 'pytest', 'run'] with opposite modals.
  CLAUDE.md:3  "Always run pytest before committing."
  AGENTS.md:3  "Never run pytest before committing."
```

## 2. Determinism

```
run1=28 run2=28 identical=True
[(1,'fail',0),(2,'fail',0),(3,'fail',0),(4,'pass',13),(5,'warn',4),
 (6,'fail',0),(7,'warn',3),(8,'fail',0),(9,'warn',2),(10,'pass',6),
 (11,'fail',0),(12,'fail',0)]
```

## 3. Token accounting (method labelled)

```
token method: tiktoken-cl100k_base
CLAUDE.md chars=372 tokens=88 method=tiktoken-cl100k_base
AGENTS.md chars=302 tokens=68 method=tiktoken-cl100k_base
README.md chars=156 tokens=32 method=tiktoken-cl100k_base
```

With tiktoken unavailable the method becomes `estimate-ceil(chars/4)` and is
labelled as an estimate in both HTML and JSON.

## 4. Dead references

Fixture copy with `docs/setup.md` renamed to `docs/broken-setup.md` in
`CLAUDE.md` (line 7): rule 11 fails citing exactly `CLAUDE.md:7` with the
real line quote. See `dead-reference.txt`.

## 5. Apply / delta / revert

```
Applied 2 patch(es): 28 -> 43 (delta +15)
```

Rule 2 fixed (+11) and rule 5 warn→pass (+4, the replacement text contains a
verify instruction). Rule 1 still fails afterwards: the fixture contains a
second contradicting pair (`force-push`), and only 2 patches are proposed
per run — an honest limitation, visible in the post-apply report.
`git checkout -- fixtures/conflict-repo/` then re-running returns **28**.

## 6. report.json score object + config

```
$ python -m xray config
{"base_url": "https://api.particle.ai/v1", "model": "deepseek-v4.1-flash",
 "api_key_env": "PARTICLE_API_KEY", "api_key": "(not set)",
 "weights_sum": 100, "source": ".../xray.toml"}

$ python -m xray test-connection
POST https://api.particle.ai/v1/chat/completions model=deepseek-v4.1-flash api_key=NOT SET
HTTP 401 {"error":{"code":"invalid_bearer_credential", ...}}
```

No API key was present in this environment, so the model-confirmation path
(`--use-model`) was not exercised against a live model; it is covered by
construction tests (`tests/test_agents.py`) and any failure leaves the
deterministic result untouched. The endpoint itself answered with a real
401, printed verbatim above.

Weights note: the spec's weight list sums to 105, not 100. Weights were
renormalised by largest-remainder (14,11,9,13,8,8,7,9,5,6,5,5) so the score
is genuinely out of 100; see `src/xray/rules/engine.py`.

## Tests

```
18 passed
```
