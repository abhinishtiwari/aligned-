"""Accounts and sessions.

- Passwords: scrypt with a random salt.
- Session: random token in an HttpOnly, SameSite=Strict cookie. Only its SHA-256 is stored, and logout deletes it,
  so the token stops working on the server at once. JavaScript never sees it.
- Wrong-password limit: counted per email + network, only for wrong passwords (8, then a 15 minute pause), so one
  person cannot lock out everyone on a shared college WiFi.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time

import store
from errors import ApiError
from textutil import one_line

COOKIE = "al_session"
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+$")
MIN_PASSWORD, MAX_PASSWORD = 8, 200
FAIL_LIMIT, FAIL_WINDOW = 8, 15 * 60
_DUMMY = (b"\x00" * 16)
_fails: dict = {}
_hits: dict = {}
_lock = threading.Lock()


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- simple in-memory rate limits
def rate_limit(key, limit: int, window: int, message: str) -> None:
    if limit <= 0:
        return
    t = time.time()
    with _lock:
        if len(_hits) > 20000:
            for k in [k for k, v in _hits.items() if not v or t - v[-1] > 3600]:
                del _hits[k]
        hits = [x for x in _hits.get(key, []) if t - x < window]
        if len(hits) >= limit:
            _hits[key] = hits
            raise ApiError(429, message)
        hits.append(t)
        _hits[key] = hits


def _locked(key) -> bool:
    t = time.time()
    with _lock:
        recent = [x for x in _fails.get(key, []) if t - x < FAIL_WINDOW]
        _fails[key] = recent
        return len(recent) >= FAIL_LIMIT


def _fail(key) -> None:
    with _lock:
        _fails.setdefault(key, []).append(time.time())
        if len(_fails) > 20000:
            t = time.time()
            for k in [k for k, v in _fails.items() if not v or t - v[-1] > FAIL_WINDOW]:
                del _fails[k]


def reset_limits() -> None:  # tests
    with _lock:
        _fails.clear()
        _hits.clear()


# ---------------------------------------------------------------- validation
def _email(v) -> str:
    e = one_line(v, 254)
    if not EMAIL_RE.match(e):
        raise ApiError(400, "Please enter a valid email address.")
    return e


def _password(v) -> str:
    p = str(v or "")
    if len(p) < MIN_PASSWORD:
        raise ApiError(400, f"Password must be at least {MIN_PASSWORD} characters.")
    if len(p) > MAX_PASSWORD:
        raise ApiError(400, "Password is too long.")
    return p


def _name(v) -> str:
    n = one_line(v, 80)
    if len(n) < 2:
        raise ApiError(400, "Please enter your name.")
    return n


# ---------------------------------------------------------------- actions
def signup(body: dict, ip: str, settings) -> tuple:
    rate_limit(("signup", ip), settings.signups_per_hour, 3600, "Too many new accounts from this network. Please try again later.")
    name, email, password = _name(body.get("name")), _email(body.get("email")), _password(body.get("password"))
    role = one_line(body.get("role"), 120)
    salt = secrets.token_bytes(16)
    try:
        user = store.create_user(email, name, role, salt, hash_password(password, salt), check_limit=settings.free_checks_per_account)
    except ValueError:
        raise ApiError(409, "An account with this email already exists. Please log in.")
    return user, new_session(user["id"], settings.session_days)


def login(body: dict, ip: str, settings) -> tuple:
    email = one_line(body.get("email"), 254)
    password = str(body.get("password") or "")[:MAX_PASSWORD]
    key = (ip, email.lower())
    if _locked(key):
        raise ApiError(429, "Too many wrong passwords. Please wait 15 minutes and try again.")
    found = store.user_secret(email) if email and password else None
    ok = bool(found) and hmac.compare_digest(hash_password(password, found[1]), found[2])
    if not found:
        hash_password(password or "x", _DUMMY)  # same work either way, so timing does not reveal which emails exist
    if not ok:
        _fail(key)
        raise ApiError(401, "Wrong email or password.")
    with _lock:
        _fails.pop(key, None)
    store.purge_expired()
    return found[0], new_session(found[0]["id"], settings.session_days)


def new_session(user_id: int, days: int) -> tuple:
    token = secrets.token_urlsafe(32)
    exp = store.add_session(_token_hash(token), user_id, days)
    return token, exp


def user_from_cookie(cookie_header: str):
    token = read_cookie(cookie_header)
    if not token or not 20 <= len(token) <= 100:
        return None, ""
    return store.session_user(_token_hash(token)), token


def logout(token: str) -> None:
    if token:
        store.delete_session(_token_hash(token))


def change_password(user: dict, token: str, body: dict) -> None:
    found = store.user_secret(user["email"])
    if not found or not hmac.compare_digest(hash_password(str(body.get("current") or ""), found[1]), found[2]):
        raise ApiError(401, "Your current password is not right.")
    new = _password(body.get("password"))
    salt = secrets.token_bytes(16)
    store.set_password(user["id"], salt, hash_password(new, salt))
    store.delete_other_sessions(user["id"], _token_hash(token))  # other devices are logged out


def check_password(user: dict, password: str) -> bool:
    found = store.user_secret(user["email"])
    return bool(found) and hmac.compare_digest(hash_password(str(password or ""), found[1]), found[2])


def ensure_owner_account(email: str, password: str, name: str = "Owner") -> None:
    """Optional: creates an account from settings if it does not exist yet (never changes an existing one)."""
    if store.user_secret(email) is None and EMAIL_RE.match(email) and len(password) >= MIN_PASSWORD:
        salt = secrets.token_bytes(16)
        store.create_user(email, name, "", salt, hash_password(password, salt))


# ---------------------------------------------------------------- cookies
def read_cookie(header: str) -> str:
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v.strip()
    return ""


def session_cookie(token: str, expires: int, secure: bool) -> str:
    age = max(0, expires - int(time.time()))
    return (f"{COOKIE}={token}; Max-Age={age}; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if secure else ""))


def clear_cookie(secure: bool) -> str:
    return f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if secure else "")


PLANS = {
    "free": {"key": "free", "name": "Start", "price": 0, "credits": 1},
    "paid": {"key": "paid", "name": "Elevate", "price": 149, "credits": 3},
    "pro": {"key": "pro", "name": "Infinite", "price": 499, "credits": 15},
}


def user_plan(user: dict, settings) -> str:
    if not user:
        return "free"
    if user["email"].lower() in settings.owner_emails:
        return "pro"
    stored = str(user.get("plan") or "free").lower()
    until = int(user.get("proUntil") or 0)
    if stored == "pro" and until > time.time():
        return "pro"
    if stored == "paid" and (not until or until > time.time()):
        return "paid"
    if until > time.time():
        return "pro"
    return "free"


def plan_features(plan: str) -> dict:
    p = str(plan or "free").lower()
    paid = p in ("paid", "pro")
    pro = p == "pro"
    return {
        "dreamCv": paid,
        "dreamScore": paid,
        "issueDetails": paid,
        "keywordDetails": paid,
        "pdfExport": paid,
        "basicTemplates": paid,
        "docxExport": pro,
        "premiumTemplates": pro,
        "unlimitedRefresh": pro,
        "savedVersions": pro,
        "skillTests": pro,
        "projectGuides": pro,
        "interviewCoach": pro,
    }


def is_paid(user: dict, settings) -> bool:
    return user_plan(user, settings) in ("paid", "pro")


def is_pro(user: dict, settings) -> bool:
    return user_plan(user, settings) == "pro"
