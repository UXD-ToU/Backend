import asyncio
import httpx
from app.bright_data import dataset_for, normalize, collect, collector_for, normalize_url, collect_custom

def test_supported_product_url(monkeypatch):
    monkeypatch.delenv("BRIGHT_DATA_COUPANG_DATASET_ID", raising=False)
    assert dataset_for("https://www.coupang.com/vp/products/123") == "gd_mcsxmfqptpufr191p"
    assert dataset_for("https://www.coupang.com/np/search?q=test") is None
    assert dataset_for("https://www.coupang.com.evil.example/vp/products/123") is None

def test_normalize():
    result = normalize({"title":"선물","brand":"브랜드","final_price":"₩12,000","initial_price":"₩15,000"}, "https://www.coupang.com/vp/products/123")
    assert (result.name, result.brand, result.price) == ("선물", "브랜드", 12000)
    assert normalize({"price":10,"currency":"USD"}, "https://example.com").price is None

def test_collect():
    def handler(request):
        assert request.headers["authorization"] == "Bearer test"
        if request.url.path.endswith("/scrape"):
            return httpx.Response(200,json={"snapshot_id":"s_test"})
        if "/progress/" in request.url.path:
            return httpx.Response(200,json={"status":"ready"})
        return httpx.Response(200,json=[{"title":"상품","final_price":1000}])
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await collect(client,"https://www.coupang.com/vp/products/123","gd_test","test")
    assert asyncio.run(run()).price == 1000


def test_custom_route_and_tracking(monkeypatch):
    monkeypatch.setenv("BRIGHT_DATA_ABLY_COLLECTOR_ID", "c_test")
    assert collector_for("https://applink.a-bly.com/apwpgzb") == "c_test"
    assert normalize_url("https://mobile.a-bly.com/goods/47514074?ad=abc") == "https://mobile.a-bly.com/goods/47514074"
    assert normalize_url("https://www.coupang.com/vp/products/123?itemId=9&sourceType=ad").endswith("?itemId=9")

def test_custom_collect():
    def handler(request):
        if request.url.path.endswith("/trigger"):
            return httpx.Response(200, json={"collection_id":"j_test"})
        assert request.url.params["id"] == "j_test"
        return httpx.Response(200, json=[{"name":"상품","price":1200,"image_url":"https://example.com/a.jpg"}])
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await collect_custom(client,"https://www.musinsa.com/products/123","c_test","test")
    assert asyncio.run(run()).price == 1200

def test_sync_result():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200,json=[{"name":"상품","price":500}]))) as client:
            return await collect(client,"https://www.coupang.com/vp/products/123","gd_test","test")
    assert asyncio.run(run()).price == 500
