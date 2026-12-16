"""Session cookie handling and the auth dependency shared by protected routes."""

from fastapi import Depends, HTTPException, Request, Response, status

from core.config import Settings, get_settings
from utils.crypto import decrypt, encrypt

SESSION_COOKIE = "gh_session"
OAUTH_STATE_COOKIE = "gh_oauth_state"
# The state cookie only has to survive the round trip to github.com and back.
OAUTH_STATE_MAX_AGE = 600


def _cookie_kwargs(settings: Settings) -> dict:
    return {
        "httponly": True,
        "secure": settings.cookie_secure,
        "samesite": "lax",
        "path": "/",
    }


def set_session(response: Response, token: str, settings: Settings) -> None:
    """Store the GitHub access token in an encrypted, HTTP-only cookie."""
    response.set_cookie(
        SESSION_COOKIE,
        encrypt(token, settings.session_secret),
        max_age=settings.session_max_age,
        **_cookie_kwargs(settings),
    )


def clear_session(response: Response, settings: Settings) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="lax")


def clear_session_headers(settings: Settings) -> dict[str, str]:
    """``Set-Cookie`` header that expires the session.

    Headers attached to the injected ``Response`` are discarded when a handler
    raises, so error paths pass these to ``HTTPException(headers=...)`` instead.
    """
    scratch = Response()
    clear_session(scratch, settings)
    return {"set-cookie": scratch.headers["set-cookie"]}


def read_session(request: Request, settings: Settings) -> str | None:
    """Return the GitHub access token from the request cookie, if valid."""
    raw = request.cookies.get(SESSION_COOKIE)
    if not raw:
        return None
    return decrypt(raw, settings.session_secret, max_age=settings.session_max_age)


def set_oauth_state(response: Response, state: str, settings: Settings) -> None:
    response.set_cookie(
        OAUTH_STATE_COOKIE,
        encrypt(state, settings.session_secret),
        max_age=OAUTH_STATE_MAX_AGE,
        **_cookie_kwargs(settings),
    )


def clear_oauth_state(response: Response, settings: Settings) -> None:
    response.delete_cookie(OAUTH_STATE_COOKIE, path="/", samesite="lax")


def read_oauth_state(request: Request, settings: Settings) -> str | None:
    raw = request.cookies.get(OAUTH_STATE_COOKIE)
    if not raw:
        return None
    return decrypt(raw, settings.session_secret, max_age=OAUTH_STATE_MAX_AGE)


def require_github_token(
    request: Request, settings: Settings = Depends(get_settings)
) -> str:
    """FastAPI dependency: the caller's GitHub token, or 401."""
    token = read_session(request, settings)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        )
    return token
