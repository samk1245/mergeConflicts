"""Date extraction. Never fabricates: returns None when nothing is found, and records the source."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
            ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
            ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
_MON = r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_MDY = re.compile(_MON + r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I)
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MON + r"\.?,?\s+(\d{4})\b", re.I)
_MY = re.compile(r"\b" + _MON + r"\.?,?\s+(\d{4})\b", re.I)


def _valid(y: int, m: int, d: int | None = 1) -> bool:
    if not (1900 <= y <= 2100):
        return False
    try:
        date(y, m, d or 1)
        return True
    except ValueError:
        return False


def find_dates(text: str) -> list[tuple[str, int, int]]:
    """Return (iso, start, end) for every date-like expression, non-overlapping, in text order."""
    found: list[tuple[str, int, int]] = []

    def free(s, e):
        return all(e <= fs or s >= fe for _, fs, fe in found)

    for m in _ISO.finditer(text):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _valid(y, mo, d) and free(m.start(), m.end()):
            found.append((f"{y:04d}-{mo:02d}-{d:02d}", m.start(), m.end()))
    for m in _MDY.finditer(text):
        y, mo, d = int(m.group(3)), _MONTHS[m.group(1).lower().rstrip(".")], int(m.group(2))
        if _valid(y, mo, d) and free(m.start(), m.end()):
            found.append((f"{y:04d}-{mo:02d}-{d:02d}", m.start(), m.end()))
    for m in _DMY.finditer(text):
        y, mo, d = int(m.group(3)), _MONTHS[m.group(2).lower().rstrip(".")], int(m.group(1))
        if _valid(y, mo, d) and free(m.start(), m.end()):
            found.append((f"{y:04d}-{mo:02d}-{d:02d}", m.start(), m.end()))
    for m in _MY.finditer(text):
        y, mo = int(m.group(2)), _MONTHS[m.group(1).lower().rstrip(".")]
        if _valid(y, mo) and free(m.start(), m.end()):
            found.append((f"{y:04d}-{mo:02d}", m.start(), m.end()))
    return sorted(found, key=lambda t: t[1])


def parse_date(value: str | None) -> str | None:
    if not value:
        return None
    hits = find_dates(str(value))
    if not hits:
        return None
    iso = hits[0][0]
    if len(iso) == 10:  # reject dates far in the future (likely scheduled / bogus)
        y, m, d = map(int, iso.split("-"))
        if date(y, m, d) > date.today().replace(year=date.today().year + 1):
            return None
    return iso


def parse_http_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return None


PUBLISHED_KEYS = {
    "article:published_time", "og:article:published_time", "og:published_time", "datepublished", "date",
    "dc.date", "dc.date.issued", "dc.date.created", "pubdate", "publishdate", "publish_date", "sailthru.date",
    "parsely-pub-date", "citation_publication_date", "citation_date", "datecreated", "release_date",
}
MODIFIED_KEYS = {
    "article:modified_time", "og:article:modified_time", "og:updated_time", "datemodified", "last-modified",
    "lastmod", "revised", "dc.date.modified", "dcterms.modified", "modified", "last_modified",
}

_TEXT_MOD = re.compile(r"\b(?:last\s+(?:updated|modified|revised)|updated|modified|revised)(?:\s+on)?\s*[:\-–]?\s*", re.I)
_TEXT_PUB = re.compile(r"\b(?:published|posted|released|first\s+published|date)(?:\s+on)?\s*[:\-–]?\s*", re.I)
_URL_DATE = re.compile(r"/((?:19|20)\d{2})/(0[1-9]|1[0-2])/(0[1-9]|[12]\d|3[01])(?:/|$)")


def _walk_jsonld(obj, out: dict):
    if isinstance(obj, dict):
        for k, v in obj.items():
            lk = k.lower()
            if isinstance(v, str):
                if lk == "datepublished" and "published" not in out:
                    out["published"] = v
                elif lk == "datemodified" and "modified" not in out:
                    out["modified"] = v
                elif lk == "datecreated" and "published" not in out:
                    out["published"] = v
            else:
                _walk_jsonld(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_jsonld(v, out)


def extract_page_dates(soup: BeautifulSoup, headers: dict, url: str, body_text: str = "") -> dict:
    """Return {published, modified, header_last_modified, sources:{field: how-we-know}}."""
    result: dict = {"published": None, "modified": None, "header_last_modified": None, "sources": {}}

    def set_(field: str, value: str | None, source: str):
        iso = parse_date(value)
        if iso and not result[field]:
            result[field] = iso
            result["sources"][field] = source

    for tag in soup.find_all("meta"):
        key = (tag.get("property") or tag.get("name") or tag.get("itemprop") or tag.get("http-equiv") or "").lower()
        content = tag.get("content")
        if not key or not content:
            continue
        if key in PUBLISHED_KEYS:
            set_("published", content, f"meta:{key}")
        elif key in MODIFIED_KEYS:
            set_("modified", content, f"meta:{key}")

    for script in soup.find_all("script", type=re.compile("ld\\+json", re.I)):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (ValueError, TypeError):
            continue
        found: dict = {}
        _walk_jsonld(data, found)
        set_("published", found.get("published"), "json-ld:datePublished")
        set_("modified", found.get("modified"), "json-ld:dateModified")

    for t in soup.find_all("time"):
        dt = t.get("datetime") or t.get_text()
        itemprop = (t.get("itemprop") or "").lower()
        cls = " ".join(t.get("class") or []).lower()
        if itemprop == "datepublished" or "publish" in cls or "posted" in cls:
            set_("published", dt, "time-tag")
        elif itemprop == "datemodified" or "updated" in cls or "modified" in cls:
            set_("modified", dt, "time-tag")

    head, tail = body_text[:3000], body_text[-1500:]
    for chunk in (head, tail):
        for rx, field in ((_TEXT_MOD, "modified"), (_TEXT_PUB, "published")):
            for m in rx.finditer(chunk):
                window = chunk[m.end() : m.end() + 40]
                hits = find_dates(window)
                if hits and hits[0][1] <= 3:
                    set_(field, hits[0][0], "page-text-label")
                    break

    result["header_last_modified"] = parse_http_date(headers.get("last-modified"))
    m = _URL_DATE.search(url)
    if m:
        set_("published", f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "url-path")
    return result


_APPLIES = re.compile(r"\b(?:as\s+of|effective(?:\s+from)?|valid\s+(?:until|through)|starting|since|until|updated\s+for|for\s+fiscal\s+year|fy)\s+", re.I)


def extract_applies_to(text: str) -> list[str]:
    """Dates/years the *facts* apply to (not when the page was written). Best effort, may be empty."""
    out: list[str] = []
    for m in _APPLIES.finditer(text):
        window = text[m.end() : m.end() + 40]
        hits = find_dates(window)
        if hits and hits[0][1] <= 2:
            out.append(hits[0][0])
        else:
            y = re.match(r"(?:FY)?\s?((?:19|20)\d{2})\b", window)
            if y:
                out.append(y.group(1))
    return sorted(set(out))


def today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()
