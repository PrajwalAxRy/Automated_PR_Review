from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from core.session import OAUTH_STATE_COOKIE, SESSION_COOKIE
from services.github_auth import GITHUB_TOKEN_URL, GITHUB_USER_URL
from utils.crypto import decrypt
from tests.conftest import TEST_SECRET

USER_PAYLOAD = {
    "login": "octocat",
    "id": 583231,
    "name": "The Octocat",
    "avatar_url": "https://avatars.githubusercontent.com/u/583231",
    "html_url": "https://github.com/octocat",
}


def _set_cookie_headers(response) -> list[str]:
    return response.headers.get_list("set-cookie")


def _cookie_header(response, name: str) -> str:
    matches = [h for h in _set_cookie_headers(response) if h.startswith(f"{name}=")]
    assert matches, f"no Set-Cookie for {name}: {_set_cookie_headers(response)}"
    return matches[0]


def _start_login(client) -> str:
    """Run the login redirect and return the ``state`` it minted."""
    response = client.get("/auth/github/login")
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    return query["state"][0]


# --- /auth/github/login -----------------------------------------------------


def test_login_redirects_to_github_with_expected_params(client):
    response = client.get("/auth/github/login")

    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    assert location.netloc == "github.com"
    assert location.path == "/login/oauth/authorize"

    query = parse_qs(location.query)
    assert query["client_id"] == ["test-client-id"]
    assert query["scope"] == ["repo"]
    assert query["redirect_uri"] == ["http://localhost:8000/auth/github/callback"]
    assert len(query["state"][0]) >= 32


def test_login_stores_state_in_an_httponly_cookie(client):
    response = client.get("/auth/github/login")

    header = _cookie_header(response, OAUTH_STATE_COOKIE)
    assert "HttpOnly" in header
    assert "samesite=lax" in header.lower()
    assert "Secure" not in header  # cookie_secure=False for local http dev

    state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
    cookie_value = client.cookies[OAUTH_STATE_COOKIE]
    assert decrypt(cookie_value, TEST_SECRET) == state
    assert state not in cookie_value  # state is encrypted, not stored in the clear


def test_login_errors_when_oauth_is_not_configured(client, settings):
    settings.github_client_id = ""
    assert client.get("/auth/github/login").status_code == 500


# --- /auth/github/callback --------------------------------------------------


@respx.mock
def test_callback_exchanges_code_and_sets_session_cookie(client):
    state = _start_login(client)
    route = respx.post(GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "gho_real_token"})
    )

    response = client.get(f"/auth/github/callback?code=abc123&state={state}")

    assert response.status_code == 302
    assert response.headers["location"] == "http://localhost:3000/dashboard"

    sent = dict(httpx.QueryParams(route.calls[0].request.content.decode()))
    assert sent["code"] == "abc123"
    assert sent["client_id"] == "test-client-id"
    assert sent["client_secret"] == "test-client-secret"

    header = _cookie_header(response, SESSION_COOKIE)
    assert "HttpOnly" in header
    assert "samesite=lax" in header.lower()
    assert "gho_real_token" not in header
    assert decrypt(client.cookies[SESSION_COOKIE], TEST_SECRET) == "gho_real_token"


@respx.mock
def test_callback_marks_cookie_secure_when_configured(make_client, settings):
    settings.cookie_secure = True
    # Secure cookies are only stored/sent over https, so drive the app over TLS.
    tls_client = make_client("https://testserver")
    state = _start_login(tls_client)
    respx.post(GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "gho_real_token"})
    )

    response = tls_client.get(f"/auth/github/callback?code=abc123&state={state}")

    assert "Secure" in _cookie_header(response, SESSION_COOKIE)


@respx.mock
def test_callback_clears_the_state_cookie(client):
    state = _start_login(client)
    respx.post(GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "gho_real_token"})
    )

    response = client.get(f"/auth/github/callback?code=abc123&state={state}")

    assert 'gh_oauth_state=""' in _cookie_header(response, OAUTH_STATE_COOKIE)


