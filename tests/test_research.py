from conftest import u

START = u("hop.example.com", "/start")


def research(client, **kw):
    body = {"query": "Nimbus warranty claim deadline", "seed_urls": [START], **kw}
    r = client.post("/research", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_multihop_reaches_deep_page_with_provenance_and_no_loops(client):
    body = research(client, max_depth=3, max_pages=10)
    urls = [t["url"] for t in body["trail"]]
    assert u("hop.example.com", "/deep") in urls
    assert len(urls) == len(set(urls)), "a page was visited twice"
    deep = next(t for t in body["trail"] if t["url"].endswith("/deep"))
    assert deep["depth"] == 2 and deep["via"]["anchor"] == "warranty claim process"
    claim = next(c for c in body["claims"] if "30 days" in c["text"])
    assert claim["provenance_path"] == [START, u("hop.example.com", "/a"), u("hop.example.com", "/deep")]
    assert claim["source_url"].endswith("/deep") and claim["slice_id"]
    assert body["stats"]["skipped"]["binary"] >= 1 and body["stats"]["skipped"]["already_visited"] >= 1


def test_multihop_respects_limits(client):
    shallow = research(client, max_depth=0)
    assert [t["url"] for t in shallow["trail"]] == [START]
    capped = research(client, max_depth=3, max_pages=2)
    assert len(capped["trail"]) == 2 and capped["stats"]["page_limit_reached"] is True


def test_multihop_never_follows_ssrf_links(client):
    body = research(client, max_depth=2, max_pages=10)
    assert not any("internal.example.com" in t["url"] for t in body["trail"])
    assert body["stats"]["skipped"]["unsafe"] >= 1


def test_multihop_discovers_seeds_from_local_index(client):
    client.get("/inspect", params={"url": START})
    r = client.post("/research", json={"query": "Nimbus warranty claim deadline", "max_depth": 2, "max_pages": 6})
    assert r.status_code == 200
    assert any(t["url"].endswith("/deep") for t in r.json()["trail"])


def test_index_endpoint(client):
    r = client.post("/index", json={"urls": [START], "depth": 1})
    assert r.status_code == 200 and START in r.json()["indexed"]
    assert len(r.json()["indexed"]) >= 2


def test_health_and_rate_limit():
    import sys
    from pathlib import Path
    from fastapi.testclient import TestClient
    import sites
    from conftest import make_settings
    from verity.app import create_app

    app = create_app(make_settings(rate_limit_per_minute=3), transport=sites.make_transport(), resolver=sites.resolver)
    with TestClient(app) as c:
        assert c.get("/health").json()["status"] == "ok"
        codes = [c.get("/find", params={"q": "x"}).status_code for _ in range(5)]
        assert codes[:3] == [200] * 3 and codes[3:] == [429, 429]
