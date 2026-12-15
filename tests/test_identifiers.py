"""Edition-specific regressions based on public SAP Help searches, December 2026."""
import pytest

from sap_help_mcp import helpportal as H
from test_editions import PID, VID, hit, metadata, portal


def pinned(query, limit=1):
    return H.search(query, product=PID, version=VID, limit=limit)


def test_code_behind_first_five_and_after_part_one(monkeypatch):
    prior = [hit("Integration", version="2025.002", topic=str(i)*32) for i in range(7)]
    candidate = dict(hit("Foreign Currency Valuation", version="2025.002"),
                     snippet="You can use program <b>FAGL_FCV</b> for foreign currency valuation.")
    calls = portal(monkeypatch, [], prior + [candidate],
                   body="<p>" + "x " * 6200 + "You can use program FAGL_FCV for foreign currency valuation.</p>",
                   title="Foreign Currency Valuation")
    result = pinned("fagl_fcv")
    row, = result["results"]
    assert row["verified_for_version"] and row["version_id"] == VID
    assert "FAGL_FCV" in row["snippet"] and len(row["snippet"]) <= 400
    assert "2025" not in str(row)
    assert calls[1][1]["to"] == ["19"]
    assert sum(c[0] == "deliverableMetadata" for c in calls) == H.MAX_CANDIDATES
    assert "FAGL_FCV" in H.read(row["url"], part=2)["content"]


@pytest.mark.parametrize("body", ["FAGL_FCV_OLD", "ZFAGL_FCV", "FAGL_FCV2", "FAGL FCV"])
def test_code_needs_exact_evidence_even_for_strict_hits(monkeypatch, body):
    candidate = dict(hit("Integration"), snippet="transaction FAGL_FCV")
    portal(monkeypatch, [candidate], [dict(candidate, versionId="2025.002")], body=body)
    assert pinned("FAGL_FCV")["found"] == 0


@pytest.mark.parametrize("code", ["F110", "MIRO", "FAGLGVTR", "FAGL_FCV"])
def test_code_in_body_and_duplicate_editions(monkeypatch, code):
    calls = portal(monkeypatch, [], [hit(version="2025.002"), hit(version="2023.latest")],
                   body=f"<p>Transaction <b>{code}</b></p>")
    assert pinned(code)["found"] == 1
    assert sum(c[0] == "pagecontent" for c in calls) == 1


def test_wrong_release_and_fuzzy_mixed_query(monkeypatch):
    portal(monkeypatch, [], [hit()], body="FAGL_FCV", meta=metadata(version="2025.002"))
    assert not pinned("FAGL_FCV")["results"]
    portal(monkeypatch, [hit("Foreign Currency Valuation")], title="Foreign Currency Valuation")
    assert not pinned("FAGL_FCV foreign currency valuation")["results"]


def test_failed_verification_is_not_a_clean_miss(monkeypatch):
    portal(monkeypatch, [], [hit()])
    monkeypatch.setattr(H, "_read_page", lambda url: {"error": "timeout", "request_failed": True})
    result = pinned("FAGL_FCV")
    assert result["found"] == 0 and result["partial"] and "note" not in result


def test_fi_guide_context_and_exact_title(monkeypatch):
    query = "Document Splitting in General Ledger Accounting"
    guide = "General Ledger Accounting (FI-GL)"
    portal(monkeypatch, [hit("FI - Ledger group specific open item", topic="b"*32)],
           [dict(hit("Document Splitting", version="2025.002"), deliverableTitle=guide)])
    base = H.get_json

    def fetch(url, **kwargs):
        data, err = base(url, **kwargs)
        if url.startswith(H.PAGE_URL):
            data["data"].update(currentPage={"t": "Document Splitting"}, deliverable={"title": guide})
        return data, err

    monkeypatch.setattr(H, "get_json", fetch)
    row, = pinned(query)["results"]
    assert row["title"] == "Document Splitting" and row["guide"] == guide
    assert row["verified_for_version"]


def test_title_tie_and_mixed_code_prefer_direct_usage():
    topic = hit("Foreign Currency Valuation")
    other = dict(topic, snippet="Use this component to valuate")
    direct = dict(topic, snippet="You can use program `FAGL_FCV` for foreign currency valuation.")
    for query in ("Foreign Currency Valuation", "foreign currency valuation FAGL_FCV"):
        rank = H._Match(query).rank
        assert rank(direct) > rank(other)


def test_context_must_be_present_in_target_edition(monkeypatch):
    candidate = dict(hit("Executing the Payment Program"), snippet="automatic payment program")
    portal(monkeypatch, [], [candidate], title=candidate["title"], body="Payment program")
    assert not pinned("Automatic Payment Program")["results"]
    portal(monkeypatch, [], [candidate], title=candidate["title"],
           body="This section describes how to execute the automatic payment program.")
    assert pinned("Automatic Payment Program")["results"][0]["title"] == candidate["title"]


def test_transaction_directory_and_migration_context():
    match = H._Match("MIRO")
    directory = hit("Online Invoice Verification (MM-IV)")
    directory["snippet"] = "Activity | Transaction | | Enter Invoice | MIRO"
    assert match.rank(directory) > match.rank(hit("Down Payment Clearing with MIRO"))
    assert H._identifiers("MIRO invoice") == {"miro"}
    assert H._identifiers("FOREIGN CURRENCY VALUATION") == set()
    rank = H._Match("FAGLGVTR").rank
    topic = dict(hit("Fiscal Year Change in Asset Accounting: FAQ"), snippet="Transaction FAGLGVTR")
    migration = dict(hit("Fixed asset (including balance)"), snippet="FAGLGVTR",
                     guide="Migration Objects for SAP S/4HANA")
    assert rank(topic) > rank(migration)


def test_absent_topic_does_not_signal_a_network_failure(monkeypatch):
    portal(monkeypatch, [], [hit()])
    monkeypatch.setattr(H, "_read_page", lambda url: {
        "error": "SAP responded HTTP 404 Not Found.", "request_failed": True})
    result = pinned("FAGL_FCV")
    assert result["found"] == 0 and "partial" not in result
