"""Stable API error contract (spec 12.4). Never leak provider strings, secrets or stack traces."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from vbinge.logging import request_id_var


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, retryable: bool = False) -> None:
        self.code, self.message, self.status, self.retryable = code, message, status, retryable


def error_body(code: str, message: str, retryable: bool = False) -> dict[str, object]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id_var.get() or "",
            "retryable": retryable,
        }
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message, exc.retryable), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(error_body("VALIDATION_ERROR", "Request validation failed."), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            401: "UNAUTHENTICATED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
        }.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(error_body(code, "Request could not be completed."), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        import logging

        logging.getLogger("vbinge.api").exception("unhandled error")  # redacted by the log formatter
        return JSONResponse(error_body("INTERNAL_ERROR", "Internal error.", True), status_code=500)
