import asyncio

import pytest

from app import snowchat
from app.schemas import ApiError

URL = "https://www.musinsa.com/products/3992824"


def test_exa_haiku_link(monkeypatch):
    calls = []
    async def request(path, payload):
        calls.append(path)
        if path == "/exa/contents/":
            assert payload["urls"] == [URL]
            return {"results": [{"url": URL, "title": "상품", "text": "상품 브랜드 39,000원"}]}
        assert payload["model"] == "claude-haiku-5-5"
        return {"content": [{"type": "text", "text": '{"name":"상품","brand":"브랜드","visible_price":"39,000원"}'}]}
    monkeypatch.setattr(snowchat, "request", request)
    result = asyncio.run(snowchat.analyze_snowchat_link(URL))
    assert (result.name, result.brand, result.price) == ("상품", "브랜드", 39000)
    assert calls == ["/exa/contents/", "/claude/v1/messages/"]


def test_no_page_no_llm_charge(monkeypatch):
    async def request(path, payload):
        assert path == "/exa/contents/"
        return {"results": []}
    monkeypatch.setattr(snowchat, "request", request)
    with pytest.raises(ApiError) as error:
        asyncio.run(snowchat.analyze_snowchat_link(URL))
    assert error.value.status == 502


def test_unverified_price_is_null(monkeypatch):
    async def request(path, payload):
        if path == "/exa/contents/":
            return {"results": [{"url": URL, "text": "상품 브랜드"}]}
        return {"content": [{"type": "text", "text": '{"name":"상품","brand":"브랜드","visible_price":"39,000원"}'}]}
    monkeypatch.setattr(snowchat, "request", request)
    assert asyncio.run(snowchat.analyze_snowchat_link(URL)).price is None


def test_wrong_product_rejected(monkeypatch):
    async def request(path, payload):
        assert path == "/exa/contents/"
        return {"results": [{"url": "https://www.musinsa.com/products/123", "text": "다른 상품"}]}
    monkeypatch.setattr(snowchat, "request", request)
    with pytest.raises(ApiError):
        asyncio.run(snowchat.analyze_snowchat_link(URL))
