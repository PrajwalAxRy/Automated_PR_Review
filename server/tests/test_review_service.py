import anthropic
import httpx2 as httpx
import openai
import pytest
from pydantic import ValidationError

from models.schemas import (
    ChangedFile,
    ChangeType,
    ContextFile,
    PRMetadata,
    ReviewPayload,
    ReviewTone,
    RiskType,
    SkippedFile,
    SkipReason,
)
from services import review_service
from services.review_service import (
    ReviewServiceError,
    build_prompt_blocks,
    generate_review,
)

PR = PRMetadata(
    owner="octocat",
    repo="hello",
    number=1,
    title="Add login",
    body="Adds a login endpoint.",
    author="octocat",
    state="open",
    base_ref="main",
    base_sha="base123",
    head_sha="head456",
)
FILES = [
    ChangedFile(
        path="src/auth.py",
        change_type=ChangeType.modified,
        additions=10,
        deletions=2,
        patch="@@ -1,2 +1,10 @@\n+def login():\n+    pass",
    ),
    ChangedFile(path="logo.png", change_type=ChangeType.modified, patch=None),
]
CONTEXT = [ContextFile(path="src/auth.py", content="# original auth\n", size=16)]
SKIPPED = [SkippedFile(path="logo.png", reason=SkipReason.binary)]

VALID_REVIEW = ReviewPayload(
    summary="Adds a login endpoint.",
    files_changed_overview=[
        {"path": "src/auth.py", "change_type": "modified", "description": "New login"}
    ],
    review_comments=[
        {
            "file": "src/auth.py",
            "line": 2,
            "risk_type": "security",
            "comment": "No password hashing.",
        }
    ],
)


class FakeResponse:
    def __init__(self, parsed=VALID_REVIEW, stop_reason="end_turn"):
        self.parsed_output = parsed
        self.stop_reason = stop_reason
        self.usage = None


class FakeStream:
    """Context manager mimicking the SDK's streaming helper."""

    def __init__(self, outcome):
        self._outcome = outcome

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def get_final_message(self):
        return self._outcome


