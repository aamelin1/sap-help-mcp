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


def _verified(row: dict, query: str, product: str, version: str) -> dict | None:
    url = _edition_url(row["url"], version)
    page = read(url)
    if ("error" in page or page["product_id"] != product or page["version_id"] != version
            or not _score(query, page["title"])):
        return None
    return {
        "title": page["title"], "url": url, "snippet": " ".join(page["content"].split())[:400],
        "product": page["product_name"], "product_id": product,
        "version": page["version_name"], "version_id": version,
        "verified_for_version": True,
    }


def search(query: str, *, product: str = "", version: str = "",
           limit: int = 10) -> dict:
    """Prefer title matches. Only promote topics opened in the selected edition."""
    if not (query or "").strip():
        return {"error": "Empty query."}
    product, version = product.strip(), version.strip()
    if product == "SAP_S4HANA_ON_PREMISE":
        product = ON_PREMISE
    if any(c.isspace() for c in version):
        return {"error": "Use version_id (e.g. 2021.002) instead of a display name."}
    limit = min(20, max(1, limit))
    rows, err = _hits(query, product, version, limit)
    if err:
        return {"error": err, "query": query, "endpoint": SEARCH_URL}

    result = {"query": query, "source": "help.sap.com"}
    if product and version and not any(_score(query, r["title"]) >= 2 for r in rows):
        # Search other editions only for topic identifiers. Never copy their snippets.
        broad, err = _hits(query, product, "", MAX_CANDIDATES)
        if err:
            result["partial"] = "Could not check additional topics. " + err
        else:
            candidates = _unique([r for r in broad if _score(query, r["title"])])
            if candidates:
                with ThreadPoolExecutor(max_workers=MAX_CANDIDATES) as pool:
                    pages = pool.map(lambda r: _verified(r, query, product, version),
                                     candidates[:MAX_CANDIDATES])
                    rows = [page for page in pages if page] + rows

    rows = _unique(rows)
    rows.sort(key=lambda r: _score(query, r["title"]), reverse=True)
    result.update(results=rows[:limit], found=min(limit, len(rows)))
    if not rows:
        result["note"] = "No matching pages for these filters. Try different English terms."
    else:
        result["hint"] = ("Read the full text with sap_help_read(url). Reuse product_id and "
                          "version_id for filters, e.g. SAP_S4HANA_ON-PREMISE and 2021.002.")
    return result


def read(ref: str, *, part: int = 1) -> dict:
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

    if part < 1:
        return {"error": "Part numbers start at 1."}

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
        return {"error": err, "step": "deliverableMetadata"}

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
        return {"error": err, "step": "pagecontent"}

    pdata = (page or {}).get("data") or {}
    body = pdata.get("body") or ""
    if not body:
        return {"error": "The page came back empty (no body).", "step": "pagecontent"}

    text = html_to_markdown(body).strip()
    if not text:
        return {"error": "The page has no readable text.", "step": "pagecontent"}
    total_parts = max(1, (len(text) + MAX_TEXT_CHARS - 1) // MAX_TEXT_CHARS)
    if part > total_parts:
        return {"error": "Part exceeds the page length.", "total_parts": total_parts}
    chunk = text[(part - 1) * MAX_TEXT_CHARS: part * MAX_TEXT_CHARS]

    out = {
        "title": ((pdata.get("currentPage") or {}).get("t")
                  or deliverable.get("title") or loio),
        "url": ref,
        "product": product_url,
        "product_id": product_id or product_url,
        "product_name": deliverable.get("productName") or product_url,
        "version": actual or "latest",
        "version_id": actual or "",
        "version_name": deliverable.get("versionName") or actual or "latest",
        "part": part,
        "total_parts": total_parts,
        "content": chunk,
        "source": "help.sap.com",
    }
    if part < total_parts:
        out["more"] = f"Part {part} of {total_parts}; next: sap_help_read(url, part={part + 1})."
    return out
