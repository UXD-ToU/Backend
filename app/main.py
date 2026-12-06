import asyncio
import json
import os
from io import BytesIO

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from PIL import Image
from python_multipart.exceptions import MultipartParseError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException

from app.analysis import analyze
from app.schemas import AnalysisResult, ApiError
from app.tournaments import router as tournaments_router
from app.community import router as community_router

MAX_IMAGE_BYTES = 3_000_000
MAX_IMAGE_PIXELS = 20_000_000
IMAGE_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(tournaments_router)
app.include_router(community_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv("TOU_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
        if origin.strip()
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(ApiError)
async def api_error_handler(_request: Request, error: ApiError):
    return JSONResponse(status_code=error.status, content={"code": error.code, "message": error.message})


@app.get("/health")
def health():
    return {"status": "ok"}


def invalid_image():
    return ApiError(400, "INVALID_IMAGE", "3MB 이하의 JPEG, PNG, WebP 사진 한 장을 첨부해 주세요.")


async def read_bounded(request: Request, limit: int, error: ApiError) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise error
        data.extend(chunk)
    return bytes(data)


def verify_image(data: bytes, image_format: str) -> None:
    try:
        with Image.open(BytesIO(data), formats=[image_format]) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise invalid_image()
            image.verify()
        with Image.open(BytesIO(data), formats=[image_format]) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise invalid_image() from exc


async def read_image(request: Request) -> bytes:
    # Bound the entire multipart body before the parser creates an upload file.
    body = await read_bounded(request, MAX_IMAGE_BYTES + 65_536, invalid_image())

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    bounded = Request(request.scope, receive)
    try:
        async with bounded.form(max_files=1, max_fields=0) as form:
            upload = form.get("image")
            if not isinstance(upload, UploadFile):
                raise invalid_image()
            image_format = IMAGE_FORMATS.get(upload.content_type or "")
            if image_format is None or not upload.size or upload.size > MAX_IMAGE_BYTES:
                raise invalid_image()
            data = await upload.read(MAX_IMAGE_BYTES + 1)
            if not data or len(data) > MAX_IMAGE_BYTES:
                raise invalid_image()
    except MultipartParseError as exc:
        raise invalid_image() from exc
    except HTTPException as exc:
        if exc.status_code != 400:
            raise
        raise invalid_image() from exc
    await asyncio.to_thread(verify_image, data, image_format)
    return data


@app.post("/api/v1/gifts/analyze", response_model=AnalysisResult)
async def analyze_gift(request: Request):
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    malformed = ApiError(400, "INVALID_REQUEST", "사진이나 상품 링크를 보내 주세요.")

    if media_type == "application/json":
        body = await read_bounded(request, 8192, malformed)
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise malformed from exc
        url = payload.get("url") if isinstance(payload, dict) else None
        if not isinstance(url, str) or not url.strip():
            raise ApiError(400, "INVALID_URL", "상품 링크를 다시 확인해 주세요.")
        return await analyze(url.strip())

    if media_type == "multipart/form-data":
        return await analyze(await read_image(request))

    raise malformed
