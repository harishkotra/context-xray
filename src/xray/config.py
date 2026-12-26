from __future__ import annotations

import os
import tomllib
from pathlib import Path

from .rules.engine import DEFAULT_WEIGHTS

PRESETS = {
    "particle": {"base_url": "https://api.particle.ai/v1", "model": "deepseek-v4.1-flash", "api_key_env": "PARTICLE_API_KEY"},
    "lmstudio": {"base_url": "http://localhost:1234/v1", "model": "local-model", "api_key_env": "LMSTUDIO_API_KEY"},
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "llama3.1", "api_key_env": "OLLAMA_API_KEY"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "model": "gemini-2.5-flash", "api_key_env": "GEMINI_API_KEY"},
}
DEFAULTS = {**PRESETS["particle"], "weights": dict(DEFAULT_WEIGHTS)}


def load_dotenv(start: Path) -> None:
    for cand in [start / ".env", Path.cwd() / ".env"]:
        if cand.is_file():
            for line in cand.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip("\"'"))
            return


def load_config(explicit: Path | None = None, cwd: Path | None = None) -> dict:
    cwd = cwd or Path.cwd()
    load_dotenv(cwd)
    cfg = {"base_url": DEFAULTS["base_url"], "model": DEFAULTS["model"],
           "api_key_env": DEFAULTS["api_key_env"], "weights": dict(DEFAULT_WEIGHTS), "_source": "defaults"}
    path = explicit or (cwd / "xray.toml")
    if path and Path(path).is_file():
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        for k in ("base_url", "model", "api_key_env"):
            if k in data:
                cfg[k] = data[k]
        if isinstance(data.get("weights"), dict):
            cfg["weights"].update({int(k): int(v) for k, v in data["weights"].items()})
        cfg["_source"] = str(path)
    # env overrides (names only in config; values never printed)
    if os.environ.get("XRAY_BASE_URL"):
        cfg["base_url"] = os.environ["XRAY_BASE_URL"]
    if os.environ.get("XRAY_MODEL"):
        cfg["model"] = os.environ["XRAY_MODEL"]
    total = sum(cfg["weights"].values())
    if total != 100:
        # renormalise proportionally so the score stays out of 100; note it in config output
        cfg["weights"] = {k: round(v * 100 / total) for k, v in cfg["weights"].items()}
        drift = 100 - sum(cfg["weights"].values())
        cfg["weights"][max(cfg["weights"], key=lambda k: cfg["weights"][k])] += drift
        cfg["_weights_normalised_from"] = total
    return cfg


def api_key(cfg: dict) -> str | None:
    name = cfg.get("api_key_env") or ""
    return os.environ.get(name) or os.environ.get("PARTICLE_API_KEY") or os.environ.get("OPENAI_API_KEY")


def masked_config(cfg: dict) -> dict:
    key = api_key(cfg)
    return {
        "base_url": cfg["base_url"],
        "model": cfg["model"],
        "api_key_env": cfg["api_key_env"],
        "api_key": ("***" + key[-4:]) if key else "(not set)",
        "weights": cfg["weights"],
        "weights_sum": sum(cfg["weights"].values()),
        "source": cfg.get("_source", "defaults"),
        **({"weights_normalised_from": cfg["_weights_normalised_from"]} if "_weights_normalised_from" in cfg else {}),
    }


def write_default_config(path: Path) -> Path:
    weights = "\n".join(f"{k} = {v}" for k, v in DEFAULT_WEIGHTS.items())
    path.write_text(
        f'base_url = "{DEFAULTS["base_url"]}"\nmodel = "{DEFAULTS["model"]}"\n'
        f'api_key_env = "{DEFAULTS["api_key_env"]}"\n\n[weights]\n{weights}\n', encoding="utf-8")
    return path
