"""Temporal intelligence: staleness, effective dates, newer-version detection."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from urllib.parse import urlsplit

from .textutil import jaccard, registered_domain, tokenize

OUTDATED_RE = re.compile(
    r"\b(?:this\s+(?:page|article|post|document|version|guide)\s+(?:is|has been|was)\s+(?:now\s+)?(?:outdated|obsolete|deprecated|archived|superseded|replaced)"
    r"|no longer\s+(?:maintained|supported|updated|available)|superseded by|has been (?:archived|deprecated|replaced)"
    r"|(?:a\s+)?(?:newer|more recent|latest)\s+version\s+(?:of this \w+\s+)?(?:is|are)\s+available|out[- ]of[- ]date|for archival purposes)\b",
    re.I,
)
_VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+){0,3})(?![\w])")


def effective_date(dates: dict) -> tuple[str | None, str | None]:
    """The best 'as written/updated' date and which field it came from."""
    for f in ("modified", "published", "header_last_modified"):
        if dates.get(f):
            return dates[f], f
    return None, None


def _to_date(iso: str | None) -> date | None:
    if not iso:
        return None
    try:
        parts = [int(p) for p in iso.split("-")]
        return date(parts[0], parts[1] if len(parts) > 1 else 1, parts[2] if len(parts) > 2 else 1)
    except (ValueError, IndexError):
        return None


def age_days(iso: str | None, now: datetime | None = None) -> int | None:
    d = _to_date(iso)
    if not d:
        return None
    return ((now or datetime.now(timezone.utc)).date() - d).days


def version_key(text: str) -> tuple | None:
    m = [x for x in _VERSION.findall(text) if "." in x or len(x) <= 3]
    if not m:
        return None
    best = max(m, key=lambda x: (x.count("."), len(x)))
    return tuple(int(p) for p in best.split("."))


def assess_staleness(record: dict, stale_after_days: int, now: datetime | None = None) -> dict:
    eff, field = effective_date(record["dates"])
    reasons: list[str] = []
    age = age_days(eff, now)
    text = " ".join(s["content"] for s in record["slices"][:20])[:20000]
    marker = OUTDATED_RE.search(text) or OUTDATED_RE.search(record.get("title", ""))
    if marker:
        reasons.append(f"page says: \"{marker.group(0)[:80]}\"")
    if age is not None and age > stale_after_days:
        reasons.append(f"last {field} date is {age} days old (> {stale_after_days})")
    if record.get("latest_version_url") and record["latest_version_url"].split("#")[0] != record["final_url"]:
        reasons.append("page links to a newer/latest version")
    return {
        "is_stale": bool(reasons),
        "reasons": reasons,
        "effective_date": eff,
        "effective_date_field": field,
        "age_days": age,
        "date_unknown": eff is None,
        "latest_version_url": record.get("latest_version_url") or None,
    }


def _skeleton(path: str) -> str:
    p = re.sub(r"v?\d+(?:\.\d+)*", "#", path.lower())
    return re.sub(r"/+", "/", p).rstrip("/")


def detect_supersession(records: list[dict]) -> dict:
    """Map url -> {superseded_by, basis} for pages that have a demonstrably newer sibling in this set.

    Newer is *evidence-based*: higher version number in URL/title, explicit pointer, or later date for a
    near-identical page. A later date alone never makes a page more authoritative, only 'newer'.
    """
    out: dict = {}
    for r in records:
        lv = r.get("latest_version_url")
        if lv and lv.split("#")[0] != r["final_url"]:
            out[r["final_url"]] = {"superseded_by": lv, "basis": "page declares a latest version"}
    for i, a in enumerate(records):
        for b in records[i + 1 :]:
            if a["final_url"] in out and b["final_url"] in out:
                continue
            pa, pb = urlsplit(a["final_url"]), urlsplit(b["final_url"])
            same_family = (
                registered_domain(pa.hostname or "") == registered_domain(pb.hostname or "")
                and (
                    (pa.hostname == pb.hostname and _skeleton(pa.path) == _skeleton(pb.path))
                    or jaccard(set(tokenize(a.get("title", ""))), set(tokenize(b.get("title", "")))) >= 0.7
                )
            )
            if not same_family:
                continue
            va = version_key(pa.path + " " + a.get("title", ""))
            vb = version_key(pb.path + " " + b.get("title", ""))
            newer = older = basis = None
            if va and vb and va != vb:
                newer, older, basis = (a, b, f"higher version {va} > {vb}") if va > vb else (b, a, f"higher version {vb} > {va}")
            else:
                ea, eb = effective_date(a["dates"])[0], effective_date(b["dates"])[0]
                da, db = _to_date(ea), _to_date(eb)
                if da and db and abs((da - db).days) >= 30:
                    newer, older = (a, b) if da > db else (b, a)
                    basis = f"newer date {max(ea, eb)} vs {min(ea, eb)} for a near-identical page"
            if newer and older["final_url"] not in out:
                out[older["final_url"]] = {"superseded_by": newer["final_url"], "basis": basis}
    return out
