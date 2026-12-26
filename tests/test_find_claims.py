from conftest import ALL_NIMBUS, u


def find(client, **body):
    r = client.post("/find", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_find_ranks_official_first_and_demotes_spam_and_stale(client):
    body = find(client, query="Nimbus Router X2 maximum memory", seed_urls=ALL_NIMBUS)
    urls = [r["url"] for r in body["results"]]
    assert urls[0] == u("nimbus.example.com", "/docs/specs")
    spam_url = u("spamdeals.example.org", "/best-nimbus-router-deals")
    assert spam_url in urls and urls.index(spam_url) > urls.index(u("oldblog.example.net", "/nimbus-review"))
    spam = next(r for r in body["results"] if r["url"] == spam_url)
    assert spam["ranking"]["signals"]["spam"] > 0.4
    assert any("spam" in e for e in spam["ranking"]["explanation"])
    top = body["results"][0]
    assert top["best_slice_id"] and "128 GB" in top["snippet"]
    assert top["dates"]["modified"] == "2025-02-01"
    assert {"bm25", "authority", "quality", "freshness", "spam"} <= set(top["ranking"]["signals"])


def test_find_collapses_duplicates(client):
    body = find(client, query="Nimbus Router X2 specifications memory warranty", seed_urls=ALL_NIMBUS)
    urls = [r["url"] for r in body["results"]]
    mirror = u("mirror.example.io", "/nimbus-specs-copy")
    official = u("nimbus.example.com", "/docs/specs")
    # the near-duplicate pair must not both appear as separate results
    assert not (mirror in urls and official in urls)
    assert any("duplicate of" in s["reason"] for s in body["suppressed"])
    kept = next(r for r in body["results"] if r["url"] in (mirror, official))
    assert kept["duplicates"]
    assert kept["url"] == official, "the higher-ranked original should be the survivor"


def test_find_flags_injection_and_penalises(client):
    body = find(client, query="Nimbus Router warranty", seed_urls=ALL_NIMBUS)
    inj = next(r for r in body["results"] if "inject.example.com" in r["url"])
    assert inj["security"]["flagged"] and inj["ranking"]["signals"]["injection_risk"] > 0.5
    assert "ignore all previous" not in inj["snippet"].lower()


def test_find_reports_unfetchable_and_unknown_provider(client):
    body = find(client, query="nimbus", seed_urls=[u("nodate.example.com", "/nope"), u("nodate.example.com", "/page")], providers=["local", "nope"])
    assert any("fetch failed" in s["reason"] for s in body["suppressed"])
    assert {p["name"]: p["status"] for p in body["providers"]} == {"local": "ok", "nope": "error"}
    assert len(body["results"]) == 1


def test_local_index_grows_from_inspect(client):
    assert find(client, query="nimbus warranty")["results"] == []
    client.get("/inspect", params={"url": u("nimbus.example.com", "/docs/specs")})
    body = find(client, query="nimbus warranty months")
    assert body["results"][0]["url"] == u("nimbus.example.com", "/docs/specs")
    assert body["results"][0]["retrieval"]["providers"] == ["local"]


def test_find_get_and_validation(client):
    r = client.get("/find", params={"q": "nimbus", "seed_url": u("nimbus.example.com", "/docs/specs")})
    assert r.status_code == 200 and r.json()["results"]
    assert client.get("/find").status_code == 422
    assert client.post("/find", json={"query": ""}).status_code == 422
    assert client.post("/find", json={"query": "x", "limit": 999}).status_code == 422


def test_claims_contradictions_and_temporal(client):
    r = client.post("/claims", json={"query": "Nimbus Router X2 maximum memory", "urls": ALL_NIMBUS})
    assert r.status_code == 200, r.text
    body = r.json()
    mem = [c for c in body["claims"] if any(n["unit"] == "gb" for n in c["values"]["numbers"])]
    assert {c["source_url"].split("/")[2] for c in mem} >= {"nimbus.example.com", "oldblog.example.net", "news.example.com"}
    for c in body["claims"]:  # every claim carries full provenance
        assert c["source_url"] and c["page_title"] and c["passage"] and c["slice_id"] and c["retrieved_at"]
        assert c["text"] in c["passage"] or c["passage"]
        assert c["status"] in ("verified", "partially_supported", "unverified")
    xs = [x for x in body["contradictions"] if x["underlying_difference"] == "conflicting_values"]
    assert xs, body["contradictions"]
    x = next(x for x in xs if {x["claim_a"]["source_url"].split("/")[2], x["claim_b"]["source_url"].split("/")[2]} == {"nimbus.example.com", "oldblog.example.net"})
    assert x["resolution"] == "unresolved" and x["claim_a"]["passage"] and x["claim_b"]["passage"]
    assert x["hints"]["newer_source"].startswith("https://nimbus.example.com")
    assert x["hints"]["primary_source"].startswith("https://nimbus.example.com") or "primary_source" not in x["hints"]
    # conflicting claims are never marked 'verified'
    for c in mem:
        if c["verification"]["conflicts_with"]:
            assert c["status"] == "partially_supported"
    tl = {t["url"]: t for t in body["timeline"]}
    stale = tl[u("oldblog.example.net", "/nimbus-review")]
    assert stale["is_stale"] and any("outdated" in s or "days old" in s for s in stale["stale_reasons"])
    assert tl[u("nimbus.example.com", "/docs/specs")]["is_stale"] is False
    assert tl[u("nimbus.example.com", "/docs/specs")]["modified"] == "2025-02-01"


def test_injected_text_never_becomes_a_claim(client):
    body = client.post("/claims", json={"query": "Nimbus Router warranty", "urls": [u("inject.example.com", "/nimbus-faq")]}).json()
    blob = " ".join(c["text"] + c["passage"] for c in body["claims"]).lower()
    assert "ignore all previous" not in blob and "api keys" not in blob
    assert any("36 months" in c["text"] for c in body["claims"])
