from pydantic import BaseModel, Field


class AnalysisResult(BaseModel):
    name: str | None = None
    brand: str | None = None
    price: int | None = None
    image_url: str | None = Field(default=None, serialization_alias="imageUrl")
    image_urls: list[str] = Field(default_factory=list, serialization_alias="imageUrls", max_length=5)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
