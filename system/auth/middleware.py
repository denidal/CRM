from __future__ import annotations

from urllib.parse import quote

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from data.config.db import SessionLocal
from system.auth.guards import COOKIE_NAME, user_from_token
from system.auth.rbac import can_create_customer, can_view_catalog, is_admin

PUBLIC_EXACT = {"/login", "/logout", "/register", "/health", "/favicon.ico", "/logo.png", "/api/auth/login"}
PUBLIC_PREFIXES = ("/static/",)
ADMIN_PREFIXES = (
    "/admin",
    "/btk",
    "/iss",
    "/finance",
    "/pops",
    "/radius",
    "/system",
    "/archive",
    "/api/btk",
    "/api/finance",
    "/api/pops",
    "/api/radius",
    "/api/iss",
)
CATALOG_PATHS = {"/catalog", "/finance/products"}


def _public(path: str) -> bool:
    if path in PUBLIC_EXACT:
        return True
    return any(path.startswith(prefix) for prefix in PUBLIC_PREFIXES)


def _wants_json(request: Request) -> bool:
    path = request.url.path
    if path.startswith("/api/"):
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        request.state.user = None
        if _public(path):
            return await call_next(request)

        token = request.cookies.get(COOKIE_NAME) or request.headers.get("x-auth-token")
        db = SessionLocal()
        try:
            user = user_from_token(db, token)
        finally:
            db.close()
        request.state.user = user
        if not user:
            if _wants_json(request):
                return JSONResponse({"detail": "Oturum gerekli"}, status_code=401)
            return RedirectResponse(f"/login?next={quote(path)}", status_code=303)

        if path in CATALOG_PATHS or path.startswith("/finance/catalog"):
            if path.startswith("/finance/catalog") or request.method != "GET":
                if not is_admin(user):
                    return _deny(request, "Katalog yönetimi yalnızca yönetici içindir.")
            elif not can_view_catalog(user):
                return _deny(request, "Katalog görünümü bu rol için kapalı.")
        elif any(path == prefix or path.startswith(prefix + "/") or path.startswith(prefix) for prefix in ADMIN_PREFIXES):
            if path.startswith("/finance/products"):
                if not can_view_catalog(user):
                    return _deny(request, "Katalog görünümü bu rol için kapalı.")
            elif not is_admin(user):
                return _deny(request, "Bu bölüm yalnızca yönetici içindir.")

        customer_create = path.startswith("/customers/new") or (
            path == "/api/customers" and request.method == "POST"
        )
        if customer_create and not can_create_customer(user):
            return _deny(request, "Müşteri oluşturma bu rol için kapalı.")
        return await call_next(request)


def _deny(request: Request, detail: str) -> Response:
    if _wants_json(request):
        return JSONResponse({"detail": detail}, status_code=403)
    return Response(detail, status_code=403, media_type="text/plain; charset=utf-8")
