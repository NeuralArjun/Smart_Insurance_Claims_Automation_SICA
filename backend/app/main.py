"""Application entry point: API plus the built web app."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from . import jobs
from .api import admin, auth, claims, oversight
from .config import DEMO_MODE, DEMO_REMOTE, FRONTEND_DIST, JOB_WORKER, MAX_UPLOAD_BYTES
from .db import init_db
from .services import DomainError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    from .seed import seed

    seed(with_demo_data=DEMO_MODE)
    if JOB_WORKER:
        jobs.recover()
        jobs.start_worker()
    yield
    jobs.stop_worker()


app = FastAPI(title="Insurance Claims Automation", version="1.0.0", lifespan=lifespan)
for module in (admin, auth, claims, oversight):
    app.include_router(module.router)


@app.exception_handler(DomainError)
async def domain_error(_: Request, error: DomainError):
    return JSONResponse({"detail": str(error)}, status_code=error.status)


_LOCAL = {"127.0.0.1", "::1", "testclient"}


@app.middleware("http")
async def guard(request: Request, call_next):
    """Refuse remote demo access, and unsigned or oversized uploads before the body is read."""
    if DEMO_MODE and not DEMO_REMOTE and request.client and request.client.host not in _LOCAL:
        return JSONResponse({"detail": "Demo mode only accepts connections from this computer"}, status_code=403)
    if request.method == "POST" and request.url.path.endswith("/files"):
        if not request.headers.get("authorization"):
            return JSONResponse({"detail": "Sign in first"}, status_code=401)
        length = request.headers.get("content-length", "")
        if not length.isdigit() or int(length) > MAX_UPLOAD_BYTES:
            return JSONResponse({"detail": "Upload is too large. Add fewer files at a time"}, status_code=413)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith(("/docs", "/redoc", "/openapi")):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'")
    return response


@app.get("/{path:path}", include_in_schema=False)
def web_app(path: str):
    if path.startswith("api/"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    root = FRONTEND_DIST.resolve()
    target = (root / path).resolve()
    if path and target.is_file() and target.is_relative_to(root):
        return FileResponse(target)
    index = root / "index.html"
    if index.is_file():
        return FileResponse(index)
    return JSONResponse({"detail": "Web app not built. Run: npm run build (in frontend)"}, status_code=404)