@respx.mock
def test_callback_rejects_mismatched_state(client):
    _start_login(client)
    token_route = respx.post(GITHUB_TOKEN_URL)

    response = client.get("/auth/github/callback?code=abc123&state=attacker-state")

    assert response.status_code == 400
    assert "CSRF" in response.json()["detail"]
    assert not token_route.called
    assert SESSION_COOKIE not in client.cookies


@respx.mock
def test_callback_rejects_missing_state_cookie(client):
    """A callback with no prior /login (so no state cookie) must be refused."""
    token_route = respx.post(GITHUB_TOKEN_URL)

    response = client.get("/auth/github/callback?code=abc123&state=some-state")

    assert response.status_code == 400
    assert not token_route.called


@pytest.mark.parametrize(
    "query",
    ["", "?code=abc123", "?state=xyz", "?error=access_denied"],
)
def test_callback_rejects_incomplete_requests(client, query):
    assert client.get(f"/auth/github/callback{query}").status_code == 400


@respx.mock
def test_callback_surfaces_github_token_errors(client):
    state = _start_login(client)
    respx.post(GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "error": "bad_verification_code",
                "error_description": "The code passed is incorrect or expired.",
            },
        )
    )

    response = client.get(f"/auth/github/callback?code=stale&state={state}")

    assert response.status_code == 400
    assert "incorrect or expired" in response.json()["detail"]
    assert SESSION_COOKIE not in client.cookies


@respx.mock
def test_callback_handles_non_200_from_github(client):
    state = _start_login(client)
    respx.post(GITHUB_TOKEN_URL).mock(return_value=httpx.Response(500))

    response = client.get(f"/auth/github/callback?code=abc123&state={state}")

    assert response.status_code == 400


# --- /auth/me ---------------------------------------------------------------


def test_me_requires_a_session(client):
    assert client.get("/auth/me").status_code == 401


def test_me_rejects_a_forged_session_cookie(client):
    from utils.crypto import encrypt

    client.cookies.set(SESSION_COOKIE, encrypt("gho_token", "wrong-secret"))
    assert client.get("/auth/me").status_code == 401


@respx.mock
def test_me_returns_the_github_profile(authed_client):
    route = respx.get(GITHUB_USER_URL).mock(
        return_value=httpx.Response(200, json=USER_PAYLOAD)
    )

    response = authed_client.get("/auth/me")

    assert response.status_code == 200
    assert response.json() == {
        "login": "octocat",
        "id": 583231,
        "name": "The Octocat",
        "avatar_url": "https://avatars.githubusercontent.com/u/583231",
        "html_url": "https://github.com/octocat",
    }
    assert route.calls[0].request.headers["authorization"] == "Bearer gho_test_token"


@respx.mock
def test_me_clears_the_session_when_github_rejects_the_token(authed_client):
    respx.get(GITHUB_USER_URL).mock(return_value=httpx.Response(401))

    response = authed_client.get("/auth/me")

    assert response.status_code == 401
    assert 'gh_session=""' in _cookie_header(response, SESSION_COOKIE)


# --- /auth/logout -----------------------------------------------------------


def test_logout_clears_the_session_cookie(authed_client):
    response = authed_client.post("/auth/logout")

    assert response.status_code == 200
    assert response.json() == {"message": "Logged out"}
    header = _cookie_header(response, SESSION_COOKIE)
    assert 'gh_session=""' in header
    assert "Max-Age=0" in header


def test_logout_without_a_session_is_not_an_error(client):
    assert client.post("/auth/logout").status_code == 200


# --- meta -------------------------------------------------------------------


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_cors_allows_the_frontend_origin_with_credentials(client):
    response = client.get("/healthz", headers={"Origin": "http://localhost:3000"})

    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["access-control-allow-credentials"] == "true"
