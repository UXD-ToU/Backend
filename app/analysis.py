import asyncio
import os

import httpx

from app.product_fetch import analyze_link, validate_url
from app.schemas import AnalysisResult, ApiError
from app.vision import analysis_failed, exact_image_candidates

ANALYSIS_TIMEOUT_SECONDS = 15


async def analyze(source: str | bytes) -> AnalysisResult:
    try:
        async with asyncio.timeout(ANALYSIS_TIMEOUT_SECONDS):
            async with httpx.AsyncClient(
                follow_redirects=False,
                trust_env=os.getenv("TOU_USE_ENV_PROXY", "").strip().lower() == "true",
                timeout=ANALYSIS_TIMEOUT_SECONDS,
                headers={"Accept": "text/html,application/xhtml+xml", "Accept-Encoding": "identity"},
            ) as client:
                if isinstance(source, str):
                    return await analyze_link(client, source)
                return await analyze_image(client, source)
    except TimeoutError as exc:
        raise ApiError(
            504, "ANALYSIS_TIMEOUT", "분석 시간이 초과됐어요. 상품 정보를 직접 입력할 수 있어요."
        ) from exc


async def analyze_image(client: httpx.AsyncClient, data: bytes) -> AnalysisResult:
    candidates = await exact_image_candidates(data)
    supported = []
    for candidate in candidates:
        try:
            validate_url(candidate.url)
        except ApiError:
            continue
        supported.append(candidate)
        if len(supported) == 3:
            break

    unavailable = 0
    for candidate in supported:
        try:
            result = await analyze_link(client, candidate.url, matching_images=candidate.images)
        except ApiError as exc:
            if exc.code != "PRODUCT_PAGE_UNAVAILABLE":
                raise
            unavailable += 1
            continue
        if result.name:
            return result

    if supported and unavailable == len(supported):
        raise analysis_failed()
    return AnalysisResult()