class FakeMessages:
    """Records every stream() call and replays a scripted list of outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def stream(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeStream(outcome)


class FakeClient:
    def __init__(self, outcomes):
        self.messages = FakeMessages(outcomes)


@pytest.fixture
def fake_claude(monkeypatch):
    def _install(*outcomes):
        client = FakeClient(outcomes)
        monkeypatch.setattr(review_service, "_client", lambda settings: client)
        return client

    return _install


def api_error(cls, status: int = 500):
    """Build a real Anthropic SDK error without an HTTP round trip."""
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status, request=request)
    return cls("boom", response=response, body=None)


# --- prompt construction ----------------------------------------------------


def test_prompt_contains_metadata_context_and_diff():
    blocks = build_prompt_blocks(PR, FILES, CONTEXT, SKIPPED)
    material = blocks[0]["text"]

    assert "octocat/hello" in material
    assert "Add login" in material
    assert "Adds a login endpoint." in material  # PR description
    assert "base branch: main" in material

    assert "<context_files>" in material
    assert "# original auth" in material
    assert 'path="src/auth.py"' in material

    assert "<diff>" in material
    assert "+def login():" in material


def test_prompt_flags_files_with_no_context_and_no_patch():
    material = build_prompt_blocks(PR, FILES, CONTEXT, SKIPPED)[0]["text"]

    assert "logo.png (binary)" in material
    assert "no patch available" in material


def test_prompt_handles_a_pr_with_no_description():
    bare = PR.model_copy(update={"body": None})
    material = build_prompt_blocks(bare, FILES, [], [])[0]["text"]

    assert "(no description provided)" in material
    assert "(no base-branch context available" in material


def test_oversized_patch_is_truncated():
    huge = [
        ChangedFile(
            path="big.py",
            change_type=ChangeType.modified,
            patch="x" * (review_service._MAX_PATCH_CHARS + 500),
        )
    ]
    material = build_prompt_blocks(PR, huge, [], [])[0]["text"]

    assert "(patch truncated)" in material
    assert len(material) < review_service._MAX_PATCH_CHARS + 2000


def test_bulky_material_is_cached_and_the_task_prompt_is_not():
    """The cache breakpoint must sit after the PR material, so Milestone 5's
    tone changes reuse the prefix instead of busting it."""
    blocks = build_prompt_blocks(PR, FILES, CONTEXT, SKIPPED)

    assert len(blocks) == 2
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in blocks[1]


# --- the API call -----------------------------------------------------------


def test_uses_sonnet_5_with_the_current_api_shape(fake_claude, settings):
    client = fake_claude(FakeResponse())

    generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    call = client.messages.calls[0]
    # Casing matters: the LLM gateway serves "Claude-Sonnet-5".
    assert call["model"].lower() == "claude-sonnet-5"
    assert call["output_format"] is ReviewPayload
    assert call["thinking"] == {"type": "adaptive"}
    assert call["output_config"] == {"effort": "high"}
    # budget_tokens and assistant prefill are 400s on Sonnet 5.
    assert "budget_tokens" not in str(call["thinking"])
    assert all(m["role"] == "user" for m in call["messages"])


def test_system_prompt_is_sent_and_cached(fake_claude, settings):
    client = fake_claude(FakeResponse())

    generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    system = client.messages.calls[0]["system"]
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert "senior software engineer" in system[0]["text"]


def test_returns_the_parsed_review(fake_claude, settings):
    fake_claude(FakeResponse())

    review = generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert review.summary == "Adds a login endpoint."
    assert review.review_comments[0].risk_type is RiskType.security
    assert review.review_comments[0].line == 2


def test_model_and_effort_come_from_settings(fake_claude, settings):
    settings.anthropic_effort = "low"
    settings.anthropic_max_tokens = 4096
    client = fake_claude(FakeResponse())

    generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    call = client.messages.calls[0]
    assert call["output_config"] == {"effort": "low"}
    assert call["max_tokens"] == 4096


# --- failure handling -------------------------------------------------------


def test_retries_once_when_the_payload_is_unparseable(fake_claude, settings):
    client = fake_claude(FakeResponse(parsed=None), FakeResponse())

    review = generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert len(client.messages.calls) == 2
    assert review.summary == "Adds a login endpoint."


def test_gives_up_after_a_second_bad_payload(fake_claude, settings):
    client = fake_claude(FakeResponse(parsed=None), FakeResponse(parsed=None))

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == 502
    assert len(client.messages.calls) == 2


def test_validation_errors_also_trigger_the_retry(fake_claude, settings):
    error = ValidationError.from_exception_data("ReviewPayload", [])
    client = fake_claude(error, FakeResponse())

    generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert len(client.messages.calls) == 2


def test_a_refusal_is_reported_not_retried(fake_claude, settings):
    client = fake_claude(FakeResponse(stop_reason="refusal"))

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == 422
    assert len(client.messages.calls) == 1


@pytest.mark.parametrize(
    "error_cls,expected",
    [
        (anthropic.AuthenticationError, 500),
        (anthropic.RateLimitError, 429),
        (anthropic.APIStatusError, 502),
    ],
)
def test_anthropic_errors_map_to_sensible_statuses(
    fake_claude, settings, error_cls, expected
):
    client = fake_claude(api_error(error_cls))

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == expected
    # API errors are not retried — only bad payloads are.
    assert len(client.messages.calls) == 1


def test_connection_errors_map_to_504(fake_claude, settings):
    fake_claude(anthropic.APIConnectionError(request=None))

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == 504


# --- review tone (Milestone 5) ---------------------------------------------


def test_tone_defaults_to_strict():
    task = build_prompt_blocks(PR, FILES, CONTEXT, SKIPPED)[1]["text"]
    assert "strict, senior-reviewer bar" in task


@pytest.mark.parametrize(
    "tone,marker",
    [
        (ReviewTone.strict, "strict, senior-reviewer bar"),
        (ReviewTone.junior_friendly, "early in their career"),
        (ReviewTone.security_focused, "security lens"),
    ],
)
def test_each_tone_changes_the_task_block(tone, marker):
    blocks = build_prompt_blocks(PR, FILES, CONTEXT, SKIPPED, tone)
    assert marker in blocks[1]["text"]


def test_tone_does_not_touch_the_cached_prefix():
    """Switching tone must not invalidate the cached PR material."""
    strict = build_prompt_blocks(PR, FILES, CONTEXT, SKIPPED, ReviewTone.strict)
    security = build_prompt_blocks(
        PR, FILES, CONTEXT, SKIPPED, ReviewTone.security_focused
    )

    assert strict[0] == security[0]
    assert strict[1] != security[1]


def test_tone_reaches_the_api_call(fake_claude, settings):
    client = fake_claude(FakeResponse())

    generate_review(
        PR, FILES, CONTEXT, SKIPPED, settings, ReviewTone.junior_friendly
    )

    blocks = client.messages.calls[0]["messages"][0]["content"]
    assert "early in their career" in blocks[1]["text"]


# --- client construction (LLM gateway support) ------------------------------


def test_client_targets_the_public_api_by_default(settings, monkeypatch):
    captured = {}
    monkeypatch.setattr(
        review_service.anthropic, "Anthropic", lambda **kw: captured.update(kw)
    )

    review_service._client(settings)

    assert "base_url" not in captured
    assert captured["default_headers"]["anthropic-version"] == "2023-06-01"
    assert "Ocp-Apim-Subscription-Key" not in captured["default_headers"]


def test_client_routes_through_a_configured_gateway(settings, monkeypatch):
    settings.anthropic_base_url = "https://llm-gateway.example.com"
    settings.anthropic_api_key = "gw-key"
    settings.anthropic_subscription_key = "sub-key"
    captured = {}
    monkeypatch.setattr(
        review_service.anthropic, "Anthropic", lambda **kw: captured.update(kw)
    )

    review_service._client(settings)

    assert captured["base_url"] == "https://llm-gateway.example.com"
    assert captured["api_key"] == "gw-key"
    assert captured["default_headers"]["Ocp-Apim-Subscription-Key"] == "sub-key"


def test_truncation_at_the_output_limit_is_reported_clearly(fake_claude, settings):
    """A max_tokens cut-off leaves parsed_output None; retrying would just
    hit the same ceiling and bill for it again."""
    client = fake_claude(FakeResponse(parsed=None, stop_reason="max_tokens"))

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == 502
    assert "REVIEW_MAX_TOKENS" in exc.value.detail
    assert len(client.messages.calls) == 1  # not retried


# --- OpenAI provider path -----------------------------------------------


class FakeOpenAIResponse:
    def __init__(self, parsed=VALID_REVIEW, status="completed"):
        self.output_parsed = parsed
        self.status = status
        self.incomplete_details = None


class FakeOpenAIResponses:
    """Records every parse() call and replays a scripted list of outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeOpenAIClient:
    def __init__(self, outcomes):
        self.responses = FakeOpenAIResponses(outcomes)


