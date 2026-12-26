from __future__ import annotations

import math

_ENCODING = None
_UNAVAILABLE = False


def _encoding():
    global _ENCODING, _UNAVAILABLE
    if _UNAVAILABLE:
        return None
    if _ENCODING is None:
        try:
            import tiktoken

            _ENCODING = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _UNAVAILABLE = True
            return None
    return _ENCODING


def token_method() -> str:
    enc = _encoding()
    return "tiktoken-cl100k_base" if enc is not None else "estimate-ceil(chars/4)"


def count_tokens(text: str) -> tuple[int, str]:
    """Real tiktoken count when available; otherwise a labelled estimate."""
    enc = _encoding()
    if enc is not None:
        return len(enc.encode(text)), "tiktoken-cl100k_base"
    return math.ceil(len(text) / 4) if text else 0, "estimate-ceil(chars/4)"
