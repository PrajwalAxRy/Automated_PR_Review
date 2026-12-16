import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from core.config import Settings, get_settings
from core.session import (
    clear_oauth_state,
    clear_session,
    clear_session_headers,
    read_oauth_state,
    require_github_token,
    set_oauth_state,
    set_session,
)
from models.schemas import GitHubUser, MessageResponse
from services import github_auth
from services.github_auth import GitHubAuthError

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/github/login")
async def github_login(settings: Settings = Depends(get_settings)) -> RedirectResponse:
    """Kick off the OAuth dance, pinning a CSRF ``state`` into a short-lived cookie."""
    if not settings.github_client_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GitHub OAuth is not configured (missing GITHUB_CLIENT_ID)",
        )

    state = secrets.token_urlsafe(32)
    response = RedirectResponse(
        github_auth.authorize_url(settings, state), status_code=status.HTTP_302_FOUND
    )
    set_oauth_state(response, state, settings)
    return response


@router.get("/github/callback")
async def github_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"GitHub denied the authorization request: {error}",
        )
    if not code or not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing code or state parameter",
        )

    expected_state = read_oauth_state(request, settings)
    if not expected_state or not secrets.compare_digest(expected_state, state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OAuth state — possible CSRF, please retry the login",
        )

    try:
        token = await github_auth.exchange_code_for_token(code, settings)
    except GitHubAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    response = RedirectResponse(
        f"{settings.frontend_url}/dashboard", status_code=status.HTTP_302_FOUND
    )
    set_session(response, token, settings)
    clear_oauth_state(response, settings)
    return response


@router.get("/me", response_model=GitHubUser)
async def me(
    token: str = Depends(require_github_token),
    settings: Settings = Depends(get_settings),
) -> GitHubUser:
    try:
        return await github_auth.fetch_user(token)
    except GitHubAuthError as exc:
        # The cookie is well-formed but GitHub rejected it (revoked/expired token) —
        # drop it so the frontend falls back to the login page.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers=clear_session_headers(settings),
        ) from exc


@router.post("/logout", response_model=MessageResponse)
async def logout(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    # Idempotent: logging out without a session is not an error.
    clear_session(response, settings)
    clear_oauth_state(response, settings)
    return MessageResponse(message="Logged out")