@pytest.fixture
def fake_openai(monkeypatch, settings):
    settings.review_provider = "openai"

    def _install(*outcomes):
        client = FakeOpenAIClient(outcomes)
        monkeypatch.setattr(
            review_service, "_openai_client", lambda settings: client
        )
        return client

    return _install


def openai_error(cls, status: int = 500):
    """Build a real OpenAI SDK error without an HTTP round trip."""
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    response = httpx.Response(status, request=request)
    return cls("boom", response=response, body=None)


def test_openai_returns_the_parsed_review(fake_openai, settings):
    client = fake_openai(FakeOpenAIResponse())

    review = generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert review == VALID_REVIEW
    assert client.responses.calls[0]["model"] == settings.openai_model


def test_openai_retries_once_when_the_payload_is_unparseable(fake_openai, settings):
    client = fake_openai(FakeOpenAIResponse(parsed=None), FakeOpenAIResponse())

    review = generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert review == VALID_REVIEW
    assert len(client.responses.calls) == 2


def test_openai_incomplete_response_is_reported_clearly(fake_openai, settings):
    client = fake_openai(
        FakeOpenAIResponse(parsed=None, status="incomplete")
    )

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == 502
    assert len(client.responses.calls) == 1  # not retried


@pytest.mark.parametrize(
    "error_cls,expected",
    [
        (openai.AuthenticationError, 500),
        (openai.RateLimitError, 429),
        (openai.APIStatusError, 502),
    ],
)
def test_openai_errors_map_to_sensible_statuses(
    fake_openai, settings, error_cls, expected
):
    client = fake_openai(openai_error(error_cls))

    with pytest.raises(ReviewServiceError) as exc:
        generate_review(PR, FILES, CONTEXT, SKIPPED, settings)

    assert exc.value.status_code == expected
    assert len(client.responses.calls) == 1


def test_openai_client_targets_the_public_api_by_default(settings, monkeypatch):
    import openai as openai_module

    captured = {}
    monkeypatch.setattr(
        openai_module, "OpenAI", lambda **kw: captured.update(kw)
    )

    review_service._openai_client(settings)

    assert "base_url" not in captured
    assert "api_key" not in captured


def test_openai_client_routes_through_a_configured_gateway(settings, monkeypatch):
    import openai as openai_module

    settings.openai_base_url = "https://llm-gateway.example.com/v1"
    settings.openai_api_key = "gw-key"
    captured = {}
    monkeypatch.setattr(
        openai_module, "OpenAI", lambda **kw: captured.update(kw)
    )

    review_service._openai_client(settings)

    assert captured["base_url"] == "https://llm-gateway.example.com/v1"
    assert captured["api_key"] == "gw-key"
