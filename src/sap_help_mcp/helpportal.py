"""Search and read help.sap.com — the official SAP documentation portal.

The request shapes come from mcp-sap-docs (Apache 2.0,
github.com/marianfoo/mcp-sap-docs), file src/lib/sapHelp.ts: the portal is a SPA
and its own JSON endpoints are not publicly documented, so there was no point in
rediscovering them from scratch. See NOTICE.

Reading a page takes three steps — one request will not give you the full text:
    1) /http.svc/elasticsearch       search; returns the page loio and url
    2) /http.svc/deliverableMetadata by loio + product: build id, buildNo, filePath
    3) /http.svc/pagecontent         by those three: the page HTML fragment
"""

from __future__ import annotations

import html
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .fetcher import build_url, get_json, html_to_markdown

BASE = "https://help.sap.com"
SEARCH_URL = f"{BASE}/http.svc/elasticsearch"
METADATA_URL = f"{BASE}/http.svc/deliverableMetadata"
PAGE_URL = f"{BASE}/http.svc/pagecontent"

# Only the transtypes that can actually be read afterwards. PDFs cannot be opened
# through pagecontent and only add noise to the result list.
TRANSTYPES = "standard,html"
DOCS_PATH_RE = re.compile(
    r"/docs/(?P<product>[^/]+)/(?P<deliverable>[^/]+)/(?P<loio>[^/?#]+?)\.html")

MAX_TEXT_CHARS = 12000


def absolute(url: str) -> str:
    if not url:
        return ""
    return url if url.startswith("http") else BASE + ("" if url.startswith("/") else "/") + url


def search_url(query: str, *, product: str = "", version: str = "",
               limit: int = 10, language: str = "en-US") -> str:
    return build_url(SEARCH_URL, {
        "transtype": TRANSTYPES,
        "state": "PRODUCTION,TEST,DRAFT",
        "product": product,
        "version": version,
        "q": query,
        "to": str(max(0, min(int(limit), 20) - 1)),
        "area": "content",
        "advancedSearch": "0",
        "excludeNotSearchable": "1",
        "language": language,
    })


ON_PREMISE = "SAP_S4HANA_ON-PREMISE"
MAX_CANDIDATES = 5


