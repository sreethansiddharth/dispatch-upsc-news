"""Accounts and sessions.

- Passwords are hashed with scrypt (salted) - never stored in plain text.
- A login creates a random session token; only its SHA-256 is stored in MongoDB, and the browser keeps the raw
  token in an HttpOnly, SameSite=Lax cookie (not readable by JavaScript). Sessions expire automatically.
- Repeated failed logins are throttled.
Environment: SESSION_DAYS (30), ALLOW_SIGNUP (1), SIGNUP_CODE (optional invite code), COOKIE_SECURE (auto on https).
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

import db

COOKIE = "dispatch_session"
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "30"))
ALLOW_SIGNUP = os.getenv("ALLOW_SIGNUP", "1") != "0"
SIGNUP_CODE = os.getenv("SIGNUP_CODE", "")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
router = APIRouter(prefix="/api/auth")


# ---------------- passwords ----------------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:  # noqa: BLE001
        return False


_DUMMY = hash_password("dispatch-dummy-password")  # compared against when the email is unknown (equalises timing)


# ---------------- throttling ----------------
_fails: dict[str, list[float]] = {}


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _throttled(key: str, limit: int) -> bool:
    recent = [t for t in _fails.get(key, []) if time.time() - t < 900]
    _fails[key] = recent
    return len(recent) >= limit


def _fail(*keys: str):
    for k in keys:
        _fails.setdefault(k, []).append(time.time())


# ---------------- sessions ----------------
def _secure(request: Request) -> bool:
    return (os.getenv("COOKIE_SECURE") == "1" or request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https")


def _start_session(request: Request, response: Response, user_id) -> None:
    token = secrets.token_urlsafe(32)
    t = db.now()
    db.database().sessions.insert_one({
        "_id": hashlib.sha256(token.encode()).hexdigest(), "user_id": user_id, "created_at": t,
        "expires_at": t + timedelta(days=SESSION_DAYS), "ip": _ip(request), "ua": request.headers.get("user-agent", "")[:200],
    })
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=_secure(request), path="/")


def user_from_request(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    d = db.database()
    s = d.sessions.find_one({"_id": hashlib.sha256(token.encode()).hexdigest()})
    if not s or s["expires_at"] <= db.now():
        return None
    return d.users.find_one({"_id": s["user_id"]})


def current_user(request: Request) -> dict:
    """FastAPI dependency: the signed-in user, or 401."""
    user = user_from_request(request)
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


def public(user: dict) -> dict:
    return {"id": str(user["_id"]), "email": user["email"], "name": user.get("name") or user["email"].split("@")[0]}


# ---------------- routes ----------------
class SignupIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)
    name: str = Field("", max_length=60)
    code: str = Field("", max_length=100)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


@router.get("/config")
def config():
    try:
        db.database()
        ok = True
    except db.DatabaseUnavailable:
        ok = False
    return {"signup": ALLOW_SIGNUP, "needs_code": bool(SIGNUP_CODE), "database": ok}


@router.post("/signup")
def signup(body: SignupIn, request: Request, response: Response):
    if not ALLOW_SIGNUP:
        raise HTTPException(403, "Sign-ups are closed.")
    if SIGNUP_CODE and not hmac.compare_digest(body.code.strip(), SIGNUP_CODE):
        raise HTTPException(403, "That invite code isn't right.")
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address.")
    if len(body.password) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    try:
        res = db.database().users.insert_one({
            "email": email, "name": body.name.strip(), "password": hash_password(body.password),
            "created_at": db.now(), "last_login": db.now(),
        })
    except db.DuplicateKeyError:
        raise HTTPException(409, "An account with that email already exists. Try signing in.") from None
    _start_session(request, response, res.inserted_id)
    db.log_activity(res.inserted_id, "signup", {"ip": _ip(request)})
    return {"user": {"id": str(res.inserted_id), "email": email, "name": body.name.strip() or email.split("@")[0]}}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    email = body.email.strip().lower()
    ip_key, acct_key = "ip|" + _ip(request), f"acct|{_ip(request)}|{email}"
    if _throttled(acct_key, 6) or _throttled(ip_key, 40):
        raise HTTPException(429, "Too many failed attempts. Please wait 15 minutes and try again.")
    d = db.database()
    user = d.users.find_one({"email": email})
    ok = verify_password(body.password, user["password"] if user else _DUMMY) and user is not None
    if not ok:
        _fail(acct_key, ip_key)
        if user:
            db.log_activity(user["_id"], "login_failed", {"ip": _ip(request)})
        raise HTTPException(401, "Wrong email or password.")
    _fails.pop(acct_key, None)
    d.users.update_one({"_id": user["_id"]}, {"$set": {"last_login": db.now()}})
    _start_session(request, response, user["_id"])
    db.log_activity(user["_id"], "login", {"ip": _ip(request)})
    return {"user": public(user)}


@router.post("/logout")
def logout(request: Request, response: Response):
    user = user_from_request(request)
    token = request.cookies.get(COOKIE)
    if token:
        db.database().sessions.delete_one({"_id": hashlib.sha256(token.encode()).hexdigest()})
    if user:
        db.log_activity(user["_id"], "logout")
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return {"user": public(user)}
