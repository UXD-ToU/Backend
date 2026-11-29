import asyncio
import json
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import analysis, product_fetch
from app.main import MAX_IMAGE_BYTES, app
from app.schemas import AnalysisResult

SHOP = "https://shop.example/item"
PHOTO = "https://shop.example/images/perfume.jpg"


def page(*products):
    return '<script type="application/ld+json">' + json.dumps(list(products)) + "</script>"


def offer(price, availability="InStock"):
    return {"@type": "Offer", "price": price, "availability": availability, "priceCurrency": "KRW"}


def jpeg():
    output = BytesIO()
    Image.new("RGB", (32, 32), "white").save(output, "JPEG")
    return output.getvalue()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TOU_PRODUCT_HOSTS", "shop.example")
    with TestClient(app) as test_client:
        yield test_client


def outbound(monkeypatch, handler):
    # Limit the mock to the outbound client used by the analysis service.
    class OutboundClient(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(analysis, "httpx", SimpleNamespace(AsyncClient=OutboundClient))


def product_response(**data):
    return httpx.Response(200, text=page({"@type": "Product", **data}), headers={"Content-Type": "text/html"})


def test_health_and_disabled_docs(client):
    assert client.get("/health").json() == {"status": "ok"}
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_link_returns_lowest_price_regardless_of_stock(client, monkeypatch):
    outbound(monkeypatch, lambda _: product_response(
        name="향수", brand={"name": "브랜드"},
        offers=[offer(79000, "OutOfStock"), offer(109000), offer(129000)],
    ))
    result = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert result.status_code == 200
    assert result.json() == {"name": "향수", "brand": "브랜드", "price": 79000, "imageUrl": None}


@pytest.mark.parametrize("url", [None, "", "file:///etc/passwd", "http://127.0.0.1/", "https://other.example/", "https://shop.example:81/"])
def test_rejects_unsupported_urls(client, url):
    result = client.post("/api/v1/gifts/analyze", json={"url": url})
    assert result.status_code == 400
    assert result.json()["code"] == "INVALID_URL"


def test_malformed_json_and_multipart(client):
    endpoint = "/api/v1/gifts/analyze"
    result = client.post(endpoint, content=b"{", headers={"Content-Type": "application/json"})
    assert result.status_code == 400
    assert result.json()["code"] == "INVALID_REQUEST"
    result = client.post(endpoint, content=b"invalid", headers={"Content-Type": "multipart/form-data; boundary=abc"})
    assert result.status_code == 400
    assert result.json()["code"] == "INVALID_IMAGE"


@pytest.mark.parametrize("content,mime", [(b"broken", "image/jpeg"), (jpeg(), "image/png"), (b"x" * (MAX_IMAGE_BYTES + 1), "image/jpeg")])
def test_rejects_invalid_images(client, content, mime):
    result = client.post("/api/v1/gifts/analyze", files={"image": ("image", content, mime)})
    assert result.status_code == 400
    assert result.json()["code"] == "INVALID_IMAGE"


def test_rejects_multiple_images(client):
    payload = [("image", ("one.jpg", jpeg(), "image/jpeg")), ("image", ("two.jpg", jpeg(), "image/jpeg"))]
    result = client.post("/api/v1/gifts/analyze", files=payload)
    assert result.status_code == 400
    assert result.json()["code"] == "INVALID_IMAGE"


def test_photo_upload_uses_groq_and_returns_visible_lowest_price(client, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    def groq(request):
        assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        payload = json.loads(request.content)
        assert payload["model"] == "qwen/qwen3.8-27b"
        assert payload["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
            "name": "미스 디올", "brand": "디올", "visible_prices": ["₩99,000", "79,000원", "1000"],
        })}}]})

    with_groq_transport(monkeypatch, groq)
    response = client.post("/api/v1/gifts/analyze", files={"image": ("image.jpg", jpeg(), "image/jpeg")})
    assert response.status_code == 200
    assert response.json() == {"name": "미스 디올", "brand": "디올", "price": 79000, "imageUrl": None}


