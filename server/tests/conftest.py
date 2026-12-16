import pytest
from fastapi.testclient import TestClient

from core.config import Settings, get_settings
from core.session import SESSION_COOKIE
from main import app
from services import review_service
from utils.crypto import encrypt

TEST_SECRET = "test-session-secret"


@pytest.fixture(autouse=True)
def never_call_claude(monkeypatch):
    """Hard stop against a unit test reaching the real Anthropic API.

    Ambient ANTHROPIC_API_KEY / ANTHROPIC_BASE_URL on a dev machine are enough
    for an unstubbed test to make a real, billed model call. Tests that want a
    client re-patch `_client` themselves, which takes precedence over this.
    """

    def _blocked(**kwargs):
        raise RuntimeError(
            "This test tried to build a real Anthropic client. Stub "
            "review_service._client or review_service.generate_review instead."
        )

    # Patch the constructor rather than `_client`, so tests that exercise
    # `_client` itself still run — they just cannot reach the network.
    monkeypatch.setattr(review_service.anthropic, "Anthropic", _blocked)


@pytest.fixture
def settings() -> Settings:
    # _env_file=None keeps a developer's real server/.env — gateway URL, keys,
    # tuned caps — from leaking in and making test outcomes machine-dependent.
    return Settings(
        _env_file=None,
        REVIEW_MODEL="Claude-Sonnet-5",
        REVIEW_EFFORT="high",
        REVIEW_MAX_TOKENS=32_000,
        REVIEW_BASE_URL="",
        REVIEW_ANTHROPIC_API_KEY="",
        REVIEW_SUBSCRIPTION_KEY="",
        github_client_id="test-client-id",
        github_client_secret="test-client-secret",
        github_oauth_redirect_uri="http://localhost:8000/auth/github/callback",
        session_secret=TEST_SECRET,
        frontend_url="http://localhost:3000",
        cookie_secure=False,
    )


@pytest.fixture
def make_client(settings: Settings):
    """Factory so tests can opt into an https base URL (needed for Secure cookies)."""
    app.dependency_overrides[get_settings] = lambda: settings
    clients = []

    def _make(base_url: str = "http://testserver") -> TestClient:
        test_client = TestClient(app, base_url=base_url, follow_redirects=False)
        clients.append(test_client)
        test_client.__enter__()
        return test_client

    yield _make

    for test_client in clients:
        test_client.__exit__(None, None, None)
    app.dependency_overrides.clear()


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


@pytest.fixture
def session_cookie() -> str:
    """A valid encrypted session cookie carrying a fake GitHub token."""
    return encrypt("gho_test_token", TEST_SECRET)


@pytest.fixture
def authed_client(client, session_cookie):
    client.cookies.set(SESSION_COOKIE, session_cookie)
    return client
