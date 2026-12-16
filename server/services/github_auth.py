"""Thin async wrapper over the GitHub OAuth + user endpoints."""

import httpx

from core.config import Settings
from models.schemas import GitHubUser

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"

REQUEST_TIMEOUT = 10.0


class GitHubAuthError(Exception):
    """Raised when GitHub rejects the token exchange or the token is unusable."""


def authorize_url(settings: Settings, state: str) -> str:
    params = httpx.QueryParams(
        {
            "client_id": settings.github_client_id,
            "redirect_uri": settings.github_oauth_redirect_uri,
            "scope": settings.github_oauth_scope,
            "state": state,
        }
    )
    return f"{GITHUB_AUTHORIZE_URL}?{params}"


async def exchange_code_for_token(code: str, settings: Settings) -> str:
    """Trade an OAuth ``code`` for a user access token."""
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        response = await client.post(
            GITHUB_TOKEN_URL,
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": settings.github_oauth_redirect_uri,
            },
        )

    if response.status_code != 200:
        raise GitHubAuthError("GitHub token exchange failed")

    payload = response.json()
    # GitHub returns 200 with an {"error": ...} body on bad/expired codes.
    if "error" in payload:
        raise GitHubAuthError(payload.get("error_description") or payload["error"])

    token = payload.get("access_token")
    if not token:
        raise GitHubAuthError("GitHub response did not include an access token")
    return token


async def fetch_user(token: str) -> GitHubUser:
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        response = await client.get(
            GITHUB_USER_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
        )

    if response.status_code != 200:
        raise GitHubAuthError("Could not load the GitHub profile for this session")
    return GitHubUser.model_validate(response.json())
