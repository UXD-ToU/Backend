import asyncio
import logging
import os
from ipaddress import ip_address
from urllib.parse import urljoin, urlsplit

import httpx

from app.product_page import parse_product_page
from app.schemas import AnalysisResult, ApiError

logger = logging.getLogger("uvicorn.error")

MAX_HTML_BYTES = 2_000_000
REDIRECTS = {301, 302, 303, 307, 308}


def allowed_hosts() -> set[str]:
    return {host.strip().lower() for host in os.getenv("TOU_PRODUCT_HOSTS", "").split(",") if host.strip()}


def is_hostname(host: str | None) -> bool:
    if not host or "." not in host or host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        ip_address(host)
    except ValueError:
        return True
    return False


def validate_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        valid = (
            not any(c.isspace() or ord(c) < 32 or c == "\\" for c in url)
            and parts.scheme in {"http", "https"}
            and is_hostname(parts.hostname)
            and parts.hostname in allowed_hosts()
            and httpx.URL(url).host == parts.hostname
            and parts.username is None and parts.password is None
            and parts.port in {None, 443 if parts.scheme == "https" else 80}
        )
    except (ValueError, httpx.InvalidURL):
        valid = False
    if not valid:
        raise ApiError(400, "INVALID_URL", "지원하는 쇼핑몰의 상품 링크를 입력해 주세요.")


def unavailable(url: str, reason: str):
    logger.warning("Product page fetch failed: host=%s reason=%s", urlsplit(url).hostname, reason)
    return ApiError(502, "PRODUCT_PAGE_UNAVAILABLE", "상품 정보를 불러오지 못했어요. 직접 입력할 수 있어요.")


async def analyze_link(
    client: httpx.AsyncClient, url: str, *, matching_images: tuple[str, ...] | None = None
) -> AnalysisResult:
    validate_url(url)
    try:
        for _ in range(4):
            async with client.stream("GET", url) as response:
                if response.status_code in REDIRECTS:
                    location = response.headers.get("location")
                    if not location:
                        raise unavailable(url, "redirect without Location")
                    previous_url = url
                    url = urljoin(url, location)
                    try:
                        validate_url(url)
                    except ApiError as exc:
                        raise unavailable(previous_url, "redirect target rejected") from exc
                    continue

                if not response.is_success:
                    raise unavailable(url, f"upstream HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if content_type not in {"text/html", "application/xhtml+xml"}:
                    raise unavailable(url, "response is not HTML")
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > MAX_HTML_BYTES:
                        raise unavailable(url, "HTML exceeds size limit")
                    body.extend(chunk)
                html = body.decode(response.encoding or "utf-8", errors="replace")
                return await asyncio.to_thread(parse_product_page, html, url, matching_images=matching_images)
    except httpx.TimeoutException as exc:
        raise TimeoutError from exc
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise unavailable(url, type(exc).__name__) from exc
    raise unavailable(url, "redirect limit exceeded")
