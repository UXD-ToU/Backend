"""Optional Bright Data integration for approved public product URLs."""
import asyncio
import logging
import os
import re
from urllib.parse import urlsplit

import httpx

from app.product_page import parse_price, image_url
from app.schemas import AnalysisResult, ApiError

logger = logging.getLogger("uvicorn.error")
BASE = "https://api.brightdata.com/datasets/v3"
# Exact hosts and product paths only; do not send arbitrary URLs to a paid API.
SHOPS = (
    ({"www.coupang.com", "coupang.com"}, r"/vp/products/\d+/?", "COUPANG", "gd_mcsxmfqptpufr191p"),
    ({"smartstore.naver.com", "brand.naver.com"}, r"/[^/]+/products/\d+/?", "NAVER", "gd_m9qqjxxr1hab7okefj"),
    ({"www.musinsa.com"}, r"/products/\d+/?", "MUSINSA", ""),
    ({"mobile.a-bly.com", "m.a-bly.com"}, r"/goods/\d+/?", "ABLY", ""),
    ({"zigzag.kr", "www.zigzag.kr"}, r"/(?:catalog/products|products)/\d+/?", "ZIGZAG", ""),
)


def dataset_for(url: str) -> str | None:
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or p.username is not None or p.password is not None
                or p.port not in (None, 443)
                or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url)):
            return None
        for hosts, pattern, shop, default in SHOPS:
            if p.hostname in hosts and re.fullmatch(pattern, p.path):
                value = os.getenv(f"BRIGHT_DATA_{shop}_DATASET_ID", default).strip()
                return value if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value) else None
    except ValueError:
        pass
    return None


def normalize(record: dict, url: str) -> AnalysisResult:
    def first_text(*keys):
        for key in keys:
            value = record.get(key)
            if isinstance(value, dict):
                value = value.get("name")
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    currency = first_text("currency", "price_currency")
    price = None
    if currency is None or currency.upper() in ("KRW", "₩", "원"):
        for key in ("final_price", "current_price", "sale_price", "price", "initial_price", "original_price"):
            raw = record.get(key)
            if isinstance(raw, str):
                raw = re.sub(r"^(?:₩|KRW)\s*|\s*(?:원|KRW)$", "", raw.strip()).replace(",", "")
            price = parse_price(raw)
            if price is not None:
                break
    images = [record.get(k) for k in ("image_url", "imageUrl", "main_image", "image", "images", "image_urls")]
    photo = None
    for value in images:
        for candidate in value if isinstance(value, list) else [value]:
            if isinstance(candidate, str) and candidate.startswith(("https://", "http://")):
                photo = image_url(candidate, url)
                if photo:
                    break
        if photo:
            break
    return AnalysisResult(name=first_text("title", "name", "product_name"), brand=first_text("brand", "brand_name"), price=price, image_url=photo)


async def collect(client: httpx.AsyncClient, url: str, dataset: str, key: str) -> AnalysisResult | None:
    headers = {"Authorization": f"Bearer {key}"}
    try:
        response = await client.post(BASE + "/trigger", params={"dataset_id": dataset, "format": "json"},
                                     headers=headers, json=[{"url": url}])
        response.raise_for_status()
        payload = response.json()
        snapshot = payload.get("snapshot_id") if isinstance(payload, dict) else None
        if not isinstance(snapshot, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", snapshot):
            return None
        while True:
            response = await client.get(BASE + "/progress/" + snapshot, headers=headers)
            response.raise_for_status()
            status = response.json().get("status")
            if status == "ready":
                break
            if status not in ("starting", "running"):
                return None
            await asyncio.sleep(1)
        response = await client.get(BASE + "/snapshot/" + snapshot, params={"format": "json"}, headers=headers)
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("error"):
            return None
        result = normalize(rows[0], url)
        return result if result.name else None
    except httpx.HTTPStatusError as exc:
        logger.warning("Bright Data request failed: HTTP %s", exc.response.status_code)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        logger.warning("Bright Data request failed")
    return None


async def analyze_bright_data(url: str, dataset: str) -> AnalysisResult:
    key = os.getenv("BRIGHT_DATA_API_KEY", "").strip()
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
        result = await collect(client, url, dataset, key)
    if result is None:
        raise ApiError(502, "PRODUCT_PAGE_UNAVAILABLE", "상품 정보를 불러오지 못했어요. 직접 입력할 수 있어요.")
    return result
