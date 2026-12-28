"""Access code, then a persona. Every permission is checked here, on the server."""
import hmac

from fastapi import Depends, HTTPException, Request, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import config

COOKIE = "tarnfield_session"
MAX_AGE = 7 * 24 * 3600
_signer = URLSafeTimedSerializer(config.SESSION_SECRET, salt="session")

# Quoting authority is the highest total insured value (TIV) a person may quote.
PERSONAS = {p["id"]: p for p in [
    {"id": "priya", "name": "Priya Nair", "role": "assistant", "title": "Underwriting assistant", "authority": 0},
    {"id": "tom", "name": "Tom Becker", "role": "assistant", "title": "Underwriting assistant", "authority": 0},
    {"id": "elena", "name": "Elena Ruiz", "role": "underwriter", "title": "Underwriter", "authority": 25_000_000},
    {"id": "marcus", "name": "Marcus Webb", "role": "underwriter", "title": "Underwriter", "authority": 10_000_000},
    {"id": "grace", "name": "Grace Lindholm", "role": "senior", "title": "Senior underwriter", "authority": 75_000_000},
    {"id": "aisha", "name": "Aisha Cole", "role": "compliance", "title": "Compliance", "authority": 0},
]}


def check_code(code: str) -> bool:
    return hmac.compare_digest(code.strip().lower().encode(), config.ACCESS_CODE.lower().encode())


def read(request: Request) -> dict:
    try:
        return _signer.loads(request.cookies.get(COOKIE, ""), max_age=MAX_AGE)
    except BadSignature:
        return {}


def write(response: Response, session: dict) -> None:
    response.set_cookie(COOKIE, _signer.dumps(session), max_age=MAX_AGE, httponly=True,
                        samesite="lax", secure=config.PRODUCTION)


def entered(request: Request) -> dict:
    session = read(request)
    if not session.get("ok"):
        raise HTTPException(401, "Enter the access code first")
    return session


def user(session: dict = Depends(entered)) -> dict:
    persona = PERSONAS.get(session.get("persona", ""))
    if not persona:
        raise HTTPException(401, "Choose who you are first")
    return persona


def require(*roles: str):
    def check(persona: dict = Depends(user)) -> dict:
        if persona["role"] not in roles:
            raise HTTPException(403, f"{persona['title']} accounts cannot do this")
        return persona
    return check
