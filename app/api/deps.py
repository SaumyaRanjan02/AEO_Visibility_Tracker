from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuditLog, Tenant, User
from app.security.auth import read_session_token

SESSION_COOKIE = "aeo_session"
CSRF_COOKIE = "aeo_csrf"
SAFE = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Ctx:
    """Authenticated request context. `tenant_id` is the ONLY tenant scope routes may use."""
    user: User
    tenant: Tenant
    db: Session

    @property
    def tenant_id(self) -> int:
        return self.tenant.id

    def audit(self, action: str, detail: str = "") -> None:
        self.db.add(AuditLog(tenant_id=self.tenant_id, user_id=self.user.id, action=action, detail=detail[:300]))


def get_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    token = request.cookies.get(SESSION_COOKIE)
    data = read_session_token(token) if token else None
    if not data:
        raise HTTPException(401, "Not authenticated")
    user = db.get(User, int(data["sub"]))
    if not user or user.tenant_id != data["tid"] or user.session_version != data["sv"]:
        raise HTTPException(401, "Session expired")
    if request.method not in SAFE:
        cookie, header = request.cookies.get(CSRF_COOKIE, ""), request.headers.get("x-csrf-token", "")
        if not cookie or not hmac.compare_digest(cookie, header):
            raise HTTPException(403, "CSRF check failed")
    tenant = db.get(Tenant, user.tenant_id)
    return Ctx(user=user, tenant=tenant, db=db)


def require_admin(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    if ctx.user.role not in ("owner", "admin"):
        raise HTTPException(403, "Admin role required")
    return ctx
