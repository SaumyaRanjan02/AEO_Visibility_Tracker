from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import worker
from app.api import routes_auth, routes_data
from app.config import get_settings
from app.db import init_db

WEB = Path(__file__).parent / "web"
templates = Jinja2Templates(directory=str(WEB / "templates"))
log = logging.getLogger("aeo")

CSP = ("default-src 'self'; script-src 'self' https://cdnjs.cloudflare.com; "
       "style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'self'; form-action 'self'")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()  # fails fast on insecure production config
    init_db()
    stop = threading.Event()
    t = None
    if s.run_worker:
        t = threading.Thread(target=worker.loop, args=(stop,), daemon=True, name="aeo-worker")
        t.start()
    yield
    stop.set()


def create_app() -> FastAPI:
    app = FastAPI(title="AEO Visibility Tracker", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.include_router(routes_auth.router)
    app.include_router(routes_data.router)
    app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        if get_settings().cookie_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    def page(name: str):
        def h(request: Request) -> HTMLResponse:
            return templates.TemplateResponse(request, name, {"page": name})
        return h

    for path, tpl in [("/", "dashboard.html"), ("/login", "login.html"), ("/settings", "settings.html"),
                      ("/prompts", "prompts.html"), ("/runs", "runs.html")]:
        app.add_api_route(path, page(tpl), methods=["GET"], response_class=HTMLResponse,
                          include_in_schema=False)
    return app


app = create_app()
