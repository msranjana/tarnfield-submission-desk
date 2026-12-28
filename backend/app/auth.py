"""Demo accounts, one per person. Every permission is checked here, on the server."""
import hmac

from fastapi import Depends, HTTPException, Request, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import config

COOKIE = "tarnfield_session"
MAX_AGE = 7 * 24 * 3600
_signer = URLSafeTimedSerializer(config.SESSION_SECRET, salt="session")

# Quoting authority is the highest total insured value (TIV) a person may quote.
PERSONAS = {p["id"]: {**p, "email": p["name"].lower().replace(" ", ".") + "@tarnfield.example"} for p in [
    {"id": "priya", "name": "Priya Nair", "role": "assistant", "title": "Underwriting assistant", "authority": 0},
    {"id": "tom", "name": "Tom Becker", "role": "assistant", "title": "Underwriting assistant", "authority": 0},
    {"id": "elena", "name": "Elena Ruiz", "role": "underwriter", "title": "Underwriter", "authority": 25_000_000},
    {"id": "marcus", "name": "Marcus Webb", "role": "underwriter", "title": "Underwriter", "authority": 10_000_000},
    {"id": "grace", "name": "Grace Lindholm", "role": "senior", "title": "Senior underwriter", "authority": 75_000_000},
    {"id": "aisha", "name": "Aisha Cole", "role": "compliance", "title": "Compliance", "authority": 0},
]}


def sign_in(email: str, password: str) -> dict | None:
    person = next((p for p in PERSONAS.values() if p["email"] == email.strip().lower()), None)
    return person if hmac.compare_digest(password.encode(), config.DEMO_PASSWORD.encode()) else None


def read(request: Request) -> dict:
    try:
        return _signer.loads(request.cookies.get(COOKIE, ""), max_age=MAX_AGE)
    except BadSignature:
        return {}


def write(response: Response, session: dict, remember: bool) -> None:
    """Without "keep me signed in" the cookie ends when the browser closes."""
    response.set_cookie(COOKIE, _signer.dumps(session), max_age=MAX_AGE if remember else None, httponly=True,
                        samesite="lax", secure=config.PRODUCTION)


def user(request: Request) -> dict:
    persona = PERSONAS.get(read(request).get("persona", ""))
    if not persona:
        raise HTTPException(401, "Sign in first")
    return persona


def require(*roles: str):
    def check(persona: dict = Depends(user)) -> dict:
        if persona["role"] not in roles:
            raise HTTPException(403, f"{persona['title']} accounts cannot do this")
        return persona
    return check
