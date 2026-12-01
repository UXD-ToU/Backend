import asyncio
import os

import httpx

from app.photo_analysis import analyze_photo
from app.snowchat import configured, analyze_snowchat_link, analyze_snowchat_photo
from app.bright_data import dataset_for, collector_for, analyze_bright_data
from app.product_fetch import validate_url
from app.product_fetch import analyze_link
from app.schemas import AnalysisResult, ApiError

ANALYSIS_TIMEOUT_SECONDS = 15
BRIGHT_DATA_TIMEOUT_SECONDS = 65


async def analyze(source: str | bytes) -> AnalysisResult:
    if configured():
        try:
            if isinstance(source, bytes):
                async with asyncio.timeout(35):
                    return await analyze_snowchat_photo(source)
            validate_url(source)
            async with asyncio.timeout(65):
                return await analyze_snowchat_link(source)
        except TimeoutError as exc:
            raise ApiError(504, "ANALYSIS_TIMEOUT", "분석 시간이 초과됐어요. 상품 정보를 직접 입력할 수 있어요.") from exc
    enabled = isinstance(source, str) and bool(os.getenv('BRIGHT_DATA_API_KEY', '').strip())
    collector = collector_for(source) if enabled else None
    dataset = dataset_for(source) if enabled and not collector else None
    try:
        async with asyncio.timeout(BRIGHT_DATA_TIMEOUT_SECONDS if collector or dataset else ANALYSIS_TIMEOUT_SECONDS):
            if (collector or dataset) and isinstance(source, str):
                validate_url(source)
                return await analyze_bright_data(source, collector or dataset, custom=bool(collector))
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
