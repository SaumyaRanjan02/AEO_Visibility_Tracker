from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CSRF_COOKIE, SESSION_COOKIE, Ctx, get_ctx, require_admin
from app.api.schemas import LoginIn, RegisterIn, UserIn
from app.config import get_settings
from app.db import get_db
from app.models import Tenant, User, utcnow
from app.security.auth import (hash_password, limiter, make_session_token, new_csrf_token,
                               validate_password_strength, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])
MAX_FAILS, LOCK_MIN = 8, 15


def _set_cookies(resp: Response, user: User) -> None:
    s = get_settings()
    common = dict(secure=s.cookie_secure, samesite="lax", path="/", max_age=s.session_hours * 3600)
    resp.set_cookie(SESSION_COOKIE, make_session_token(user.id, user.tenant_id, user.session_version),
                    httponly=True, **common)
    resp.set_cookie(CSRF_COOKIE, new_csrf_token(), httponly=False, **common)


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    if not get_settings().allow_registration:
        raise HTTPException(403, "Registration is disabled")
    if not limiter.check("reg:" + _ip(request), 10, 3600):
        raise HTTPException(429, "Too many attempts")
    err = validate_password_strength(body.password)
    if err:
        raise HTTPException(422, err)
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    tenant = Tenant(name=body.company_name.strip(), brand_name=body.brand_name.strip(),
                    brand_aliases=[], competitors=[], platforms=[])
    db.add(tenant)
    db.flush()
    user = User(tenant_id=tenant.id, email=email, password_hash=hash_password(body.password), role="owner")
    db.add(user)
    db.commit()
    _set_cookies(response, user)
    return {"email": user.email, "role": user.role, "tenant": tenant.name}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = body.email.lower()
    if not limiter.check("login:%s:%s" % (_ip(request), email), 10, 300):
        raise HTTPException(429, "Too many attempts, try again later")
    user = db.scalar(select(User).where(User.email == email))
    now = utcnow()
    if user and user.locked_until and user.locked_until > now:
        raise HTTPException(429, "Account temporarily locked, try again later")
    ok = verify_password(body.password, user.password_hash if user else None)
    if not user or not ok:
        if user:
            user.failed_logins += 1
            if user.failed_logins >= MAX_FAILS:
                user.locked_until, user.failed_logins = now + dt.timedelta(minutes=LOCK_MIN), 0
            db.commit()
        raise HTTPException(401, "Invalid email or password")
    user.failed_logins, user.locked_until = 0, None
    db.commit()
    _set_cookies(response, user)
    return {"email": user.email, "role": user.role}


@router.post("/logout")
def logout(response: Response, ctx: Ctx = Depends(get_ctx)):
    ctx.user.session_version += 1  # revokes every session of this user
    ctx.db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(ctx: Ctx = Depends(get_ctx)):
    return {"email": ctx.user.email, "role": ctx.user.role, "tenant": ctx.tenant.name,
            "brand_name": ctx.tenant.brand_name}


@router.post("/users", status_code=201)
def add_user(body: UserIn, ctx: Ctx = Depends(require_admin)):
    err = validate_password_strength(body.password)
    if err:
        raise HTTPException(422, err)
    if ctx.db.scalar(select(User.id).where(User.email == body.email.lower())):
        raise HTTPException(409, "Email already in use")
    ctx.db.add(User(tenant_id=ctx.tenant_id, email=body.email.lower(),
                    password_hash=hash_password(body.password), role=body.role))
    ctx.audit("user.add", body.email)
    ctx.db.commit()
    return {"ok": True}