def with_groq_transport(monkeypatch, handler):
    from app import photo_analysis

    class GroqClient(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(photo_analysis, "httpx", SimpleNamespace(
        AsyncClient=GroqClient, TimeoutException=httpx.TimeoutException,
        HTTPStatusError=httpx.HTTPStatusError, RequestError=httpx.RequestError,
    ))


def test_photo_without_visible_price_leaves_it_empty(client, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    with_groq_transport(monkeypatch, lambda _: httpx.Response(
        200, json={"choices": [{"message": {"content": '{"name":"향수","visible_prices":[]}'}}]},
    ))
    response = client.post("/api/v1/gifts/analyze", files={"image": ("image.jpg", jpeg(), "image/jpeg")})
    assert response.status_code == 200
    assert response.json() == {"name": "향수", "brand": None, "price": None, "imageUrl": None}


@pytest.mark.parametrize("key,expected_status", [("", 503), ("test-key", 502)])
def test_photo_analysis_can_fail_cleanly(client, monkeypatch, key, expected_status):
    monkeypatch.setenv("GROQ_API_KEY", key)
    with_groq_transport(monkeypatch, lambda _: httpx.Response(429))
    response = client.post("/api/v1/gifts/analyze", files={"image": ("image.jpg", jpeg(), "image/jpeg")})
    assert response.status_code == expected_status
    assert response.json()["code"] == "ANALYSIS_FAILED"


def test_blocks_redirect_to_unapproved_host(client, monkeypatch):
    def handler(request):
        assert request.url.host == "shop.example"
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/"})

    outbound(monkeypatch, handler)
    result = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert result.status_code == 502
    assert result.json()["code"] == "PRODUCT_PAGE_UNAVAILABLE"


def test_upstream_failure(client, monkeypatch):
    outbound(monkeypatch, lambda _: httpx.Response(503))
    result = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert result.status_code == 502
    assert result.json()["code"] == "PRODUCT_PAGE_UNAVAILABLE"


def test_analysis_deadline(client, monkeypatch):
    async def slow(*_args):
        await asyncio.sleep(1)

    monkeypatch.setattr(analysis, "ANALYSIS_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(analysis, "analyze_link", slow)
    result = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert result.status_code == 504
    assert result.json()["code"] == "ANALYSIS_TIMEOUT"


def test_product_group_compares_aggregate_and_variant_prices():
    html = page({
        "@type": "ProductGroup", "name": "옵션 상품",
        "offers": {"@type": "AggregateOffer", "lowPrice": "26000", "priceCurrency": "KRW"},
        "hasVariant": [
            {"@type": "Product", "offers": offer(20000, None)},
            {"@type": "Product", "offers": offer(30000)},
        ],
    })
    assert product_fetch.parse_product_page(html, SHOP).price == 20000


def test_aggregate_offer_can_supply_price_without_stock():
    html = page({
        "@type": "Product", "name": "상품",
        "offers": {"@type": "AggregateOffer", "lowPrice": "69900", "highPrice": "133400", "priceCurrency": "KRW"},
    })
    assert product_fetch.parse_product_page(html, SHOP).price == 69900


def test_reads_nested_prices_from_the_selected_product_only():
    html = page(
        {
            "@type": "Product", "url": SHOP, "name": "대상 상품",
            "offers": {"@type": "AggregateOffer", "offers": [offer(69900, None), offer(79900)]},
        },
        {"@type": "Product", "url": SHOP + "/related", "offers": offer(1000)},
    )
    assert product_fetch.parse_product_page(html, SHOP).price == 69900


def test_ably_link_extracts_public_meta_without_guessing_price(client, monkeypatch):
    monkeypatch.setenv("TOU_PRODUCT_HOSTS", "mobile.a-bly.com")
    html = """
        <meta property="og:type" content="website">
        <meta property="og:title" content="톤업크림 - 에이블리">
        <meta property="og:image" content="https://imgb.a-bly.com/data/goods/cream.jpg">
    """
    outbound(monkeypatch, lambda _: httpx.Response(200, text=html, headers={"Content-Type": "text/html"}))
    response = client.post("/api/v1/gifts/analyze", json={"url": "https://mobile.a-bly.com/goods/65411962"})
    assert response.status_code == 200
    assert response.json() == {
        "name": "톤업크림", "brand": None, "price": None,
        "imageUrl": "https://imgb.a-bly.com/data/goods/cream.jpg",
    }


def test_link_compares_structured_and_meta_prices(client, monkeypatch):
    html = page({"@type": "Product", "name": "패딩", "image": "/product.jpg", "offers": offer(133400)}) + """
        <meta property="product:brand" content="디미트리블랙">
        <meta property="product:price:amount" content="69900">
        <meta property="product:price:currency" content="KRW">
        <meta property="og:image" content="/preview.jpg">
    """
    outbound(monkeypatch, lambda _: httpx.Response(200, text=html, headers={"Content-Type": "text/html"}))
    result = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert result.status_code == 200
    assert result.json() == {
        "name": "패딩", "brand": "디미트리블랙", "price": 69900,
        "imageUrl": "https://shop.example/product.jpg",
    }


def test_non_product_metadata_does_not_fill_product_fields():
    result = product_fetch.parse_product_page(
        '<meta property="og:title" content="쇼핑몰 홈"><meta property="og:image" content="/logo.jpg">', SHOP
    )
    assert result == AnalysisResult()


def test_link_uses_rendered_metadata_and_grounded_groq_prices(client, monkeypatch):
    from app import product_enrichment

    outbound(monkeypatch, lambda _: httpx.Response(403))
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    async def render(url, hosts):
        assert url == SHOP
        assert hosts == {"shop.example"}
        return (
            page({"@type": "Product", "name": "향수", "image": PHOTO}),
            "브랜드A 향수 99,000원 79,000원",
        )

    def groq_response(request):
        assert request.url.host == "api.groq.com"
        assert request.headers["authorization"] == "Bearer test-key"
        assert "79,000원" in request.content.decode()
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
            "name": "다른 상품",
            "brand": "브랜드A",
            "prices": ["99,000원", "79,000원", "9,000원", "1,000원"],
        })}}]})

    async_client = httpx.AsyncClient
    monkeypatch.setattr(product_fetch, "render_product", render)
    monkeypatch.setattr(product_enrichment, "httpx", SimpleNamespace(
        AsyncClient=lambda **kwargs: async_client(transport=httpx.MockTransport(groq_response), **kwargs),
        HTTPError=httpx.HTTPError,
    ))

    response = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert response.status_code == 200
    assert response.json() == {"name": "향수", "brand": "브랜드A", "price": 79000, "imageUrl": PHOTO}


