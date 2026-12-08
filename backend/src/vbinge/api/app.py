from __future__ import annotations

import uuid

from fastapi import FastAPI, Request, Response

from vbinge.api.errors import install_error_handlers
from vbinge.api.routes_admin import router as admin_router
from vbinge.api.routes_feedback import router as feedback_router
from vbinge.api.routes_profile import router as profile_router
from vbinge.api.routes_taste import router as taste_router
from vbinge.api.routes_titles import router as titles_router
from vbinge.logging import request_id_var


def create_app() -> FastAPI:
    app = FastAPI(title="VBinge API", version="0.1.0", openapi_url="/api/v1/openapi.json")

    install_error_handlers(app)
    app.include_router(profile_router)
    app.include_router(titles_router)
    app.include_router(feedback_router)
    app.include_router(admin_router)
    app.include_router(taste_router)

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("x-request-id") or f"req_{uuid.uuid4().hex}"
        token = request_id_var.set(rid)
        try:
            response: Response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers["x-request-id"] = rid
        return response

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
