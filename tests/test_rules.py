import json
from datetime import date
from pathlib import Path

import pytest

from xray.discovery import discover
from xray.pipeline import build_report
from xray.rules.engine import DEFAULT_WEIGHTS, run_rules

FIXTURE = Path(__file__).parent.parent / "fixtures" / "conflict-repo"
RUN_DATE = date(2026, 12, 31)


def results_for(path, when=RUN_DATE):
    cmap = discover(path, run_date=when)
    return cmap, {r.id: r for r in run_rules(cmap)}


def test_weights_sum_100():
    assert sum(DEFAULT_WEIGHTS.values()) == 100


def test_rule1_fires_on_fixture_and_cites_both_lines():
    _, by_id = results_for(FIXTURE)
    r = by_id[1]
    assert r.status == "fail"
    files = {e.file for e in r.evidence}
    assert files == {"CLAUDE.md", "AGENTS.md"}
    assert all(e.quote for e in r.evidence)


@pytest.mark.parametrize("rule_id", [1, 2, 3, 6, 8, 11])
def test_fixture_fails_expected_rules(rule_id):
    _, by_id = results_for(FIXTURE)
    assert by_id[rule_id].status == "fail", by_id[rule_id]
    assert by_id[rule_id].evidence


def test_every_non_pass_has_evidence():
    _, by_id = results_for(FIXTURE)
    for r in by_id.values():
        if r.status != "pass":
            assert r.evidence, r


def test_fixture_rule5_is_warn():
    # fixture says "run pytest" (a check) but has no verification instruction
    _, by_id = results_for(FIXTURE)
    assert by_id[5].status == "warn"
    assert by_id[5].evidence


def test_secret_value_never_echoed():
    cmap = discover(FIXTURE, run_date=RUN_DATE)
    by_id = {r.id: r for r in run_rules(cmap)}
    assert "sk-fixture" not in json.dumps([e.model_dump() for e in by_id[8].evidence])


def test_determinism_same_repo_twice():
    cfg_weights = dict(DEFAULT_WEIGHTS)
    a = build_report(FIXTURE, {"weights": cfg_weights}, run_date=RUN_DATE).report
    b = build_report(FIXTURE, {"weights": cfg_weights}, run_date=RUN_DATE).report
    assert a.score == b.score
    assert [(r.id, r.status) for r in a.rules] == [(r.id, r.status) for r in b.rules]


def test_clean_repo_scores_high(tmp_path):
    (tmp_path / "AGENTS.md").write_text(
        "# Agents\n\n"
        "## Verification\nRun the test suite and re-read your diff before finishing.\n\n"
        "## Stop condition\nStop when tests pass, or after 5 steps.\n\n"
        "Read at most the first 100 lines of a file; read at most 3 files per task.\n"
        "Model endpoint: set base_url in xray.toml or XRAY_BASE_URL.\n")
    _, by_id = results_for(tmp_path)
    assert by_id[1].status == "pass"
    assert by_id[5].status == "pass"
    assert by_id[6].status == "pass"
    assert by_id[2].status == "pass"


def test_dead_reference_cites_exact_line(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# A\n\nSee `docs/nope/missing.md` for setup.\n")
    _, by_id = results_for(tmp_path)
    assert by_id[11].status == "fail"
    assert by_id[11].evidence[0].line == 3
    assert by_id[11].evidence[0].file == "AGENTS.md"
