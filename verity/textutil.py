"""Small text helpers shared across modules (tokenizing, simhash, sentences)."""
from __future__ import annotations

import hashlib
import re

STOPWORDS = frozenset(
    "a an the and or of to in on for with by at from as is are was were be been being it its this that "
    "these those which who whom what when where why how do does did can could should would will may might "
    "must not no nor so than then there their they them he she his her we our you your i me my about into "
    "over under after before between during without within also more most other some such only own same "
    "too very s t just don am have has had having if while up down out off again further once here all any "
    "both each few".split()
)

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“(\[])")
_WS = re.compile(r"[ \t\r\f\v\u00a0]+")


def normalize_ws(text: str) -> str:
    text = _WS.sub(" ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def stem(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def tokenize(text: str, *, drop_stop: bool = True, do_stem: bool = True) -> list[str]:
    out = []
    for t in _TOKEN_RE.findall(text.lower()):
        if drop_stop and (t in STOPWORDS or (len(t) == 1 and not t.isdigit())):
            continue
        out.append(stem(t) if do_stem else t)
    return out


def sentences(text: str) -> list[str]:
    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        out.extend(s.strip() for s in _SENT_SPLIT.split(line) if s.strip())
    return out


def sha1(text: str, n: int = 12) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:n]


def simhash(tokens: list[str], bits: int = 64) -> int:
    tokens = tokens[:3000]
    if not tokens:
        return 0
    shingles = [" ".join(tokens[i : i + 3]) for i in range(max(1, len(tokens) - 2))]
    v = [0] * bits
    for s in shingles:
        h = int.from_bytes(hashlib.md5(s.encode("utf-8", "replace")).digest()[:8], "big")
        for i in range(bits):
            v[i] += 1 if (h >> i) & 1 else -1
    return sum(1 << i for i in range(bits) if v[i] > 0)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def registered_domain(host: str) -> str:
    host = (host or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if len(parts[-1]) == 2 and parts[-2] in {"co", "com", "org", "gov", "ac", "net", "edu"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])
