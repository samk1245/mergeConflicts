from conftest import ALL_NIMBUS, u


def inspect(client, url, **kw):
    r = client.get("/inspect", params={"url": url, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def open_slice(client, sid):
    r = client.get("/open", params={"slice_id": sid})
    assert r.status_code == 200, r.text
    return r.json()


def test_nested_headings_and_boilerplate(client):
    body = inspect(client, u("nimbus.example.com", "/docs/specs"))
    paths = {tuple(s["heading_path"]) for s in body["slices"]}
    assert ("Nimbus Router X2 Specifications", "Hardware", "Memory") in paths
    assert ("Nimbus Router X2 Specifications", "Hardware", "Ports") in paths
    joined = " ".join(open_slice(client, s["slice_id"])["content"] for s in body["slices"])
    assert "Copyright" not in joined and "Login" not in joined  # nav/footer stripped
    ports = next(s for s in body["slices"] if s["heading"] == "Ports")
    c = open_slice(client, ports["slice_id"])
    assert c["content_type"] == "list" and "- 4 x 10 GbE" in c["content"] and "  - Console port" in c["content"]


def test_table_keeps_headers_with_rows_and_lead(client):
    body = inspect(client, u("nimbus.example.com", "/docs/specs"))
    t = next(s for s in body["slices"] if s["content_type"] == "table")
    o = open_slice(client, t["slice_id"])
    assert o["data"]["headers"] == ["Model", "Memory", "Price"]
    assert o["data"]["rows"][1] == ["X2", "128 GB", "$199"]
    assert o["content"].startswith("The following models are available:")
    assert "| Model | Memory | Price |" in o["content"]


def test_large_table_chunked_with_header_in_every_chunk(client):
    body = inspect(client, u("data.example.com", "/big-table"))
    tables = [s for s in body["slices"] if s["content_type"] == "table"]
    assert len(tables) == 5  # 120 rows / 25
    rows_seen = 0
    for s in tables:
        o = open_slice(client, s["slice_id"])
        assert o["data"]["headers"] == ["Build", "Throughput", "Latency"]
        assert "| Build | Throughput | Latency |" in o["content"]
        assert o["data"]["total_rows"] == 120
        rows_seen += len(o["data"]["rows"])
    assert rows_seen == 120
    last = open_slice(client, tables[-1]["slice_id"])
    assert last["data"]["rows"][-1] == ["build-120", "1020 Mbps", "4 ms"]


def test_dates_distinguished_and_not_fabricated(client):
    d = inspect(client, u("nimbus.example.com", "/docs/specs"))["dates"]
    assert d["published"] == "2023-01-10" and d["modified"] == "2025-02-01"
    assert d["sources"]["published"].startswith("meta:") and d["retrieved"]
    blog = inspect(client, u("oldblog.example.net", "/nimbus-review"))["dates"]
    assert blog["published"] == "2021-03-04" and blog["sources"]["published"] == "page-text-label"
    nd = inspect(client, u("nodate.example.com", "/page"))
    assert nd["dates"]["published"] is None and nd["dates"]["modified"] is None
    assert nd["staleness"]["date_unknown"] is True


def test_open_returns_exact_slice_with_provenance(client):
    body = inspect(client, u("nimbus.example.com", "/docs/specs"))
    mem = next(s for s in body["slices"] if s["heading"] == "Memory")
    o = open_slice(client, mem["slice_id"])
    assert o["content"] == "Maximum memory capacity is 128 GB of DDR5 as of 2025."
    assert o["url"] == o["final_url"] == "https://nimbus.example.com/docs/specs"
    assert o["page_title"].startswith("Nimbus Router X2")
    assert o["heading_path"][-1] == "Memory" and o["dates"]["applies_to"] == ["2025"]
    assert o["dates"]["modified"] == "2025-02-01" and o["retrieved_at"]
    assert o["provenance"]["page_content_hash"] and o["provenance"]["status_code"] == 200
    assert "Warranty" not in o["content"]  # nothing unrelated


def test_slice_ids_are_stable_across_refetch(client):
    a = inspect(client, u("nimbus.example.com", "/docs/specs"))
    b = inspect(client, u("nimbus.example.com", "/docs/specs"), force_refresh="true")
    assert [s["slice_id"] for s in a["slices"]] == [s["slice_id"] for s in b["slices"]]
    assert b["from_cache"] is False


def test_unknown_slice_is_404(client):
    r = client.get("/open", params={"slice_id": "doesnotexist-000-abcdef"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "slice_not_found"
    assert client.get("/open", params={"slice_id": "bad id!"}).status_code == 422


def test_js_page_falls_back_to_structured_data(client):
    body = inspect(client, u("app.example.com", "/spa"))
    assert body["render"]["used"] is False and body["render"].get("suspected_js_page") is True
    kinds = {s["content_type"] for s in body["slices"]}
    assert kinds == {"structured_data"}
    text = " ".join(open_slice(client, s["slice_id"])["content"] for s in body["slices"])
    assert "199" in text and "two year warranty" in text


def test_query_ranks_slices(client):
    body = inspect(client, u("nimbus.example.com", "/docs/specs"), q="warranty period months")
    top = open_slice(client, body["top_slice_ids"][0])
    assert "24 months" in top["content"]


def test_broken_and_slow_urls(client):
    r = client.get("/inspect", params={"url": u("nodate.example.com", "/nope")})
    assert r.status_code == 404
    r = client.get("/inspect", params={"url": u("slow.example.com", "/")})
    assert r.status_code == 504 and r.json()["error"]["code"] == "timeout"


def test_retries_transient_errors():
    from fastapi.testclient import TestClient
    import sites
    from conftest import make_settings
    from verity.app import create_app

    # first two attempts return 503, third succeeds -> needs retries >= 2
    app = create_app(make_settings(retries=2), transport=sites.make_transport(), resolver=sites.resolver)
    with TestClient(app) as c:
        r = c.get("/inspect", params={"url": u("flaky.example.com", "/")})
        assert r.status_code == 200 and r.json()["title"] == "Flaky"
    app2 = create_app(make_settings(retries=0), transport=sites.make_transport(), resolver=sites.resolver)
    with TestClient(app2) as c:
        r = c.get("/inspect", params={"url": u("flaky.example.com", "/")})
        assert r.status_code == 502 and r.json()["error"]["upstream_status"] == 503


def test_open_cache_survives(client):
    body = inspect(client, u("nimbus.example.com", "/docs/specs"))
    again = inspect(client, u("nimbus.example.com", "/docs/specs"))
    assert again["from_cache"] is True
    assert body["slices"][0]["slice_id"] == again["slices"][0]["slice_id"]
