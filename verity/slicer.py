"""HTML -> semantic slices.

Design:
  * Parse with BeautifulSoup (html.parser). Hidden elements/comments are removed from content and scanned
    for prompt injection. Boilerplate (nav/footer/aside/cookie/ad containers) is skipped.
  * A document-order walker emits typed blocks (para, list, table, code, deflist) tagged with the current
    heading path, so nested headings are preserved.
  * Blocks become slices: adjacent paragraphs merge up to max_slice_chars; lists and tables are standalone;
    large tables are chunked with the header row repeated in every chunk.
  * Slice ids are deterministic: <page-hash>-<ordinal>-<content-hash>.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .config import Settings
from .dates import extract_applies_to, extract_page_dates
from .injection import clean_invisible, risk_from, sanitize_text, scan_text
from .textutil import normalize_ws, sentences, sha1

HEADINGS = {f"h{i}" for i in range(1, 7)}
DROP_TAGS = ["script", "style", "noscript", "template", "svg", "canvas", "iframe", "object", "embed",
             "link", "meta", "button", "select", "input", "textarea", "option", "dialog", "head"]
BOILER_TAGS = ["nav", "footer", "aside"]
BLOCKISH = {"p", "div", "section", "article", "main", "ul", "ol", "li", "table", "blockquote", "pre", "dl",
            "dt", "dd", "figure", "figcaption", "header", "footer", "aside", "nav", "details", "summary",
            "address", "fieldset", "form", "hr", "tr", "td", "th", "tbody", "thead", "caption", *HEADINGS}
LEAF_PARA = {"p", "blockquote", "figcaption", "summary", "address", "caption"}
HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|$)"
    r"|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)|(?:left|top|text-indent)\s*:\s*-\d{3,}", re.I)
BOILER_TOKEN = re.compile(
    r"^(cookie|cookies|consent|gdpr|ads?|advert\w*|adsbygoogle|sponsor\w*|sidebar|breadcrumbs?|newsletter|popup|"
    r"modal|social|related[-_]?posts?|comments?|skip[-_]link|toc)(?:[-_].*)?$", re.I)
ROOT_IDS = ("root", "app", "__next", "__nuxt")


@dataclass
class Block:
    kind: str
    text: str
    path: tuple
    data: dict | None = None


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden") or (tag.get("aria-hidden") or "").lower() == "true":
        return True
    if (tag.get("type") or "").lower() == "hidden":
        return True
    return bool(HIDDEN_STYLE.search(tag.get("style") or ""))


def _is_boiler(tag: Tag) -> bool:
    if tag.name in ("html", "body", "main", "article"):
        return False
    toks = (tag.get("class") or []) + [tag.get("id") or ""]
    return any(BOILER_TOKEN.match(t) for t in toks if t)


def _has_block(tag: Tag) -> bool:
    return tag.find(BLOCKISH) is not None


def _inline_text(el) -> str:
    parts = []
    for d in el.descendants:
        if isinstance(d, Comment):
            continue
        if isinstance(d, NavigableString):
            parts.append(str(d))
        elif getattr(d, "name", None) == "br":
            parts.append("\n")
    return "".join(parts)


def _clean_inline(text: str) -> str:
    text, _ = clean_invisible(text)
    return normalize_ws(re.sub(r"\s*\n\s*", " ", text))


class _Walker:
    def __init__(self):
        self.blocks: list[Block] = []
        self.stack: list[tuple[int, str]] = []

    @property
    def path(self) -> tuple:
        return tuple(t for _, t in self.stack)

    def emit(self, kind: str, text: str, data: dict | None = None):
        if (text and text.strip()) or data:
            self.blocks.append(Block(kind, text, self.path, data))

    def heading(self, tag: Tag):
        text = _clean_inline(_inline_text(tag))
        if not text:
            return
        level = int(tag.name[1])
        while self.stack and self.stack[-1][0] >= level:
            self.stack.pop()
        self.stack.append((level, text[:200]))

    def flush(self, buf: list[str]):
        text = _clean_inline("".join(buf))
        buf.clear()
        if text:
            self.emit("para", text)

    def walk(self, node: Tag):
        buf: list[str] = []
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                buf.append(str(child))
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name in HEADINGS:
                self.flush(buf)
                self.heading(child)
            elif name == "br":
                buf.append("\n")
            elif name in ("ul", "ol"):
                self.flush(buf)
                self.list_block(child)
            elif name == "dl":
                self.flush(buf)
                self.deflist(child)
            elif name == "table":
                self.flush(buf)
                self.table_block(child)
            elif name == "pre":
                self.flush(buf)
                code = clean_invisible(child.get_text())[0].strip("\n")
                self.emit("code", code[:6000])
            elif name in LEAF_PARA:
                self.flush(buf)
                if _has_block(child):
                    self.walk(child)
                else:
                    t = _clean_inline(_inline_text(child))
                    self.emit("para", t)
            elif name in BLOCKISH or name in ("figure", "details"):
                self.flush(buf)
                if _has_block(child):
                    self.walk(child)
                else:
                    self.emit("para", _clean_inline(_inline_text(child)))
            else:  # inline-ish (a, span, b, ...) unless it wraps blocks
                if _has_block(child):
                    self.flush(buf)
                    self.walk(child)
                else:
                    buf.append(_inline_text(child))
        self.flush(buf)

    # ---- lists
    def list_block(self, el: Tag):
        items: list[str] = []

        def rec(lst: Tag, depth: int):
            ordered = lst.name == "ol"
            n = 0
            for child in lst.children:
                if not isinstance(child, Tag):
                    continue
                if child.name in ("ul", "ol"):  # malformed HTML: list placed directly inside a list
                    rec(child, depth + 1)
                    continue
                if child.name != "li":
                    continue
                li = child
                n += 1
                bits = []
                for c in li.children:
                    if isinstance(c, Tag) and c.name in ("ul", "ol"):
                        continue
                    bits.append(_inline_text(c) if isinstance(c, Tag) else str(c) if not isinstance(c, Comment) else "")
                text = _clean_inline("".join(bits))
                if text:
                    items.append(f"{'  ' * depth}{n}. {text}" if ordered else f"{'  ' * depth}- {text}")
                for sub in li.find_all(["ul", "ol"], recursive=False):
                    rec(sub, depth + 1)

        rec(el, 0)
        if items:
            self.emit("list", "\n".join(items), {"items": [i.strip() for i in items]})

    def deflist(self, el: Tag):
        lines, term = [], ""
        for c in el.find_all(["dt", "dd"], recursive=False):
            t = _clean_inline(_inline_text(c))
            if c.name == "dt":
                term = t
            elif t:
                lines.append(f"{term}: {t}" if term else t)
        if lines:
            self.emit("deflist", "\n".join(lines), {"items": lines})

    # ---- tables
    def table_block(self, table: Tag):
        if table.find("table") is not None:  # layout table: treat cells as containers
            for cell in table.find_all(["td", "th"]):
                if cell.find_parent("table") is table:
                    self.walk(cell)
            return
        parsed = parse_table(table)
        if parsed is None:
            for cell in table.find_all(["td", "th"]):
                self.walk(cell)
            return
        self.emit("table", "", parsed)


def parse_table(table: Tag) -> dict | None:
    caption_tag = table.find("caption")
    caption = _clean_inline(_inline_text(caption_tag)) if caption_tag else ""
    grid: list[list[str]] = []
    header_rows = 0
    pending: dict[int, tuple[str, int]] = {}
    seen_body = False
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        row: list[str] = []
        col = 0
        all_th = all(c.name == "th" for c in cells)
        in_thead = tr.find_parent("thead") is not None
        for c in cells:
            while col in pending:
                txt, left = pending[col]
                row.append(txt)
                if left > 1:
                    pending[col] = (txt, left - 1)
                else:
                    del pending[col]
                col += 1
            txt = _clean_inline(_inline_text(c)).replace("|", "/")
            span = max(1, min(int(c.get("colspan", 1) or 1) if str(c.get("colspan", "1")).isdigit() else 1, 20))
            rspan = int(c.get("rowspan", 1)) if str(c.get("rowspan", "1")).isdigit() else 1
            for _ in range(span):
                row.append(txt)
                if rspan > 1:
                    pending[col] = (txt, rspan - 1)
                col += 1
        while col in pending:
            txt, left = pending[col]
            row.append(txt)
            if left > 1:
                pending[col] = (txt, left - 1)
            else:
                del pending[col]
            col += 1
        if (in_thead or all_th) and not seen_body:
            header_rows += 1
        else:
            seen_body = True
        grid.append(row)
    if len(grid) < 1 or sum(len(r) for r in grid) < 2:
        return None
    width = max(len(r) for r in grid)
    grid = [r + [""] * (width - len(r)) for r in grid]
    if header_rows == 0 and len(grid) > 1 and all(not re.fullmatch(r"[\d.,%$€£\s-]*", c) and c for c in grid[0]):
        header_rows = 1  # plain first row of text-only cells: assume it is a header
    headers: list[str] = []
    if header_rows:
        for j in range(width):
            parts = []
            for i in range(header_rows):
                if grid[i][j] and grid[i][j] not in parts:
                    parts.append(grid[i][j])
            headers.append(" / ".join(parts))
    rows = grid[header_rows:]
    if not rows:
        rows, headers = grid, []
    return {"caption": caption, "headers": headers, "rows": rows}


def _table_markdown(headers: list[str], rows: list[list[str]]) -> str:
    width = max([len(headers)] + [len(r) for r in rows]) if (headers or rows) else 0
    if not headers:
        headers = [f"Column {i + 1}" for i in range(width)]
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


# ---------------------------------------------------------------- structured data
_SKIP_KEYS = {"@context", "url", "image", "logo", "sameas", "@id", "thumbnailurl", "mainentityofpage"}


def _flatten_json(obj, prefix: str, out: list[str], natural_only: bool = False, depth: int = 0):
    if depth > 8 or len(out) >= 80:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in _SKIP_KEYS or k.lower() in {"buildid", "assetprefix", "runtimeconfig", "nextexport"}:
                continue
            _flatten_json(v, f"{prefix}.{k}" if prefix else k, out, natural_only, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:40]:
            _flatten_json(v, prefix, out, natural_only, depth + 1)
    elif isinstance(obj, (str, int, float)) and not isinstance(obj, bool):
        s = str(obj).strip()
        if not s or (natural_only and not (len(s) >= 15 and " " in s)):
            return
        out.append(f"{prefix}: {s[:300]}")


def extract_structured(soup: BeautifulSoup) -> tuple[list[str], list[str], list[str]]:
    """Return (json-ld lines, embedded-app-state lines, json-ld @types)."""
    ld, emb, types = [], [], []
    for s in soup.find_all("script", type=re.compile("ld\\+json", re.I)):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except (ValueError, TypeError):
            continue
        _flatten_json(data, "", ld)
        stack = [data]
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                t = o.get("@type")
                types.extend(t if isinstance(t, list) else [t] if isinstance(t, str) else [])
                stack.extend(o.values())
            elif isinstance(o, list):
                stack.extend(o)
    for s in soup.find_all("script", type=re.compile("^application/json$", re.I)):
        try:
            data = json.loads(s.string or s.get_text() or "")
        except (ValueError, TypeError):
            continue
        _flatten_json(data, "", emb, natural_only=True)
    return ld, emb, types


# ---------------------------------------------------------------- slicing
def _split_long(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    pieces, cur = [], ""
    for sent in sentences(text) or [text]:
        while len(sent) > limit:
            if cur:
                pieces.append(cur)
                cur = ""
            pieces.append(sent[:limit])
            sent = sent[limit:]
        if cur and len(cur) + len(sent) + 1 > limit:
            pieces.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        pieces.append(cur)
    return pieces


def build_slices(blocks: list[Block], page_title: str, settings: Settings) -> list[dict]:
    raw: list[dict] = []
    para_buf: list[Block] = []

    def emit(path, ctype, content, data=None):
        raw.append({"heading_path": list(path), "heading": path[-1] if path else page_title, "content_type": ctype,
                    "content": content, "data": data})

    def flush():
        if not para_buf:
            return
        path = para_buf[0].path
        cur = ""
        for b in para_buf:
            for piece in _split_long(b.text, settings.max_slice_chars):
                if cur and len(cur) + len(piece) + 2 > settings.max_slice_chars:
                    emit(path, "text", cur)
                    cur = piece
                else:
                    cur = f"{cur}\n\n{piece}" if cur else piece
        if cur:
            emit(path, "text", cur)
        para_buf.clear()

    for b in blocks:
        if b.kind == "para":
            if para_buf and para_buf[-1].path != b.path:
                flush()
            para_buf.append(b)
            continue
        lead = ""
        if b.kind in ("list", "table", "deflist") and para_buf and para_buf[-1].path == b.path \
                and para_buf[-1].text.rstrip().endswith(":") and len(para_buf[-1].text) <= 300:
            lead = para_buf.pop().text
        flush()
        if b.kind == "table":
            headers, rows, caption = b.data["headers"], b.data["rows"], b.data["caption"]
            per = max(1, settings.table_rows_per_slice)
            chunks = [rows[i : i + per] for i in range(0, len(rows), per)] or [[]]
            for ci, chunk in enumerate(chunks):
                start = ci * per + 1
                head = "\n".join(x for x in (lead if ci == 0 else "", f"Table: {caption}" if caption else "") if x)
                md = _table_markdown(headers, chunk)
                content = f"{head}\n{md}" if head else md
                if len(chunks) > 1:
                    content = f"(rows {start}-{start + len(chunk) - 1} of {len(rows)})\n{content}"
                emit(b.path, "table", content, {
                    "caption": caption, "headers": headers, "rows": chunk,
                    "row_range": [start, start + len(chunk) - 1], "total_rows": len(rows)})
        elif b.kind in ("list", "deflist"):
            items = b.text.split("\n")  # keep indentation (nesting) in the rendered content
            groups, cur, size = [], [], 0
            for it in items:
                if cur and size + len(it) > settings.max_slice_chars:
                    groups.append(cur)
                    cur, size = [], 0
                cur.append(it)
                size += len(it) + 1
            if cur:
                groups.append(cur)
            for gi, g in enumerate(groups):
                content = "\n".join(([lead] if lead and gi == 0 else []) + g)
                emit(b.path, "list" if b.kind == "list" else "definition_list", content, {"items": [x.strip() for x in g]})
        else:  # code
            for piece in [b.text[i : i + settings.max_slice_chars * 2] for i in range(0, len(b.text), settings.max_slice_chars * 2)]:
                emit(b.path, "code", piece)
    flush()
    return [s for s in raw if len(s["content"].strip()) >= 12 or s["content_type"] in ("table", "list")]


# ---------------------------------------------------------------- page parsing
def _links(soup: BeautifulSoup, base_url: str) -> list[dict]:
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        try:
            absu = urljoin(base_url, href).split("#")[0]
            if urlsplit(absu).scheme not in ("http", "https") or absu in seen:
                continue
        except ValueError:
            continue
        seen.add(absu)
        text = _clean_inline(_inline_text(a))[:150]
        in_nav = a.find_parent(["nav", "footer", "aside"]) is not None
        rel = " ".join(a.get("rel") or []).lower()
        out.append({"url": absu, "text": text, "in_boilerplate": in_nav, "rel": rel})
        if len(out) >= 300:
            break
    return out


_LATEST_TEXT = re.compile(r"\b(?:view|see|go to|read|visit|switch to)\s+(?:the\s+)?(?:latest|newest|current)\s+(?:version|release|documentation|docs)\b", re.I)


def parse_html(html: str, base_url: str, headers: dict, settings: Settings, *, strip_boilerplate: bool = True,
               title_hint: str = "") -> dict:
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    if soup.title and soup.title.get_text():
        title = _clean_inline(soup.title.get_text())
    meta_desc = ""
    for m in soup.find_all("meta"):
        if (m.get("name") or m.get("property") or "").lower() in ("description", "og:description") and m.get("content"):
            meta_desc = _clean_inline(m["content"])[:300]
            break
    html_tag = soup.find("html")
    lang = (html_tag.get("lang") if html_tag else "") or ""
    canonical = ""
    latest_version_url = ""
    for l in soup.find_all("link", href=True):
        rel = " ".join(l.get("rel") or []).lower()
        if "canonical" in rel and not canonical:
            canonical = urljoin(base_url, l["href"])
        if "latest-version" in rel and not latest_version_url:
            latest_version_url = urljoin(base_url, l["href"])
    robots = " ".join((m.get("content") or "") for m in soup.find_all("meta", attrs={"name": re.compile("^robots$", re.I)})).lower()

    ld_lines, emb_lines, ld_types = extract_structured(soup)
    script_count = len(soup.find_all("script"))
    root_empty = any((el := soup.find(id=i)) is not None and len(el.get_text(strip=True)) < 20 for i in ROOT_IDS)

    # hidden content + comments: remove from content, scan for injection
    security_findings: list[dict] = []
    hidden_chars = 0
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        security_findings += scan_text(str(c), "html_comment")
        c.extract()
    for el in soup.find_all(True):
        if getattr(el, "decomposed", False):
            continue
        if _is_hidden(el):
            txt = el.get_text(" ", strip=True)
            hidden_chars += len(txt)
            security_findings += scan_text(txt, "hidden_element")
            el.decompose()
    links = _links(soup, base_url)
    for t in soup.find_all(DROP_TAGS):
        if not getattr(t, "decomposed", False):
            t.decompose()
    if strip_boilerplate:
        for t in soup.find_all(BOILER_TAGS):
            if not getattr(t, "decomposed", False):
                t.decompose()
        for t in soup.find_all("header"):
            if not getattr(t, "decomposed", False) and t.find_parent(["article", "main"]) is None:
                t.decompose()
        for t in soup.find_all(True):
            if not getattr(t, "decomposed", False) and _is_boiler(t):
                t.decompose()

    body = soup.body or soup
    container = body
    body_len = len(body.get_text(strip=True)) or 1
    main = soup.find("main") or soup.find(attrs={"role": "main"})
    if main is None:
        arts = soup.find_all("article")
        main = arts[0] if len(arts) == 1 else None
    if main is not None and len(main.get_text(strip=True)) >= 200 and len(main.get_text(strip=True)) / body_len >= 0.35:
        container = main

    if not title:
        h1 = body.find("h1")
        title = _clean_inline(_inline_text(h1)) if h1 else title_hint

    walker = _Walker()
    walker.walk(container)
    visible_text = " ".join(b.text for b in walker.blocks if b.kind == "para")
    for b in walker.blocks:
        if b.kind == "table":
            visible_text += " " + " ".join(h for h in b.data["headers"]) + " " + " ".join(" ".join(r) for r in b.data["rows"][:50])
        elif b.kind != "para":
            visible_text += " " + b.text

    if strip_boilerplate and len(visible_text.strip()) < 150:
        # boilerplate heuristics may have removed the real content: retry once without them
        return parse_html(html, base_url, headers, settings, strip_boilerplate=False, title_hint=title)

    dates = extract_page_dates(BeautifulSoup(html, "html.parser"), headers, base_url, visible_text)
    visible_chars = len(visible_text.strip())
    needs_render = visible_chars < settings.render_min_chars and (script_count > 0 or root_empty)

    slices = build_slices(walker.blocks, title or title_hint, settings)
    thin = visible_chars < settings.render_min_chars
    if emb_lines and thin:
        slices.append({"heading_path": ["Embedded application data"], "heading": "Embedded application data",
                       "content_type": "structured_data", "content": "\n".join(emb_lines[:60]), "data": None,
                       "extraction": "embedded_json"})
    if ld_lines:
        slices.append({"heading_path": ["Structured data (JSON-LD)"], "heading": "Structured data (JSON-LD)",
                       "content_type": "structured_data", "content": "\n".join(ld_lines), "data": None,
                       "extraction": "json_ld"})

    anchor_chars = sum(len(a.get_text(strip=True)) for a in container.find_all("a"))
    total_chars = len(container.get_text(strip=True)) or 1
    stats = {
        "visible_chars": visible_chars,
        "html_bytes": len(html),
        "text_to_html_ratio": round(visible_chars / max(1, len(html)), 4),
        "link_density": round(min(1.0, anchor_chars / total_chars), 3),
        "headings": sum(1 for _ in container.find_all(list(HEADINGS))),
        "tables": sum(1 for b in walker.blocks if b.kind == "table"),
        "lists": sum(1 for b in walker.blocks if b.kind == "list"),
        "paragraphs": sum(1 for b in walker.blocks if b.kind == "para"),
        "hidden_chars_removed": hidden_chars,
        "script_tags": script_count,
    }
    latest_link = latest_version_url
    if not latest_link:
        for l in links:
            if _LATEST_TEXT.search(l["text"] or ""):
                latest_link = l["url"]
                break
    return {
        "title": title or title_hint,
        "description": meta_desc,
        "lang": lang,
        "canonical": canonical,
        "latest_version_url": latest_link,
        "noindex": "noindex" in robots,
        "jsonld_types": [t for t in ld_types if t],
        "dates": dates,
        "slices": slices,
        "links": links,
        "stats": stats,
        "needs_render": needs_render,
        "hidden_findings": security_findings,
        "boilerplate_stripped": strip_boilerplate,
    }


def finalize_slices(slices: list[dict], page_id: str, url: str, dates: dict, retrieved_at: str) -> tuple[list[dict], dict]:
    """Assign ids, previews, sanitize, per-slice date metadata. Returns (slices, page_security)."""
    page_findings: list[dict] = []
    out = []
    for i, s in enumerate(slices):
        clean, findings, changed = sanitize_text(s["content"])
        content = clean
        # Never leave a high-severity sentence unflagged in slice data fields either
        if changed and s.get("data"):
            s["data"] = None  # structured copy may contain the raw injected text
        applies = extract_applies_to(content)
        ctype = s["content_type"]
        if ctype == "table" and s.get("data"):
            preview = f"Table [{' | '.join(s['data']['headers'])[:120]}] rows {s['data']['row_range'][0]}-{s['data']['row_range'][1]} of {s['data']['total_rows']}"
        else:
            preview = re.sub(r"\s+", " ", content).strip()
            preview = preview[:200] + ("…" if len(preview) > 200 else "")
        out.append({
            "slice_id": f"{page_id}-{i:03d}-{sha1(content, 6)}",
            "index": i,
            "heading": s["heading"],
            "heading_path": s["heading_path"],
            "preview": preview,
            "content_type": ctype,
            "content": content,
            "data": s.get("data"),
            "url": url,
            "char_count": len(content),
            "extraction": s.get("extraction", "html_text"),
            "dates": {
                "published": dates.get("published"), "modified": dates.get("modified"),
                "header_last_modified": dates.get("header_last_modified"), "retrieved": retrieved_at,
                "applies_to": applies, "sources": dates.get("sources", {}),
            },
            "security": {
                "flagged": bool(findings), "risk": risk_from(findings), "findings": findings[:10], "sanitized": changed,
            },
        })
        page_findings += findings
    return out, {"findings": page_findings}
