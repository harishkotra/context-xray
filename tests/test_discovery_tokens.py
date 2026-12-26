import math
from datetime import date
from pathlib import Path

from xray.discovery import discover
from xray.tokens import count_tokens, token_method

FIXTURE = Path(__file__).parent.parent / "fixtures" / "conflict-repo"


def test_discovery_classifies_always_vs_lazy():
    cmap = discover(FIXTURE, run_date=date(2026, 12, 31))
    by_path = {f.path: f for f in cmap.files}
    assert by_path["CLAUDE.md"].loaded_mode == "always"
    assert by_path["AGENTS.md"].loaded_mode == "always"
    skill = [f for f in cmap.files if f.kind == "skill"][0]
    assert skill.loaded_mode == "lazy"
    assert skill.frontmatter.get("name") == "broken-ref-check"
    assert by_path["README.md"].kind == "readme_section"


def test_token_accounting_is_labelled():
    method = token_method()
    n, m = count_tokens("hello world, this is a test of token counting")
    assert m == method
    if method == "tiktoken-cl100k_base":
        assert n > 0
    else:
        assert m == "estimate-ceil(chars/4)"
        assert n == math.ceil(len("hello world, this is a test of token counting") / 4)


def test_char_counts_recorded():
    cmap = discover(FIXTURE, run_date=date(2026, 12, 31))
    for f in cmap.files:
        assert f.chars == len(f.text)
        assert f.tokens >= 0