def test_link_keeps_upstream_error_when_browser_also_fails(client, monkeypatch):
    outbound(monkeypatch, lambda _: httpx.Response(403))

    async def render(url, hosts):
        return None

    monkeypatch.setattr(product_fetch, "render_product", render)
    response = client.post("/api/v1/gifts/analyze", json={"url": SHOP})
    assert response.status_code == 502
    assert response.json()["code"] == "PRODUCT_PAGE_UNAVAILABLE"


def test_musinsa_checks_rendered_metadata_even_with_complete_static_result(client, monkeypatch):
    monkeypatch.setenv("TOU_PRODUCT_HOSTS", "www.musinsa.com")
    url = "https://www.musinsa.com/products/123?source=share"
    outbound(monkeypatch, lambda _: product_response(
        name="재킷", brand={"name": "브랜드"}, image=PHOTO, offers=offer(99000),
    ))

    async def render(product_url, hosts):
        assert product_url == url
        assert hosts == {"www.musinsa.com"}
        return """
            <meta property="og:url" content="https://www.musinsa.com/products/123">
            <meta property="og:title" content="렌더링 상품명">
            <meta property="og:price:amount" content="79000">
            <meta property="og:price:currency" content="KRW">
        """, "쿠폰 59,000원"

    async def reject_enrichment(*args):
        pytest.fail("Musinsa link prices must come from product metadata")

    monkeypatch.setattr(product_fetch, "render_product", render)
    monkeypatch.setattr(product_fetch, "enrich_with_groq", reject_enrichment)

    response = client.post("/api/v1/gifts/analyze", json={"url": url})
    assert response.status_code == 200
    assert response.json() == {"name": "렌더링 상품명", "brand": "브랜드", "price": 79000, "imageUrl": PHOTO}


def test_musinsa_only_uses_generic_open_graph_for_the_requested_product():
    html = """
        <meta property="og:url" content="https://www.musinsa.com/products/123">
        <meta property="og:title" content="재킷">
        <meta property="og:image" content="https://shop.example/jacket.jpg">
    """
    assert product_fetch.parse_product_page(html, "https://www.musinsa.com/products/123?source=share") == (
        AnalysisResult(name="재킷", image_url="https://shop.example/jacket.jpg")
    )
    assert product_fetch.parse_product_page(html, "https://www.musinsa.com/products/456") == AnalysisResult()
