from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Env-backed application settings. Never log or serialize the secret fields."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Aliased fields resolve ONLY via their alias, so an ambient
        # ANTHROPIC_MODEL / ANTHROPIC_API_KEY cannot leak in via the field name.
        populate_by_name=False,
    )

    # GitHub OAuth App credentials
    github_client_id: str = ""
    github_client_secret: str = ""
    github_oauth_redirect_uri: str = "http://localhost:8000/auth/github/callback"
    github_oauth_scope: str = "repo"

    # Signing key for the session cookie. Must be set to a random value in prod.
    session_secret: str = "dev-insecure-session-secret"
    # Session lifetime in seconds (8 hours).
    session_max_age: int = 60 * 60 * 8

    # Where to send the browser after a successful login.
    frontend_url: str = "http://localhost:3000"

    # Cookie hardening. Keep False for local http:// dev, True behind TLS.
    cookie_secure: bool = False

    # Context-neighborhood caps. These bound the LLM prompt in Milestone 3, so
    # they trade review quality against token cost — tune them together.
    # A file over the per-file cap is skipped outright rather than truncated,
    # so setting it too low silently starves the review: at 100KB, psf/requests
    # PR #7573 lost its 200KB test file entirely. 200KB is roughly 50K tokens.
    max_context_files: int = 40
    max_context_file_bytes: int = 200_000
    max_context_total_bytes: int = 600_000

    # Which LLM backs the review. Both are "normal" key usage — a real
    # Anthropic key against api.anthropic.com, or a real OpenAI key against
    # api.openai.com. A gateway can still be reached via the *_BASE_URL
    # fields below, but neither provider defaults to one.
    review_provider: str = Field(default="anthropic", alias="REVIEW_PROVIDER")

    # Claude. These are deliberately read from REVIEW_*, not ANTHROPIC_*:
    # developer machines often already export ANTHROPIC_MODEL / ANTHROPIC_API_KEY
    # for other tooling, and inheriting those would silently swap the model out
    # from under us. Leave the key blank to let the SDK resolve credentials
    # itself (ANTHROPIC_API_KEY, or an `ant auth login` profile).
    anthropic_api_key: str = Field(default="", alias="REVIEW_ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-sonnet-5", alias="REVIEW_MODEL")
    # 32K, not 16K: adaptive thinking spends from this same budget, and a
    # 10-file PR at high effort was observed truncating at 16K.
    anthropic_max_tokens: int = Field(default=32_000, alias="REVIEW_MAX_TOKENS")
    # low | medium | high | xhigh | max — trades review depth against cost.
    anthropic_effort: str = Field(default="high", alias="REVIEW_EFFORT")
    # Blank = the public Anthropic API. Set to an LLM-gateway URL to route
    # through a proxy (e.g. https://llm-gateway.example.com).
    anthropic_base_url: str = Field(default="", alias="REVIEW_BASE_URL")
    # Gateways may need a subscription header alongside the API key.
    anthropic_subscription_key: str = Field(
        default="", alias="REVIEW_SUBSCRIPTION_KEY"
    )

    # OpenAI, used only when REVIEW_PROVIDER=openai. Leave the key blank to
    # let the SDK resolve OPENAI_API_KEY itself.
    openai_api_key: str = Field(default="", alias="REVIEW_OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-5", alias="REVIEW_OPENAI_MODEL")
    # Blank = the public OpenAI API. Set to an LLM-gateway URL to route
    # through a proxy.
    openai_base_url: str = Field(default="", alias="REVIEW_OPENAI_BASE_URL")

    # Additional browser origins allowed to call the API, comma-separated.
    # Next.js hops to 3001/3002 when 3000 is busy, and a CORS list that does not
    # include the port the browser actually used fails the credentialed
    # preflight. `frontend_url` stays the single post-login redirect target.
    extra_cors_origins: str = ""

    @property
    def cors_origins(self) -> list[str]:
        origins = [self.frontend_url]
        origins += [
            origin.strip()
            for origin in self.extra_cors_origins.split(",")
            if origin.strip()
        ]
        # De-duplicate while preserving order.
        return list(dict.fromkeys(origins))


@lru_cache
def get_settings() -> Settings:
    return Settings()
