import asyncio
import os

import httpx

from app.photo_analysis import analyze_photo
from app.product_fetch import analyze_link
from app.schemas import AnalysisResult, ApiError

ANALYSIS_TIMEOUT_SECONDS = 15


async def analyze(source: str | bytes) -> AnalysisResult:
    try:
        async with asyncio.timeout(ANALYSIS_TIMEOUT_SECONDS):
            if isinstance(source, bytes):
                return await analyze_photo(source)
            async with httpx.AsyncClient(
                follow_redirects=False,
                trust_env=os.getenv("TOU_USE_ENV_PROXY", "").strip().lower() == "true",
                timeout=ANALYSIS_TIMEOUT_SECONDS,
                headers={"Accept": "text/html,application/xhtml+xml", "Accept-Encoding": "identity"},
            ) as client:
                return await analyze_link(client, source)
    except TimeoutError as exc:
        raise ApiError(
            504, "ANALYSIS_TIMEOUT", "분석 시간이 초과됐어요. 상품 정보를 직접 입력할 수 있어요."
        ) from exc
