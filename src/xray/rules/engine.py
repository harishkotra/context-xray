"""The 12 deterministic rules. Pure functions over a ContextMap.

Every non-pass result carries evidence {file, line, quote} quoting a real line.
Score arithmetic: pass earns the full weight, warn earns weight//2, fail earns 0.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from ..models import ContextMap, Evidence, RuleResult

RULE_NAMES = {
    1: "Conflicting instructions",
    2: "Stale facts",
    3: "Duplicated rules",
    4: "Token bloat on the always-loaded path",
    5: "No verification section",
    6: "No stop condition",
    7: "Unbounded tool output",
    8: "Secrets in context",
    9: "Unfalsifiable claims",
    10: "Tool description overload",
    11: "Dead references",
    12: "Model config absent",
}
# Spec weights (15,12,10,14,8,8,7,10,5,6,5,5) sum to 105, not 100; renormalised
# by largest-remainder so the score is genuinely out of 100.
DEFAULT_WEIGHTS = {1: 14, 2: 11, 3: 9, 4: 13, 5: 8, 6: 8, 7: 7, 8: 9, 9: 5, 10: 6, 11: 5, 12: 5}
assert sum(DEFAULT_WEIGHTS.values()) == 100

STOPWORDS = {
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "with", "you", "your",
    "is", "are", "it", "this", "that", "be", "by", "at", "as", "from", "must", "should",
    "always", "never", "do", "not", "no", "can", "may", "allow", "allowed", "forbid",
    "forbidden", "required", "when", "before", "after", "if", "then",
}
POSITIVE = re.compile(r"\b(always|allow|allowed|must|should|do|may|can|required)\b", re.I)
NEGATIVE = re.compile(r"\b(never|do not|don't|must not|forbidden|forbid|no)\b", re.I)


def _earned(weight: int, status: str) -> int:
    return weight if status == "pass" else (weight // 2 if status == "warn" else 0)


def _result(rid: int, weights: dict, status: str, detail: str, evidence: list[Evidence]) -> RuleResult:
    w = weights[rid]
    if status != "pass" and not evidence:
        raise ValueError(f"rule {rid} fired without evidence")
    return RuleResult(id=rid, name=RULE_NAMES[rid], weight=w, status=status,
                      earned=_earned(w, status), detail=detail, evidence=evidence)


def _anchor(cmap: ContextMap) -> Evidence:
    """Evidence anchor for absence rules: the first real line of the first always file."""
    for f in cmap.always_files:
        lines = f.text.splitlines()
        if lines:
            return Evidence(file=f.path, line=f.line_offset + 1, quote=lines[0].strip()[:160])
    return Evidence(file="(no always-loaded files found)", line=1, quote="(searched: no instruction files present)")


# --- Rule 1 ---------------------------------------------------------------
def _clause(line: str):
    neg = bool(NEGATIVE.search(line))
    pos = bool(POSITIVE.search(line))
    if neg == pos:  # both or neither: polarity ambiguous
        return None
    tokens = {t.rstrip(".-/") for t in re.findall(r"[a-z0-9_./-]+", line.lower()) if t.rstrip(".-/") not in STOPWORDS and len(t.rstrip(".-/")) > 1}
    return ("neg" if neg else "pos", tokens)


def rule1(cmap: ContextMap, weights: dict) -> RuleResult:
    clauses = []  # (polarity, tokens, Evidence)
    for f in cmap.always_files:
        for lineno, line in cmap.lines_of(f):
            c = _clause(line)
            if c and len(c[1]) >= 2:
                clauses.append((c[0], c[1], Evidence(file=f.path, line=lineno, quote=line.strip()[:200])))
    for i in range(len(clauses)):
        for j in range(i + 1, len(clauses)):
            (p1, t1, e1), (p2, t2, e2) = clauses[i], clauses[j]
            if p1 == p2 or e1.file == e2.file:
                continue
            shared = t1 & t2
            if len(shared) >= 3:
                return _result(1, weights, "fail",
                               f"Contradictory clauses in two always-loaded files share {sorted(shared)} with opposite modals.",
                               [e1, e2])
    return _result(1, weights, "pass", "No cross-file contradictory clause pair found.", [])


# --- Rule 2 ---------------------------------------------------------------
def rule2(cmap: ContextMap, weights: dict) -> RuleResult:
    run = date.fromisoformat(cmap.run_date)
    cutoff = run - timedelta(days=90)
    hits: list[Evidence] = []
    detail_bits = []
    for f in cmap.files:
        for lineno, line in cmap.lines_of(f):
            found = None
            for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", line):
                try:
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                except ValueError:
                    continue
                if d < cutoff:
                    found = f"date {d.isoformat()} is {(run - d).days}d old (>90d)"
                    break
            if not found:
                m = re.search(r"\bcurrent (?:year|date)(?:\s+is)?\s*(20\d\d)\b", line, re.I)
                if m and int(m.group(1)) < run.year:
                    found = f"'current year' says {m.group(1)}, run year is {run.year}"
            if not found:
                m = re.search(r"\b(?:as of|since)\s+((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+20\d\d|\d{4})\b", line, re.I)
                if m:
                    yr = re.search(r"(20\d\d)", m.group(1))
                    if yr and int(yr.group(1)) < run.year:
                        found = f"stale timestamp '{m.group(1)}'"
            if found:
                hits.append(Evidence(file=f.path, line=lineno, quote=line.strip()[:200]))
                detail_bits.append(found)
    if hits:
        return _result(2, weights, "fail", "; ".join(detail_bits[:3]) + ".", hits[:4])
    return _result(2, weights, "pass", "No hardcoded date/version older than 90 days relative to run date.", [])


# --- Rule 3 ---------------------------------------------------------------
def _norm(line: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", line.lower()).strip()


def rule3(cmap: ContextMap, weights: dict) -> RuleResult:
    seen: dict[str, Evidence] = {}
    dup: list[Evidence] = []
    for f in cmap.always_files:
        file_seen: set[str] = set()
        for lineno, line in cmap.lines_of(f):
            n = _norm(line)
            if len(n) < 24 or n in file_seen:
                continue
            file_seen.add(n)
            if n in seen and seen[n].file != f.path:
                dup.append(Evidence(file=f.path, line=lineno, quote=line.strip()[:200]))
                dup.append(seen[n])
            else:
                seen[n] = Evidence(file=f.path, line=lineno, quote=line.strip()[:200])
    if dup:
        return _result(3, weights, "fail", "Same normalised rule appears in 2+ always-loaded files.", dup[:4])
    return _result(3, weights, "pass", "No duplicated normalised rule across always-loaded files.", [])


# --- Rule 4 ---------------------------------------------------------------
def rule4(cmap: ContextMap, weights: dict) -> RuleResult:
    total = cmap.always_tokens()
    ev = []
    if total >= 1500:
        # cite the largest always file(s)
        for f in sorted(cmap.always_files, key=lambda x: -x.tokens)[:2]:
            lines = f.text.splitlines()
            ev.append(Evidence(file=f.path, line=f.line_offset + 1, quote=(lines[0].strip()[:160] if lines else "")))
    if total > 4000:
        return _result(4, weights, "fail", f"Always-loaded tokens = {total} (>4000, fail band).", ev)
    if total >= 1500:
        return _result(4, weights, "warn", f"Always-loaded tokens = {total} (1500-4000, warn band).", ev)
    return _result(4, weights, "pass", f"Always-loaded tokens = {total} (<1500, excellent band).", [])


# --- Rules 5 & 6 ----------------------------------------------------------
def rule5(cmap: ContextMap, weights: dict) -> RuleResult:
    text = "\n".join(f.text for f in cmap.always_files)
    has_verify_word = bool(re.search(r"\b(verif|verification)\w*\b", text, re.I))
    has_check = bool(re.search(r"\b(run|run the|execute).{0,60}\b(tests?|test suite|checks?|typecheck|lint|pytest)\b|\btests?\b|\bchecks?\b", text, re.I))
    if has_verify_word and has_check:
        return _result(5, weights, "pass", "Instruction files mention verification and a concrete check.", [])
    if has_check:
        ev = []
        for f in cmap.always_files:
            for lineno, line in cmap.lines_of(f):
                if re.search(r"\b(test|check)\b", line, re.I):
                    ev.append(Evidence(file=f.path, line=lineno, quote=line.strip()[:200])); break
            if ev: break
        return _result(5, weights, "warn", "Tests/checks mentioned but no explicit verification step.", ev or [_anchor(cmap)])
    return _result(5, weights, "fail", "No instruction file tells the agent how to verify its own work.", [_anchor(cmap)])


def rule6(cmap: ContextMap, weights: dict) -> RuleResult:
    pat = re.compile(r"(stop when|stop after|stop if|max(imum)?\s*\d+\s*(steps|iterations|turns|attempts)|"
                     r"if \w+ pass\w*,? stop|halt when|do not loop|limit.{0,20}(steps|iterations|turns)|"
                     r"\b\d+\s*(steps|iterations) (max|maximum|limit)|give up after)", re.I)
    for f in cmap.always_files:
        for lineno, line in cmap.lines_of(f):
            if pat.search(line):
                return _result(6, weights, "pass", "A stop condition / step bound is present.", [])
    return _result(6, weights, "fail", "No instruction bounds the loop (no max steps / 'stop when').", [_anchor(cmap)])


# --- Rule 7 ---------------------------------------------------------------
def rule7(cmap: ContextMap, weights: dict) -> RuleResult:
    # an instruction to operate on a file/command/tool/output, via a backticked
    # path/command or an explicit object noun; plain prose verbs do not count.
    action = re.compile(r"\b(read|cat|grep|run|execute|call|open|fetch|inspect)\s+(?:the\s+|all\s+|each\s+)?(`[^`]*\.[a-z0-9]+`|`[^`]*`|files?\b|commands?\b|tools?\b|output\b|repo\w*\b|director\w+\b)", re.I)
    limit = re.compile(r"\b(limit|max|maximum|first\s+\d+|head\b|truncate|paginat|per file|bytes|lines?\b.{0,10}\d|at most)\b", re.I)
    hits: list[Evidence] = []
    for f in cmap.always_files:
        for lineno, line in cmap.lines_of(f):
            if action.search(line) and not limit.search(line):
                hits.append(Evidence(file=f.path, line=lineno, quote=line.strip()[:200]))
    if len(hits) >= 4:
        return _result(7, weights, "fail", f"{len(hits)} tool-use instructions carry no size/pagination limit.", hits[:4])
    if hits:
        return _result(7, weights, "warn", f"{len(hits)} tool-use instruction(s) without a size/pagination limit.", hits[:4])
    return _result(7, weights, "pass", "Tool-use instructions carry limits, or none were found.", [])


# --- Rule 8 ---------------------------------------------------------------
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|passwd|token)\s*[:=]\s*['\"]?([^\s'\"]{8,})"),
]
PLACEHOLDER = ("${", "<", "example", "your-", "your_", "xxx", "***", "placeholder", "redacted", "env")


def rule8(cmap: ContextMap, weights: dict) -> RuleResult:
    hits: list[Evidence] = []
    for f in cmap.always_files:
        for lineno, line in cmap.lines_of(f):
            for pat in SECRET_PATTERNS:
                m = pat.search(line)
                if m:
                    value = m.group(m.lastindex or 0) if m.lastindex else m.group(0)
                    if any(p in value.lower() for p in PLACEHOLDER) or any(p in line.lower() for p in ("${", "example")):
                        continue
                    # never echo the value: redact the matched span
                    safe = line.strip()[:200]
                    redacted = safe[:m.start()] + "***REDACTED***" + safe[m.end():]
                    hits.append(Evidence(file=f.path, line=lineno, quote=redacted[:200]))
                    break
    if hits:
        return _result(8, weights, "fail", "Key-shaped / literal-token string in an always-loaded file (value redacted, location only).", hits[:4])
    return _result(8, weights, "pass", "No key-shaped strings or literal tokens in always-loaded files.", [])


# --- Rule 9 ---------------------------------------------------------------
def rule9(cmap: ContextMap, weights: dict) -> RuleResult:
    pat = re.compile(r"(?<![\w-])(?:always(?![\w-])|never fails|100%|guaranteed|never breaks|every time|flawless|perfectly)\b", re.I)
    hits: list[Evidence] = []
    for f in cmap.always_files:
        for lineno, line in cmap.lines_of(f):
            if pat.search(line):
                hits.append(Evidence(file=f.path, line=lineno, quote=line.strip()[:200]))
    if len(hits) >= 4:
        return _result(9, weights, "fail", f"{len(hits)} superlative claim(s) with no measurable check on the line.", hits[:4])
    if hits:
        return _result(9, weights, "warn", f"{len(hits)} superlative claim(s) ('always'/'100%'/...) with no measurable check on the line.", hits[:4])
    return _result(9, weights, "pass", "No unfalsifiable superlatives in always-loaded files.", [])


# --- Rule 10 --------------------------------------------------------------
def _walk_strings(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, f"{path}.{k}")
            if k.lower() in ("description", "desc") and isinstance(v, str):
                yield (f"{path}.{k}", v)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{path}[{i}]")


def _count_tools(obj) -> int:
    n = 0
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in ("servers", "mcpservers", "tools") and isinstance(v, (dict, list)):
                n += len(v) if isinstance(v, list) else len(v)
                if k.lower() == "tools" and isinstance(v, dict):
                    n += 0
            else:
                n += _count_tools(v)
    elif isinstance(obj, list):
        for v in obj:
            n += _count_tools(v)
    return n


def rule10(cmap: ContextMap, weights: dict) -> RuleResult:
    worst_status, detail, hits = "pass", "No MCP/tool config found, or descriptions within limits.", []
    for f in cmap.files:
        if f.kind != "config" or not f.path.endswith(".json"):
            continue
        try:
            data = json.loads(f.text)
        except Exception:
            continue
        n_tools = _count_tools(data)
        long_descs = [s for _, s in _walk_strings(data) if isinstance(s, str) and len(s) > 400]
        lines = f.text.splitlines()
        def ev_for(needle: str | None):
            for i, l in enumerate(lines, 1):
                if needle is None or needle in l:
                    return Evidence(file=f.path, line=f.line_offset + i, quote=l.strip()[:200])
            return Evidence(file=f.path, line=f.line_offset + 1, quote=(lines[0].strip()[:200] if lines else ""))
        if n_tools > 20:
            hits.append(ev_for("mcpServers") if ev_for("mcpServers") else ev_for(None))
            worst_status, detail = "fail", f"{f.path} exposes {n_tools} tools (>20)."
        elif long_descs:
            needle = long_descs[0][:40]
            hits.append(ev_for(needle))
            worst_status, detail = "fail", f"{f.path} has a tool description of {len(long_descs[0])} chars (>400)."
        elif n_tools > 10:
            hits.append(ev_for(None))
            worst_status = "warn" if worst_status == "pass" else worst_status
            detail = f"{f.path} exposes {n_tools} tools (10-20, warn band)."
    return _result(10, weights, worst_status, detail, hits[:4] if worst_status != "pass" else [])


# --- Rule 11 --------------------------------------------------------------
def _ref_exists(repo: Path, ref: str, from_file: str) -> bool:
    ref = ref.split("*")[0].rstrip("/")
    if not ref:
        return True
    cands = [(repo / ref), (repo / Path(from_file).parent / ref)]
    if ref.startswith("/"):
        cands.append(repo / ref.lstrip("/"))
    return any(c.exists() for c in cands)


def rule11(cmap: ContextMap, weights: dict) -> RuleResult:
    repo = Path(cmap.repo_path)
    hits: list[Evidence] = []
    checked = 0
    for f in cmap.files:
        for lineno, line in cmap.lines_of(f):
            for ref in _file_refs_in_line(line):
                checked += 1
                if not _ref_exists(repo, ref, f.path):
                    hits.append(Evidence(file=f.path, line=lineno, quote=line.strip()[:200]))
                    break
    if hits:
        return _result(11, weights, "fail", f"Dead reference(s) among {checked} checked paths/commands.", hits[:4])
    return _result(11, weights, "pass", f"All {checked} referenced paths exist.", [])


def _file_refs_in_line(line: str) -> list[str]:
    from ..discovery import extract_references
    # only slash-bearing paths are repo references; a bare output filename
    # named in prose (`report.json`) is not a promise that the file exists.
    return [ref for ref in extract_references(line) if "/" in ref]


# --- Rule 12 --------------------------------------------------------------
def rule12(cmap: ContextMap, weights: dict) -> RuleResult:
    endpoint_pat = re.compile(r"(api[_-]?base|base[_-]?url|endpoint|litellm|ollama|lm ?studio|OPENAI_BASE_URL|api\.particle)", re.I)
    # a model literal looks like model="gpt-4o" or model: deepseek-v4.1-flash;
    # a variable (model=model, model=f"openai/{cfg['model']}") is not hardcoded.
    hardcoded_pat = re.compile(r"\bmodel\s*[:=]\s*(?:['\"]([A-Za-z0-9][\w.\-/]{2,})['\"]|([A-Za-z0-9][\w.\-]*[\d\-][\w.\-]*))", re.I)
    has_endpoint = hardcoded = None
    for f in cmap.files:
        for lineno, line in cmap.lines_of(f):
            if has_endpoint is None and endpoint_pat.search(line):
                has_endpoint = Evidence(file=f.path, line=lineno, quote=line.strip()[:200])
            if hardcoded is None:
                if f.kind == "config":
                    continue  # a config file's job is to hold the model name
                m = hardcoded_pat.search(line)
                if m and not re.search(r"(env|os\.environ|variable|your|example|\$\{)", line, re.I):
                    hardcoded = Evidence(file=f.path, line=lineno, quote=line.strip()[:200])
    # a documented config file in the repo root also counts as a way to repoint the harness
    root_toml = Path(cmap.repo_path) / "xray.toml"
    if has_endpoint and not hardcoded:
        return _result(12, weights, "pass", "A configurable endpoint/base_url is documented.", [])
    if has_endpoint and hardcoded:
        return _result(12, weights, "warn", "Endpoint documented but a model name is also hardcoded.", [hardcoded])
    if root_toml.is_file():
        txt = root_toml.read_text(encoding="utf-8", errors="ignore")
        for i, l in enumerate(txt.splitlines(), 1):
            if endpoint_pat.search(l):
                return _result(12, weights, "pass", "xray.toml documents base_url/model + api_key_env.", [])
    if hardcoded:
        return _result(12, weights, "warn" if False else "fail", "Model name hardcoded with no documented way to repoint the endpoint.", [hardcoded])
    return _result(12, weights, "fail", "No documented way to point the harness at a different endpoint.", [_anchor(cmap)])


_RULES = [rule1, rule2, rule3, rule4, rule5, rule6, rule7, rule8, rule9, rule10, rule11, rule12]


def run_rules(cmap: ContextMap, weights: dict | None = None) -> list[RuleResult]:
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    return [fn(cmap, weights) for fn in _RULES]