def _edition_url(url: str, version: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    params = urllib.parse.parse_qs(parsed.query)
    params["version"] = [version]
    return parsed._replace(query=urllib.parse.urlencode(params, doseq=True)).geturl()


def _hits(query: str, product: str, version: str, limit: int) -> tuple[list, str | None]:
    url = search_url(query, product=product, version=version, limit=limit)
    data, err = get_json(url, referer=BASE)
    if err:
        return [], err
    hits = ((data or {}).get("data") or {}).get("results")
    if not isinstance(hits, list):
        return [], "The portal did not return a results list."
    rows = []
    for h in hits:
        if not isinstance(h, dict):
            continue
        url = absolute(h.get("url") or "")
        parsed = urllib.parse.urlsplit(url)
        path = DOCS_PATH_RE.fullmatch(parsed.path)
        if parsed.scheme != "https" or parsed.hostname != "help.sap.com" or not path:
            continue
        pid = h.get("productId") or path["product"]
        vid = h.get("versionId") or urllib.parse.parse_qs(parsed.query).get("version", [""])[0]
        if product and (product != pid or product != path["product"]):
            continue
        if version and version != vid:
            continue
        rows.append({
            "title": html.unescape(h.get("title") or "").strip(),
            "url": _edition_url(url, vid) if vid else url,
            "guide": h.get("deliverableTitle") or "",
            "product": h.get("product") or pid, "product_id": pid,
            "version": h.get("version") or vid, "version_id": vid,
            "snippet": html.unescape(re.sub(r"<[^>]+>", "", h.get("snippet") or "")).strip(),
        })
    return rows, None


def _unique(rows: list) -> list:
    seen = set()
    result = []
    for row in rows:
        key = (urllib.parse.urlsplit(row["url"]).path, row["version_id"])
        if key not in seen:
            seen.add(key)
            result.append(row)
    return result


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def _score(query: str, title: str) -> int:
    """Preserve portal order within each tier, including partial matches."""
    terms, words = _words(query), _words(title)
    if not terms:
        return 0
    if terms == words:
        return 3
    if set(terms) <= set(words):
        return 2
    # Plural forms such as "Multiple Account Assignments".
    return int(all(t in words or (len(t) > 3 and t + "s" in words) for t in terms))


def _identifiers(query: str) -> set[str]:
    """Recognize ABAP names, transaction codes and standalone uppercase keys."""
    tokens = re.findall(r"\w+", query)
    return {t.casefold() for t in tokens if re.fullmatch(r"[A-Za-z]\w+", t) and (
        "_" in t or (len(t) >= 3 and any(c.isdigit() for c in t))
        or (len(t) >= 4 and t.isupper() and (len(tokens) == 1 or not query.isupper()))
    )}


def _usage(text: str, codes: set[str]) -> int:
    """A direct instruction is stronger evidence than an incidental mention."""
    # SAP transaction directories pair an Activity column with a Transaction column.
    if codes:
        for header in re.finditer(r"\bactivity[\s|]+transaction\b", text, re.I):
            if codes.intersection(_words(text[header.end():header.end() + 160])):
                return 3
    best = 0
    for m in re.finditer(r"\b(program|report|transaction)\s*[:(`]*\s*(\w+)\b", text, re.I):
        if not codes or m[2].casefold() in codes:
            if codes or "_" in m[2] or any(c.isdigit() for c in m[2]):
                direct = m[1].lower() == "program" and "(" not in m[0]
                best = max(best, 2 if direct else 1)
    return best


class _Match:
    def __init__(self, query: str):
        self.codes = _identifiers(query)
        terms = [w for w in _words(query) if w not in self.codes]
        self.phrase = " ".join(terms)
        self.keywords = set(terms) - {"a", "an", "the", "of", "for", "in", "on", "and", "to"}

    def rank(self, row: dict) -> tuple:
        title = row["title"]
        body = row["snippet"]
        words = set(_words(title))
        guide = set(_words(row.get("guide", "")))
        evidence = words | set(_words(body))
        code_hit = bool(self.codes) and self.codes <= evidence
        tier = _score(self.phrase, title)
        # A query may qualify a topic with its guide or include extra context.
        # Require two meaningful title words and evidence for the rest.
        overlap = self.keywords & words
        if not tier and len(overlap) >= 2 and self.keywords <= evidence | guide:
            tier = 1
            if words == overlap and self.keywords <= words | guide:
                tier = 3
        phrase_hit = tier in (1, 2) and self.phrase in " ".join(body.casefold().split())
        if phrase_hit:
            tier = 2
        usage = _usage(body, self.codes)
        # Migration prerequisites often mention transactions only in passing.
        migration = {"migration", "objects"} <= guide and "migration" not in self.keywords
        return (code_hit, tier, phrase_hit, not migration, usage == 3, len(self.codes & words),
                usage, len(self.keywords & guide), len(overlap), -len(words) if tier else 0)


def _verified(row: dict, match: _Match, product: str, version: str) -> dict | None:
    url = _edition_url(row["url"], version)
    page = _read_page(url)
    if page.get("request_failed"):
        # A topic from a newer release may simply not exist in this edition.
        if page["error"].startswith("SAP responded HTTP 404 "):
            return None
        return page
    if "error" in page or page["product_id"] != product or page["version_id"] != version:
        return None
    text = " ".join(page["content"].split())
    verified = {
        "title": page["title"], "url": url, "snippet": text, "guide": page["guide"],
        "product": page["product_name"], "product_id": product,
        "version": page["version_name"], "version_id": version,
        "verified_for_version": True,
    }
    rank = match.rank(verified)
    if not (rank[0] if match.codes else rank[1]):
        return None
    return verified


def _excerpt(text: str, codes: set[str]) -> str:
    """Keep the matching identifier visible even beyond the first read part."""
    start = 0
    if codes:
        pos = next((m.start() for m in re.finditer(r"\w+", text)
                    if m[0].casefold() in codes), 0)
        start = max(0, pos - 140)
    return text[start:start + 400]


def _candidates(rows: list, match: _Match) -> list:
    # Same topic in several releases costs only one lookup in the target edition.
    ordered = sorted(rows, key=match.rank, reverse=True)
    by_path = {}
    for row in ordered:
        if not match.codes and not match.rank(row)[1]:
            continue
        by_path.setdefault(urllib.parse.urlsplit(row["url"]).path, row)
        if len(by_path) == MAX_CANDIDATES:
            break
    return list(by_path.values())


def search(query: str, *, product: str = "", version: str = "",
           limit: int = 10) -> dict:
    """Rank topics and verify additional matches in the selected edition."""
    if not (query or "").strip():
        return {"error": "Empty query."}
    product, version = product.strip(), version.strip()
    if product == "SAP_S4HANA_ON_PREMISE":
        product = ON_PREMISE
    if any(c.isspace() for c in version):
        return {"error": "Use version_id (e.g. 2021.002) instead of a display name."}
    limit = min(20, max(1, limit))
    match = _Match(query)
    rows, err = _hits(query, product, version, 20)
    if err:
        return {"error": err, "query": query, "endpoint": SEARCH_URL}

    result = {"query": query, "source": "help.sap.com"}
    if product and version and (match.codes or not any(
            _score(query, r["title"]) >= 2 for r in rows)):
        broad, err = _hits(query, product, "", 20)
        if err:
            result["partial"] = "Could not check additional topics. " + err
        # The portal also returns fuzzy code matches within the selected version.
        # Require exact tokens on the page even for those hits.
        if match.codes:
            broad, rows = rows + broad, []
        candidates = _candidates(broad, match)
        if candidates:
            with ThreadPoolExecutor(max_workers=MAX_CANDIDATES) as pool:
                pages = list(pool.map(lambda r: _verified(r, match, product, version), candidates))
            if any(p and "error" in p for p in pages):
                result.setdefault("partial", "Some candidate pages could not be fetched.")
            rows = [p for p in pages if p and "error" not in p] + rows

    rows = _unique(rows)
    rows.sort(key=match.rank, reverse=True)
    rows = rows[:limit]
    for row in rows:
        if row.get("verified_for_version"):
            row["snippet"] = _excerpt(row["snippet"], match.codes)
    result.update(results=rows, found=len(rows))
    if not rows and "partial" not in result:
        result["note"] = "No matching pages for these filters. Try different English terms."
    elif rows:
        result["hint"] = ("Read the full text with sap_help_read(url). Reuse product_id and "
                          "version_id for filters, e.g. SAP_S4HANA_ON-PREMISE and 2021.002.")
    return result


def _read_page(ref: str) -> dict:
    """Full text of a help.sap.com page by its URL (the url from sap_help_search)."""
    ref = (ref or "").strip()
    m = DOCS_PATH_RE.fullmatch(urllib.parse.urlsplit(ref).path)
    if not m:
        return {"error": "This does not look like help.sap.com/docs/<product>/<deliverable>/"
                         "<loio>.html — pass the url field returned by sap_help_search."}
    product_url, deliverable_url, loio = m.group("product", "deliverable", "loio")
    # urlsplit + parse_qs rather than a regex: the values are percent-encoded, and a
    # trailing #fragment must not end up glued to the version.
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(ref).query)
    version = (qs.get("version") or [""])[0]
    language = (qs.get("locale") or ["en-US"])[0]

    meta_url = build_url(METADATA_URL, {
        "product_url": product_url,
        "topic_url": f"{loio}.html",
        "version": version,
        "loadlandingpageontopicnotfound": "true",
        "deliverable_url": deliverable_url,
        "language": language,
        "deliverableInfo": "1",
        "toc": "1",
    })
    meta, err = get_json(meta_url, referer=BASE)
    if err:
        return {"error": err, "step": "deliverableMetadata", "request_failed": True}

    mdata = (meta or {}).get("data") or {}
    deliverable = mdata.get("deliverable") or {}
    deliverable_id, build_no = deliverable.get("id"), deliverable.get("buildNo")
    file_path = mdata.get("filePath")
    if not deliverable_id or not build_no or not file_path:
        return {"error": "The requested topic has no page build in this edition.",
                "step": "deliverableMetadata"}

    actual = deliverable.get("version")
    product_id = deliverable.get("product")
    if version and actual != version:
        return {"error": "Could not confirm the requested version.", "step": "deliverableMetadata"}
    if version and product_id != product_url:
        return {"error": "Could not confirm the requested product.", "step": "deliverableMetadata"}
    if re.fullmatch(r"[a-fA-F0-9]{32}|[0-9]+", loio):
        topic = mdata.get("topicLoio") or file_path.rsplit("/", 1)[-1].removesuffix(".html")
        if topic.lower() != loio.lower():
            return {"error": "The portal returned another topic.", "step": "deliverableMetadata"}

    page, err = get_json(build_url(PAGE_URL, {
        "deliverableInfo": "1", "deliverable_id": deliverable_id,
        "buildNo": build_no, "file_path": file_path}), referer=BASE)
    if err:
        return {"error": err, "step": "pagecontent", "request_failed": True}

    pdata = (page or {}).get("data") or {}
    body = pdata.get("body") or ""
    if not body:
        return {"error": "The page came back empty (no body).", "step": "pagecontent"}

    text = html_to_markdown(body).strip()
    if not text:
        return {"error": "The page has no readable text.", "step": "pagecontent"}
    return {
        "title": ((pdata.get("currentPage") or {}).get("t")
                  or deliverable.get("title") or loio),
        "url": ref,
        "product": product_url,
        "product_id": product_id or product_url,
        "product_name": deliverable.get("productName") or product_url,
        "version": actual or "latest",
        "version_id": actual or "",
        "version_name": deliverable.get("versionName") or actual or "latest",
        "guide": (pdata.get("deliverable") or {}).get("title") or "",
        "content": text,
        "source": "help.sap.com",
    }


def read(ref: str, *, part: int = 1) -> dict:
    """Return a single MCP-sized part of a topic."""
    if part < 1:
        return {"error": "Part numbers start at 1."}
    out = _read_page(ref)
    if "error" in out:
        return out
    text = out["content"]
    total_parts = max(1, (len(text) + MAX_TEXT_CHARS - 1) // MAX_TEXT_CHARS)
    if part > total_parts:
        return {"error": "Part exceeds the page length.", "total_parts": total_parts}
    chunk = text[(part - 1) * MAX_TEXT_CHARS: part * MAX_TEXT_CHARS]

    out.update(part=part, total_parts=total_parts, content=chunk)
    if part < total_parts:
        out["more"] = f"Part {part} of {total_parts}; next: sap_help_read(url, part={part + 1})."
    return out
