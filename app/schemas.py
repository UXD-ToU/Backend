from pydantic import BaseModel


class AnalysisResult(BaseModel):
    name: str | None = None
    brand: str | None = None
    price: int | None = None


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
