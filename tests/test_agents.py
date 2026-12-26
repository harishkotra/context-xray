from pathlib import Path

from xray.agents import build_agents
from xray.config import load_config

FIXTURE = Path(__file__).parent.parent / "fixtures" / "conflict-repo"


def test_adk_agents_construct_with_explicit_tool_lists():
    cfg = load_config(Path(__file__).parent.parent / "xray.toml")
    agents = build_agents(cfg, FIXTURE)
    assert set(agents) == {"cartographer", "auditor", "surgeon", "reporter"}
    carto_tools = [getattr(t, "__name__", "") for t in agents["cartographer"].tools]
    assert carto_tools == ["list_files", "read_file", "stat_path"]
    # the auditor may only confirm/downgrade: it gets no filesystem tools
    assert not agents["auditor"].tools
