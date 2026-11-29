import asyncio
from dataclasses import dataclass

import google.auth
from google.api_core import exceptions
from google.auth.exceptions import GoogleAuthError
from google.cloud import vision

from app.schemas import ApiError


@dataclass(frozen=True)
class ProductCandidate:
    url: str
    images: tuple[str, ...]


async def exact_image_candidates(data: bytes) -> list[ProductCandidate]:
    try:
        credentials, _ = await asyncio.to_thread(
            google.auth.default, scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        client = vision.ImageAnnotatorAsyncClient(credentials=credentials)
        try:
            request = vision.AnnotateImageRequest(
                image=vision.Image(content=data),
                features=[vision.Feature(type_=vision.Feature.Type.WEB_DETECTION)],
            )
            batch = await client.batch_annotate_images(requests=[request], retry=None, timeout=15)
        finally:
            await client.transport.close()
    except exceptions.DeadlineExceeded as exc:
        raise TimeoutError from exc
    except (exceptions.GoogleAPIError, GoogleAuthError) as exc:
        raise analysis_failed() from exc

    if not batch.responses:
        raise analysis_failed()
    response = batch.responses[0]
    if response.error.code == 4:
        raise TimeoutError
    if response.error.code:
        raise analysis_failed()

    candidates = []
    seen = set()
    for page in response.web_detection.pages_with_matching_images:
        exact_urls = tuple(image.url for image in page.full_matching_images if image.url)
        if page.url and exact_urls and page.url not in seen:
            seen.add(page.url)
            candidates.append(ProductCandidate(page.url, exact_urls))
    return candidates


def analysis_failed():
    return ApiError(502, "ANALYSIS_FAILED", "사진 분석에 실패했어요. 상품 정보를 직접 입력할 수 있어요.")
