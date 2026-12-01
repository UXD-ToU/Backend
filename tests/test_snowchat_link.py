import asyncio
import json

import pytest

from app import snowchat
from app.schemas import ApiError

URL = "https://www.musinsa.com/products/3992824"
RECORD = {"name": "상품", "brand": "브랜드", "visible_price": "39,000원"}


def page(text="상품 브랜드 39,000원", url=URL):
    return {"results": [{"url": url, "title": "상품", "text": text}]}


def structured(record=RECORD):
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(record)}}]}


def test_exa_structured_link(monkeypatch):
    calls = []
    monkeypatch.delenv("SNOWCHAT_LINK_MODEL", raising=False)
    async def request(path, payload):
        calls.append(path)
        if path == "/exa/contents/":
            assert payload["urls"] == [URL]
            assert payload["extras"] == {"imageLinks": 5}
            return page()
        assert payload["model"] == "gpt-6.2-sol"
        assert payload["response_format"]["json_schema"]["strict"]
        return structured()
    monkeypatch.setattr(snowchat, "request", request)
    result = asyncio.run(snowchat.analyze_snowchat_link(URL))
    assert (result.name, result.brand, result.price) == ("상품", "브랜드", 39000)
    assert calls == ["/exa/contents/", "/chat/completions/"]


def test_invalid_json_falls_back_to_tool(monkeypatch):
    async def request(path, payload):
        if path == "/exa/contents/":
            return page()
        if path == "/chat/completions/":
            return {"choices": [{"message": {"content": "not JSON"}}]}
        assert payload["model"] == "claude-sonnet-5"
        return {"content": [{"type": "tool_use", "name": "return_product", "input": RECORD}]}
    monkeypatch.setattr(snowchat, "request", request)
    assert asyncio.run(snowchat.analyze_snowchat_link(URL)).price == 39000


@pytest.mark.parametrize("response", [{"results": []}, page(url="https://www.musinsa.com/products/123")])
def test_unmatched_page_no_llm(monkeypatch, response):
    async def request(path, payload):
        assert path == "/exa/contents/"
        return response
    monkeypatch.setattr(snowchat, "request", request)
    with pytest.raises(ApiError):
        asyncio.run(snowchat.analyze_snowchat_link(URL))


def test_unverified_price_partial_success(monkeypatch):
    async def request(path, payload):
        if path == "/exa/contents/":
            return page("상품 브랜드")
        if path == "/chat/completions/":
            return structured()
        return {"content": [{"type": "tool_use", "name": "return_product", "input": RECORD}]}
    monkeypatch.setattr(snowchat, "request", request)
    assert asyncio.run(snowchat.analyze_snowchat_link(URL)).price is None


def test_no_retry_on_quota_error(monkeypatch):
    calls = []
    async def request(path, payload):
        calls.append(path)
        if path == "/exa/contents/":
            return page()
        raise ApiError(503, "ANALYSIS_FAILED", "quota")
    monkeypatch.setattr(snowchat, "request", request)
    with pytest.raises(ApiError) as error:
        asyncio.run(snowchat.analyze_snowchat_link(URL))
    assert error.value.status == 503
    assert calls == ["/exa/contents/", "/chat/completions/"]


def test_link_returns_exa_image(monkeypatch):
    photo = "https://image.msscdn.net/images/goods_img/3992824/3992824_big.jpg"
    async def request(path, payload):
        if path == "/exa/contents/":
            response = page()
            response["results"][0]["image"] = photo
            return response
        return structured()
    monkeypatch.setattr(snowchat, "request", request)
    result = asyncio.run(snowchat.analyze_snowchat_link(URL))
    assert result.image_url == photo
    assert result.model_dump(by_alias=True)["imageUrl"] == photo


@pytest.mark.parametrize("candidate", [None, "javascript:alert(1)", "https://127.0.0.1/a.jpg",
                                       "https://user:pass@cdn.example.com/a.jpg",
                                       "https://cdn.example.com:8443/a.jpg", "http://cdn.example.com/a.jpg"])
def test_invalid_or_missing_image(candidate):
    assert snowchat.exa_product_image({"image": candidate}, URL) is None


def test_exa_images_filtered_and_deduplicated():
    prefix = "https://image.msscdn.net/images/goods_img/20240326/3992824/"
    first = prefix + "3992824_big.jpg"
    second = prefix + "3992824_2.jpg"
    row = {"image": first, "extras": {"imageLinks": [
        first, "https://image.msscdn.net/logo.png",
        "https://image.msscdn.net/images/goods_img/123/123_big.jpg",
        second, "https://127.0.0.1/3992824.jpg",
    ]}}
    assert snowchat.exa_product_images(row, URL) == [first, second]


def test_exa_images_max_five():
    prefix = "https://image.msscdn.net/images/goods_img/3992824/"
    photos = [prefix + f"3992824_{i}.jpg" for i in range(7)]
    assert snowchat.exa_product_images({"image": photos[0], "extras": {"imageLinks": photos[1:]}}, URL) == photos[:5]


def test_link_returns_multiple_images(monkeypatch):
    photos = ["https://image.msscdn.net/images/goods_img/3992824/3992824_big.jpg",
              "https://image.msscdn.net/images/goods_img/3992824/3992824_2.jpg"]
    async def request(path, payload):
        if path == "/exa/contents/":
            response = page()
            response["results"][0]["extras"] = {"imageLinks": photos}
            return response
        return structured()
    monkeypatch.setattr(snowchat, "request", request)
    result = asyncio.run(snowchat.analyze_snowchat_link(URL))
    assert result.model_dump(by_alias=True)["imageUrls"] == photos
    assert result.image_url == photos[0]
