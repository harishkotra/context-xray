from __future__ import annotations

from pydantic import BaseModel, Field


class Evidence(BaseModel):
    file: str
    line: int
    quote: str


class FileEntry(BaseModel):
    path: str  # repo-relative, forward slashes
    kind: str  # instruction|skill|hook|config|tool_doc|readme_section
    loaded_mode: str  # always|lazy
    chars: int
    tokens: int
    token_method: str
    lines: int
    frontmatter: dict = Field(default_factory=dict)
    referenced_paths: list[str] = Field(default_factory=list)
    # text is kept in memory for rule evaluation; excluded from report serialisation
    text: str = Field(default="", exclude=True)
    line_offset: int = 0  # README section start (1-based line of first kept line is offset+1)


class ContextMap(BaseModel):
    repo_path: str
    run_date: str
    token_method: str
    files: list[FileEntry] = Field(default_factory=list)
    missing_expected: list[str] = Field(default_factory=list)

    @property
    def always_files(self) -> list[FileEntry]:
        return [f for f in self.files if f.loaded_mode == "always"]

    @property
    def lazy_files(self) -> list[FileEntry]:
        return [f for f in self.files if f.loaded_mode == "lazy"]

    def always_tokens(self) -> int:
        return sum(f.tokens for f in self.always_files)

    def lines_of(self, entry: FileEntry) -> list[tuple[int, str]]:
        """(absolute_line_number, line_text) for an entry."""
        return [
            (entry.line_offset + i + 1, line)
            for i, line in enumerate(entry.text.splitlines())
        ]


class RuleResult(BaseModel):
    id: int
    name: str
    weight: int
    status: str  # pass|warn|fail
    earned: int
    detail: str
    evidence: list[Evidence] = Field(default_factory=list)


class Patch(BaseModel):
    rule_id: int
    rule_name: str
    target_file: str
    diff: str
    description: str


class Report(BaseModel):
    repo_path: str
    run_date: str
    score: int
    grade: str
    token_method: str
    always_loaded_tokens: int
    always_loaded_chars: int
    pct_of_200k_window: float
    tokens_per_turn: int
    files_found: int
    files_always: int
    files_lazy: int
    arithmetic: str
    rules: list[RuleResult]
    files: list[dict]
    patches: list[Patch] = Field(default_factory=list)
    model_confirmation: str = "not requested (deterministic run)"
    weights: dict = Field(default_factory=dict)
