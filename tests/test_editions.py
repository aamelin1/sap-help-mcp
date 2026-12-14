"""Offline regression cases for release-specific SAP Help results."""
from urllib.parse import parse_qs, urlsplit

import pytest

from sap_help_mcp import helpportal as H

PID = "SAP_S4HANA_ON-PREMISE"
VID = "2021.002"
QUERY = "Balance Carryforward"
TOPIC = "a" * 32


def hit(title=QUERY, version=VID, topic=TOPIC):
    return {"title": title, "productId": PID, "versionId": version,
            "version": "Display text", "product": "SAP S/4HANA",
            "url": f"/docs/{PID}/guide/{topic}.html?locale=en-US&version={version}",
            "snippet": "Other edition &amp; details"}


def metadata(**changes):
    delivery = dict(id=1, buildNo=2, product=PID, productName="SAP S/4HANA",
                    version=VID, versionName="2021 FPS02 (May 2022)")
    delivery.update(changes)
    return {"deliverable": delivery, "topicLoio": TOPIC, "filePath": TOPIC + ".html"}


def portal(monkeypatch, strict, broad=(), meta=None, body="<p>Target edition</p>", title=QUERY):
    calls = []

    def fetch(url, **kwargs):
        path = urlsplit(url)
        args = parse_qs(path.query)
        calls.append((path.path.rsplit("/", 1)[-1], args))
        if path.path.endswith("elasticsearch"):
            rows = strict if "version" in args else broad
            if rows is None:
                return None, "timeout"
            data = {"results": rows}
        elif path.path.endswith("deliverableMetadata"):
            data = metadata() if meta is None else meta
        else:
            assert path.path.endswith("pagecontent")
            data = {"currentPage": {"t": title}, "body": body}
        return {"data": data}, None

    monkeypatch.setattr(H, "get_json", fetch)
    return calls


def search(**kw):
    return H.search(QUERY, product=PID, version=VID, **kw)


def test_alias_ids_deduplication_and_exact_match(monkeypatch):
    calls = portal(monkeypatch, [hit("Unrelated", topic="b"*32), hit(), hit()])
    r = H.search(QUERY, product="SAP_S4HANA_ON_PREMISE", version=VID)
    assert len(calls) == 1 and calls[0][1]["product"] == [PID]
    assert r["found"] == 2
    first = r["results"][0]
    assert first["title"] == QUERY and first["version"] == "Display text"
    assert first["version_id"] == VID and first["product_id"] == PID
    assert first["snippet"] == "Other edition & details"


def test_display_version_gives_actionable_error(monkeypatch):
    calls = portal(monkeypatch, [])
    assert "version_id" in H.search(QUERY, version="2021 FPS02 (May 2022)")["error"]
    assert not calls


def test_fallback_checks_real_page_and_builds_new_snippet(monkeypatch):
    calls = portal(monkeypatch, [hit("Asset migration", topic="c"*32)],
                   [hit(version="2025.002"), hit(version="2025.002")])
    r = search(limit=1)
    assert r["found"] == 1
    row = r["results"][0]
    assert row["verified_for_version"] and row["version_id"] == VID
    assert row["version"].startswith("2021 FPS02")
    assert row["snippet"] == "Target edition" and "2025" not in str(row)
    assert "locale=en-US" in row["url"] and "version=2021.002" in row["url"]
    assert [c[0] for c in calls] == ["elasticsearch", "elasticsearch",
                                      "deliverableMetadata", "pagecontent"]
    assert "version" not in calls[1][1] and calls[1][1]["product"] == [PID]
    assert calls[2][1]["version"] == [VID]


@pytest.mark.parametrize("meta", [
    {}, metadata(version="2025.002"), metadata(version=None),
    metadata(product="SAP_ERP"), dict(metadata(), topicLoio="b"*32),
])
def test_unconfirmed_candidates_never_returned(monkeypatch, meta):
    calls = portal(monkeypatch, [], [hit(version="2025.002")], meta=meta)
    assert search()["results"] == []
    assert calls[-1][0] == "deliverableMetadata"


@pytest.mark.parametrize("params", [{"body": "   "}, {"title": "Welcome"}])
def test_empty_page_or_landing_page_is_rejected(monkeypatch, params):
    portal(monkeypatch, [], [hit(version="2025.002")], **params)
    assert search()["found"] == 0


def test_mixed_editions_and_bad_links(monkeypatch):
    portal(monkeypatch, [hit(version="2025.002"), dict(hit(), productId="SAP_ERP"),
                         dict(hit(), url="https://invalid.example/docs/a/b/c.html")])
    assert search()["found"] == 0


def test_no_broad_search_on_source_failure(monkeypatch):
    calls = portal(monkeypatch, None)
    assert "error" in search() and len(calls) == 1


def test_optional_search_failure_preserves_strict_results(monkeypatch):
    portal(monkeypatch, [hit("Asset migration")], None)
    result = search()
    assert result["found"] == 1 and "partial" in result


def test_last_part_ends_and_invalid_parts_do_not_repeat(monkeypatch):
    monkeypatch.setattr(H, "MAX_TEXT_CHARS", 4)
    portal(monkeypatch, [], body="abcdefgh")
    url = H.absolute(hit()["url"])
    assert "part=2" in H.read(url)["more"]
    last = H.read(url, part=2)
    assert last["content"] == "efgh" and "more" not in last
    for part in [0, 3]:
        assert "error" in H.read(url, part=part)


def test_plural_title_matches_identifier_terms():
    assert H._score("Multiple Account Assignment", "Specifying Multiple Account Assignments")
    assert not H._score("FI", "Financials")


def test_http_challenge_and_host_diagnostics(monkeypatch):
    from urllib.error import HTTPError

    from sap_help_mcp import fetcher

    monkeypatch.setattr(fetcher, "_last_response", {"help.sap.com": "unknown",
                                                   "community.sap.com": "unknown"})

    def blocked(req, **kw):
        raise HTTPError(req.full_url, 403, "Forbidden", {"cf-mitigated": "challenge"}, None)

    monkeypatch.setattr(fetcher.urllib.request, "urlopen", blocked)
    data, error = fetcher.get_json(H.BASE, use_cache=False)
    assert data is None and "403" in error and "Cloudflare" in error
    assert fetcher.source_status() == {"help.sap.com": "challenge", "community.sap.com": "unknown"}


def test_absent_file_path_is_not_reconstructed(monkeypatch):
    portal(monkeypatch, [], meta=dict(metadata(), filePath=None))
    assert "error" in H.read(H.absolute(hit()["url"]))
