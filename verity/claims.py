"""Claim-level evidence: extraction, verification status, cross-source contradiction detection."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .dates import extract_applies_to, find_dates
from .injection import scan_text
from .temporal import age_days, effective_date
from .textutil import jaccard, registered_domain, sentences, tokenize

SCALES = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "mn": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9}
UNITS = {"%", "percent", "gb", "mb", "tb", "kb", "ghz", "mhz", "hz", "kg", "lb", "lbs", "km", "mi", "miles", "mph", "kph",
         "ms", "seconds", "sec", "minutes", "min", "hours", "hrs", "days", "weeks", "months", "years", "usd", "eur", "gbp",
         "inr", "dollars", "euros", "users", "people", "employees", "countries", "cores", "fps", "w", "kw", "mw", "v", "mah",
         "gbps", "mbps", "ports", "slots", "units"}
CURRENCY = {"$": "usd", "€": "eur", "£": "gbp", "¥": "jpy", "₹": "inr"}
_NUM = re.compile(r"(?<![\w.,])(?P<cur>[$€£¥₹])?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s?(?P<unit>%|[A-Za-z]+))?")
_VERSION = re.compile(r"\bv?\d+(?:\.\d+){2,}\b")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_FACT_VERB = re.compile(r"\b(is|are|was|were|has|have|supports?|costs?|requires?|includes?|allows?|limits?|offers?|provides?|means|refers to|defined as|equals?|contains?|takes?|lasts?|expires?)\b", re.I)
_DEFINITION = re.compile(r"^(?P<subj>[^,;:]{2,60}?)\s+(?:is|are|means|refers to|is defined as)\s+(?P<rest>.+)$", re.I)
_QUALIFIER = re.compile(r"\b(?:in|for|on|under|with)\s+(?:the\s+)?([A-Z][\w-]+(?:\s[A-Z][\w-]+)?)")


def extract_values(text: str) -> dict:
    dates = find_dates(text)
    masked = text
    for _, s, e in reversed(dates):
        masked = masked[:s] + " " * (e - s) + masked[e:]
    versions = sorted(set(_VERSION.findall(masked)))
    masked = _VERSION.sub(lambda m: " " * len(m.group(0)), masked)
    years = sorted({m.group(0) for m in _YEAR.finditer(masked)})
    nums = []
    for m in _NUM.finditer(masked):
        raw_num, unit = m.group("num"), (m.group("unit") or "").lower()
        glued = m.end("num") == m.start("unit") if m.group("unit") else False
        val = float(raw_num.replace(",", ""))
        if unit in SCALES:
            val *= SCALES[unit]
            unit = ""
        elif unit and unit not in UNITS:
            if glued:
                continue  # ordinals / 3D / 5G etc.
            unit = ""
        if m.group("cur"):
            unit = CURRENCY[m.group("cur")]
        if not unit and re.fullmatch(r"(19|20)\d{2}", raw_num):
            continue  # a bare year, handled above
        nums.append({"value": val, "unit": unit or None, "raw": m.group(0).strip()})
    return {"numbers": nums, "dates": sorted({d for d, _, _ in dates}), "years": years, "versions": versions}


def _num_key(n: dict) -> tuple:
    return (n["unit"], round(n["value"], 6))


def _close(a: dict, b: dict) -> bool:
    if a["unit"] != b["unit"]:
        return False
    return abs(a["value"] - b["value"]) <= 0.005 * max(abs(a["value"]), abs(b["value"]), 1e-9)


def _numbers_overlap(xs: list, ys: list) -> bool:
    return any(_close(x, y) for x in xs for y in ys)


def _split_candidates(slice_: dict) -> list[str]:
    ctype = slice_["content_type"]
    if ctype == "table" and slice_.get("data"):
        d = slice_["data"]
        hdr = d["headers"]
        out = []
        for row in d["rows"]:
            if hdr:
                subj = row[0] if row else ""
                pairs = "; ".join(f"{h}: {v}" for h, v in zip(hdr[1:], row[1:]) if v)
                out.append(f"{subj} — {pairs}" if pairs else subj)
            else:
                out.append("; ".join(row))
        return out
    return sentences(slice_["content"])


def extract_claims(records: list[dict], query: str, per_page: int = 6, provenance: dict | None = None) -> list[dict]:
    qtok = set(tokenize(query))
    claims = []
    for r in records:
        cands = []
        for s in r["slices"]:
            if s["content_type"] == "code":
                continue
            for sent in _split_candidates(s):
                if not (20 <= len(sent) <= 450) or "VERITY removed" in sent or scan_text(sent):
                    continue
                toks = set(tokenize(sent))
                if not qtok:
                    continue
                cov = len(toks & qtok) / len(qtok)
                vals = extract_values(sent)
                factual = bool(vals["numbers"] or vals["dates"] or vals["versions"]) or bool(_FACT_VERB.search(sent))
                if cov < 0.34 or not factual:
                    continue
                bonus = 0.1 if (vals["numbers"] or vals["dates"]) else 0
                cands.append((cov + bonus, sent, s, vals, cov))
        cands.sort(key=lambda t: -t[0])
        seen = set()
        for _, sent, s, vals, cov in cands:
            if sent in seen:
                continue
            seen.add(sent)
            if len([c for c in claims if c["source_url"] == r["final_url"]]) >= per_page:
                break
            ctx = s["content"]
            i = ctx.find(sent.split(" — ")[0][:40])
            passage = ctx if len(ctx) <= 500 or i < 0 else ctx[max(0, i - 150) : i + len(sent) + 150]
            hs = passage.find(sent[:60]) if sent[:60] in passage else -1
            claims.append({
                "claim_id": f"c{len(claims) + 1}",
                "text": sent,
                "source_url": r["final_url"],
                "page_title": r["title"],
                "passage": passage,
                "highlight": [hs, hs + min(len(sent), len(passage) - hs)] if hs >= 0 else None,
                "heading": s["heading"],
                "slice_id": s["slice_id"],
                "retrieved_at": r["fetched_at"],
                "published": r["dates"].get("published"),
                "modified": r["dates"].get("modified"),
                "applies_to": sorted(set(extract_applies_to(sent)) | set(vals["years"])),
                "values": vals,
                "query_coverage": round(cov, 3),
                "source_type": r["source_type"],
                "provenance_path": (provenance or {}).get(r["final_url"], [r["final_url"]]),
            })
    return claims


def _topic_tokens(c: dict) -> set:
    toks = set(tokenize(c["text"]))
    return {t for t in toks if not t.isdigit()}


def _similar(a: dict, b: dict) -> float:
    return jaccard(_topic_tokens(a), _topic_tokens(b))


def _domain(c: dict) -> str:
    return registered_domain(urlsplit(c["source_url"]).hostname or "")


def _values_conflict(a: dict, b: dict) -> str | None:
    va, vb = a["values"], b["values"]
    if va["numbers"] and vb["numbers"] and not _numbers_overlap(va["numbers"], vb["numbers"]):
        # Same unit family only: compare like with like (e.g. 128 GB vs 64 GB)
        if any(x["unit"] == y["unit"] for x in va["numbers"] for y in vb["numbers"]):
            return "conflicting_values"
    if va["dates"] and vb["dates"] and not set(va["dates"]) & set(vb["dates"]):
        return "different_dates"
    return None


def verify_and_find_contradictions(claims: list[dict]) -> list[dict]:
    """Annotate claims with status + evidence, return contradiction records. Never silently resolves."""
    contradictions: list[dict] = []
    pair_seen: set = set()
    for i, a in enumerate(claims):
        a["verification"] = {"corroborated_by": [], "conflicts_with": []}
    for i, a in enumerate(claims):
        for b in claims[i + 1 :]:
            if a["source_url"] == b["source_url"]:
                continue
            sim = _similar(a, b)
            if sim < 0.3:
                continue
            ctype = _values_conflict(a, b)
            definition = None
            if not ctype:
                ma, mb = _DEFINITION.match(a["text"]), _DEFINITION.match(b["text"])
                if ma and mb and jaccard(set(tokenize(ma["subj"])), set(tokenize(mb["subj"]))) >= 0.6 \
                        and jaccard(set(tokenize(ma["rest"])), set(tokenize(mb["rest"]))) < 0.3 and not (a["values"]["numbers"] or b["values"]["numbers"]):
                    definition = "different_definitions"
            if not ctype and not definition:
                if _domain(a) != _domain(b) and (not (a["values"]["numbers"] and b["values"]["numbers"]) or _numbers_overlap(a["values"]["numbers"], b["values"]["numbers"])) and sim >= 0.45:
                    a["verification"]["corroborated_by"].append(b["claim_id"])
                    b["verification"]["corroborated_by"].append(a["claim_id"])
                continue
            kind = ctype or definition
            ya, yb = set(a["applies_to"]), set(b["applies_to"])
            qa, qb = set(_QUALIFIER.findall(a["text"])), set(_QUALIFIER.findall(b["text"]))
            context_note = None
            if ya and yb and not ya & yb:
                context_note = f"claims apply to different periods ({sorted(ya)} vs {sorted(yb)})"
            elif a["values"]["versions"] and b["values"]["versions"] and set(a["values"]["versions"]) != set(b["values"]["versions"]):
                context_note = f"claims refer to different versions ({a['values']['versions']} vs {b['values']['versions']})"
            elif qa and qb and not qa & qb:
                context_note = f"claims may refer to different contexts ({sorted(qa)} vs {sorted(qb)})"
            pk = tuple(sorted((a["claim_id"], b["claim_id"])))
            if pk in pair_seen:
                continue
            pair_seen.add(pk)
            for x, y in ((a, b), (b, a)):
                x["verification"]["conflicts_with"].append(y["claim_id"])
            ea, eb = effective_date({"published": a["published"], "modified": a["modified"]})[0], effective_date({"published": b["published"], "modified": b["modified"]})[0]
            hints = {}
            if ea and eb and ea != eb:
                hints["newer_source"] = a["source_url"] if ea > eb else b["source_url"]
            prim = [c["source_url"] for c in (a, b) if c["source_type"] in ("government", "academic", "official_docs")]
            if len(prim) == 1:
                hints["primary_source"] = prim[0]
            contradictions.append({
                "contradiction_id": f"x{len(contradictions) + 1}",
                "type": "contextual_difference" if context_note else kind,
                "underlying_difference": kind,
                "topic_similarity": round(sim, 3),
                "explanation": context_note or {
                    "conflicting_values": f"sources give different values: {[n['raw'] for n in a['values']['numbers']]} vs {[n['raw'] for n in b['values']['numbers']]}",
                    "different_dates": f"sources give different dates: {a['values']['dates']} vs {b['values']['dates']}",
                    "different_definitions": "sources define the same term differently",
                }[kind],
                "claim_a": {k: a[k] for k in ("claim_id", "text", "source_url", "page_title", "passage", "heading", "slice_id", "retrieved_at", "published", "modified")},
                "claim_b": {k: b[k] for k in ("claim_id", "text", "source_url", "page_title", "passage", "heading", "slice_id", "retrieved_at", "published", "modified")},
                "resolution": "unresolved",
                "hints": hints,
            })
    for c in claims:
        v = c["verification"]
        qc = c["query_coverage"]
        indep = {_domain(x) for x in claims if x["claim_id"] in v["corroborated_by"]} - {_domain(c)}
        if v["conflicts_with"]:
            status, basis = "partially_supported", "conflicting claim found in another source; not resolved"
        elif indep and qc >= 0.6:
            status, basis = "verified", f"corroborated by {len(indep)} independent source(s)"
        elif c["source_type"] in ("government", "academic", "official_docs") and qc >= 0.7:
            status, basis = "verified", "stated by a primary/official source covering the query; no conflicting claim found"
        elif qc >= 0.4:
            status, basis = "partially_supported", "single source, uncorroborated"
        else:
            status, basis = "unverified", "weak match to the query and no corroboration"
        c["status"] = status
        v["basis"] = basis
        v["corroborated_by"] = sorted(set(v["corroborated_by"]))
    return contradictions


def build_timeline(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        eff, field = effective_date(r["dates"])
        st = r["staleness"]
        out.append({
            "url": r["final_url"], "title": r["title"], "published": r["dates"].get("published"),
            "modified": r["dates"].get("modified"), "header_last_modified": r["dates"].get("header_last_modified"),
            "retrieved": r["fetched_at"], "effective_date": eff, "effective_date_field": field,
            "age_days": age_days(eff), "is_stale": st["is_stale"], "stale_reasons": st["reasons"],
            "date_sources": r["dates"].get("sources", {}),
        })
    return sorted(out, key=lambda t: (t["effective_date"] is None, t["effective_date"] or ""))


def build_evidence(records: list[dict], query: str, provenance: dict | None = None) -> dict:
    from .temporal import detect_supersession

    claims = extract_claims(records, query, provenance=provenance)
    contradictions = verify_and_find_contradictions(claims)
    return {
        "claims": claims,
        "contradictions": contradictions,
        "timeline": build_timeline(records),
        "supersession": detect_supersession(records),
        "summary": {
            "claims": len(claims),
            "verified": sum(c["status"] == "verified" for c in claims),
            "partially_supported": sum(c["status"] == "partially_supported" for c in claims),
            "unverified": sum(c["status"] == "unverified" for c in claims),
            "contradictions": len(contradictions),
        },
    }
