"""Explainable ranking signals: authority, quality, spam, freshness, query intent."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .temporal import age_days, effective_date
from .textutil import clip, tokenize

_TEMPORAL_INTENT = re.compile(
    r"\b(latest|current|currently|newest|recent|recently|today|now|this (?:year|month|week)|up[- ]to[- ]date|as of|new release|nowadays|right now)\b", re.I)
_YEAR = re.compile(r"\b(19|20)\d{2}\b")


@dataclass
class QueryInfo:
    raw: str
    tokens: list = field(default_factory=list)
    years: list = field(default_factory=list)
    phrases: list = field(default_factory=list)
    temporal_intent: bool = False


def analyze_query(q: str) -> QueryInfo:
    q = q.strip()
    years = [m.group(0) for m in _YEAR.finditer(q)]
    now_year = __import__("datetime").date.today().year
    intent = bool(_TEMPORAL_INTENT.search(q)) or any(int(y) >= now_year - 1 for y in years)
    return QueryInfo(raw=q, tokens=tokenize(q), years=years, phrases=re.findall(r'"([^"]+)"', q), temporal_intent=intent)


def authority_signal(url: str, source_type: str, q: QueryInfo) -> tuple[float, bool, list]:
    """Returns (authority 0..1, is_primary_hint, reasons). Intentionally not a domain allow-list."""
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    base = {"government": 0.85, "academic": 0.8, "official_docs": 0.7, "news": 0.5, "blog": 0.4, "community": 0.35, "web": 0.4}[source_type]
    reasons = [f"source type '{source_type}' base {base}"]
    labels = [l for l in re.split(r"[.\-]", host) if len(l) > 2 and l not in ("www", "com", "org", "net", "edu", "gov", "docs", "support", "help")]
    qset = set(q.tokens)
    entity_match = any(tokenize(l, do_stem=True) and tokenize(l)[0] in qset for l in labels)
    primary = False
    if entity_match:
        base += 0.2
        primary = True
        reasons.append("query entity appears in the site's own domain (likely primary source)")
    if p.scheme == "https":
        base += 0.05
    else:
        base -= 0.05
        reasons.append("not served over https")
    return clip(base), primary, reasons


_SPAM_PHRASES = re.compile(
    r"\b(buy now|click here|best price|limited time|free shipping|discount|coupon|promo code|act now|order now|100% free|"
    r"make money|casino|cheap|top \d+ best|you won'?t believe|sign up now|affiliate|lowest price|hot deals?|special offer|shop now)\b", re.I)


def spam_signal(record: dict) -> tuple[float, list]:
    text = record.get("text", "")
    tokens = tokenize(text, do_stem=False)
    words = len(tokens)
    reasons, score = [], 0.0
    if words >= 80:
        top, cnt = Counter(tokens).most_common(1)[0]
        ratio = cnt / words
        if ratio > 0.05:
            s = clip((ratio - 0.05) / 0.10) * 0.45
            score += s
            reasons.append(f"keyword stuffing: '{top}' is {ratio:.0%} of words")
        diversity = len(set(tokens)) / words
        if words >= 200 and diversity < 0.22:
            score += 0.2
            reasons.append(f"very low lexical diversity ({diversity:.2f})")
    phrases = len(_SPAM_PHRASES.findall(text + " " + record.get("title", "")))
    if phrases:
        per_k = phrases / max(1, words) * 1000
        s = clip(phrases / 4.0 + per_k / 40.0) * 0.5
        score += s
        reasons.append(f"{phrases} promotional/spam phrases")
    ld = record["stats"].get("link_density", 0)
    if ld > 0.4:
        score += clip((ld - 0.4) / 0.4) * 0.3
        reasons.append(f"high link density ({ld:.0%})")
    title = record.get("title", "")
    if len(re.findall(r"[|\u2013\u2014»]|\s-\s", title)) >= 3 or (title.isupper() and len(title) > 15):
        score += 0.15
        reasons.append("title stuffing/format")
    hidden = record["stats"].get("hidden_chars_removed", 0)
    if hidden > 200:
        score += 0.2
        reasons.append(f"{hidden} chars of hidden text")
    sents = [s.strip().lower() for s in re.split(r"[.!?\n]", text) if len(s.strip()) > 25]
    if len(sents) >= 8:
        rep = 1 - len(set(sents)) / len(sents)
        if rep > 0.25:
            score += clip(rep) * 0.3
            reasons.append(f"{rep:.0%} repeated sentences")
    return clip(score), reasons


def quality_signal(record: dict) -> tuple[float, list]:
    st = record["stats"]
    words = len(tokenize(record.get("text", ""), do_stem=False))
    reasons = []
    length = clip(words / 500)
    structure = clip((min(st["headings"], 4) / 4) * 0.5 + (0.25 if st["tables"] or st["lists"] else 0) + (0.25 if st["paragraphs"] >= 3 else 0))
    density = 1 - clip(st["link_density"] / 0.6)
    dated = 1.0 if effective_date(record["dates"])[0] else 0.0
    q = 0.4 * length + 0.25 * structure + 0.25 * density + 0.1 * dated
    reasons.append(f"{words} words, {st['headings']} headings, link density {st['link_density']:.0%}")
    if record.get("noindex"):
        q *= 0.8
        reasons.append("page is marked noindex")
    return clip(q), reasons


def freshness_signal(record: dict, q: QueryInfo) -> tuple[float, str]:
    eff, field_ = effective_date(record["dates"])
    age = age_days(eff)
    if age is None:
        return 0.4, "no reliable date found (neutral)"
    half = 120.0 if q.temporal_intent else 365.0
    score = 0.5 ** (max(age, 0) / half)
    return clip(score), f"{field_} {eff} ({age} days old, half-life {int(half)}d)"


WEIGHTS = {False: (0.55, 0.15, 0.15, 0.15), True: (0.45, 0.12, 0.13, 0.30)}


def combine(bm25_norm: float, coverage: float, authority: float, quality: float, fresh: float,
            spam: float, injection_risk: float, superseded: bool, q: QueryInfo) -> tuple[float, dict]:
    w_rel, w_auth, w_q, w_f = WEIGHTS[q.temporal_intent]
    relevance = bm25_norm * (0.4 + 0.6 * coverage)
    base = w_rel * relevance + w_auth * authority + w_q * quality + w_f * fresh
    mult = (1 - 0.8 * spam) * (1 - 0.5 * injection_risk) * (0.6 if superseded else 1.0)
    return round(base * mult, 4), {
        "weights": {"relevance": w_rel, "authority": w_auth, "quality": w_q, "freshness": w_f},
        "relevance": round(relevance, 4),
        "base": round(base, 4),
        "multiplier": round(mult, 4),
    }
