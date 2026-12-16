"""Generate a structured code review with Claude Sonnet 5.

The JSON shape is guaranteed by the SDK's structured outputs
(``client.messages.parse(output_format=ReviewPayload)``), so there is no
free-text JSON parsing and no "reply with JSON only" prompt hack to babysit.
"""

import logging

import anthropic
from pydantic import ValidationError

from core.config import Settings
from models.schemas import (
    ChangedFile,
    ContextFile,
    PRMetadata,
    ReviewPayload,
    ReviewTone,
    SkippedFile,
)

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are a senior software engineer reviewing a GitHub pull request.

You are given three things, in tagged sections:
  <pr_metadata>   the PR title, description, and branch info
  <context_files> the FULL base-branch source of each changed file, as it looked
                  BEFORE this PR. Use it to understand surrounding code.
  <diff>          the unified diff of the PR, per file. This is what changed.

How to review:
- Review only what the diff changes. Do not report pre-existing issues in the
  context files unless the diff makes them materially worse.
- Anchor every comment to a line that the diff actually touches, and give the
  line number from the NEW (post-change) version of the file.
- Prefer a few high-signal comments over exhaustive nitpicking. If the change is
  clean, it is correct and useful to return no comments at all.
- Be concrete. Say what breaks and under what input, not that something "could
  be improved". Suggest the fix when you are confident of it.
- Some changed files have no entry in <context_files> — they were added, deleted,
  binary, or too large to include. Judge those from the diff alone and do not
  speculate about code you cannot see.

Risk types: security (injection, authn/authz, secrets, unsafe deserialization),
logic (incorrect behavior, edge cases, race conditions), performance (needless
work, N+1, unbounded growth), testing (missing or wrong coverage for the change),
maintainability (structure, naming, duplication), style (formatting, idiom).

The summary should be 2-4 sentences telling a reviewer what this PR does and
whether it looks safe to merge. Give every changed file a files_changed_overview
entry, including files you had no context for."""

_MAX_PATCH_CHARS = 60_000

# Tone lives in the trailing, uncached block so switching it reuses the cached
# prefix instead of invalidating the whole prompt.
TONE_INSTRUCTIONS: dict[ReviewTone, str] = {
    ReviewTone.strict: (
        "Review with a strict, senior-reviewer bar. Hold the change to the "
        "standard you would apply to production code: flag correctness gaps, "
        "missing edge cases, and anything you would block a merge over. Be "
        "direct and unsentimental, but never dismissive of the author."
    ),
    ReviewTone.junior_friendly: (
        "The author is early in their career. Keep the same technical bar, but "
        "explain the reasoning behind each comment so it teaches rather than "
        "just corrects: say what goes wrong, why it matters, and what to do "
        "instead. Lead with what the change gets right. Prefer plain language "
        "over jargon, and expand any term you do use."
    ),
    ReviewTone.security_focused: (
        "Review primarily through a security lens. Prioritise injection, "
        "authentication and authorization gaps, secret handling, unsafe "
        "deserialization, path traversal, SSRF, and unvalidated input crossing "
        "a trust boundary. Report non-security issues only when they are "
        "serious. For each finding, state the attack it enables concretely."
    ),
}


class UnparseableReview(Exception):
    """Claude answered, but not with a payload matching ReviewPayload."""


class ReviewServiceError(Exception):
    """A review failure worth surfacing with a specific status code."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _client(settings: Settings) -> anthropic.Anthropic:
    """Build the Anthropic client, honouring an optional LLM-gateway base URL."""
    kwargs: dict = {}

    # A blank key means "let the SDK resolve it" (env var or `ant auth login`).
    if settings.anthropic_api_key:
        kwargs["api_key"] = settings.anthropic_api_key
    if settings.anthropic_base_url:
        kwargs["base_url"] = settings.anthropic_base_url

    headers = {"anthropic-version": "2023-06-01"}
    if settings.anthropic_subscription_key:
        headers["Ocp-Apim-Subscription-Key"] = settings.anthropic_subscription_key
    kwargs["default_headers"] = headers

    return anthropic.Anthropic(**kwargs)


def _openai_client(settings: Settings):
    """Build the OpenAI client. Blank key/base_url let the SDK resolve its own
    defaults (OPENAI_API_KEY env var, api.openai.com)."""
    import openai

    kwargs: dict = {}
    if settings.openai_api_key:
        kwargs["api_key"] = settings.openai_api_key
    if settings.openai_base_url:
        kwargs["base_url"] = settings.openai_base_url
    return openai.OpenAI(**kwargs)


def _metadata_section(pr: PRMetadata) -> str:
    return (
        "<pr_metadata>\n"
        f"repository: {pr.owner}/{pr.repo}\n"
        f"pull request: #{pr.number}\n"
        f"title: {pr.title}\n"
        f"author: {pr.author or 'unknown'}\n"
        f"base branch: {pr.base_ref or 'unknown'}\n"
        f"description:\n{(pr.body or '(no description provided)').strip()}\n"
        "</pr_metadata>"
    )


def _context_section(
    context: list[ContextFile], skipped: list[SkippedFile]
) -> str:
    parts = ["<context_files>"]
    if not context:
        parts.append("(no base-branch context available for this PR)")
    for file in context:
        parts.append(f'<file path="{file.path}">\n{file.content}\n</file>')
    if skipped:
        omitted = ", ".join(f"{s.path} ({s.reason.value})" for s in skipped)
        parts.append(f"<omitted>{omitted}</omitted>")
    parts.append("</context_files>")
    return "\n".join(parts)


def _diff_section(files: list[ChangedFile]) -> str:
    parts = ["<diff>"]
    for file in files:
        header = (
            f'<file path="{file.path}" change_type="{file.change_type.value}" '
            f'additions="{file.additions}" deletions="{file.deletions}"'
        )
        if file.previous_path:
            header += f' previous_path="{file.previous_path}"'
        header += ">"

        if file.patch is None:
            body = "(no patch available — binary file or diff too large)"
        elif len(file.patch) > _MAX_PATCH_CHARS:
            body = file.patch[:_MAX_PATCH_CHARS] + "\n(patch truncated)"
        else:
            body = file.patch

        parts.append(f"{header}\n{body}\n</file>")
    parts.append("</diff>")
    return "\n".join(parts)


def build_prompt_blocks(
    pr: PRMetadata,
    files: list[ChangedFile],
    context: list[ContextFile],
    skipped: list[SkippedFile],
    tone: ReviewTone = ReviewTone.strict,
) -> list[dict]:
    """User content blocks: bulky PR material first (cached), task last.

    The cache breakpoint sits after the PR material so that re-reviewing the
    same PR under a different tone reuses the prefix instead of busting it.
    """
    pr_material = "\n\n".join(
        [
            _metadata_section(pr),
            _context_section(context, skipped),
            _diff_section(files),
        ]
    )
    return [
        {
            "type": "text",
            "text": pr_material,
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": (
                f"<tone>\n{TONE_INSTRUCTIONS[tone]}\n</tone>\n\n"
                "Review this pull request now."
            ),
        },
    ]


def _call_anthropic(blocks: list[dict], settings: Settings) -> ReviewPayload:
    client = _client(settings)
    # Streaming, not messages.parse(): the SDK refuses a non-streaming request
    # whose max_tokens implies it could run past 10 minutes, and reviews of
    # large PRs need the headroom. stream() takes the same output_format, so
    # the response is still schema-validated.
    with client.messages.stream(
        model=settings.anthropic_model,
        max_tokens=settings.anthropic_max_tokens,
        system=[
            {
                "type": "text",
                "text": SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": blocks}],
        # Sonnet 5 rejects budget_tokens; adaptive + effort is the current API.
        thinking={"type": "adaptive"},
        output_config={"effort": settings.anthropic_effort},
        output_format=ReviewPayload,
    ) as stream:
        response = stream.get_final_message()

    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason == "refusal":
        raise ReviewServiceError(
            422, "Claude declined to review this pull request."
        )
    if stop_reason == "max_tokens":
        # Truncated mid-JSON, so parsed_output is None. Retrying would hit the
        # same ceiling and bill for it again, so fail with actionable advice.
        # Adaptive thinking spends from the same budget, which is why a large
        # PR at high effort can exhaust it.
        raise ReviewServiceError(
            502,
            "The review was cut off at the output limit. Raise REVIEW_MAX_TOKENS "
            "or lower REVIEW_EFFORT, then try again.",
        )

    usage = getattr(response, "usage", None)
    if usage is not None:
        logger.info(
            "review generated: input=%s cache_read=%s output=%s",
            getattr(usage, "input_tokens", None),
            getattr(usage, "cache_read_input_tokens", None),
            getattr(usage, "output_tokens", None),
        )

    parsed = response.parsed_output
    if parsed is None:
        raise UnparseableReview("response carried no parsed output")
    return parsed


def _call_openai(blocks: list[dict], settings: Settings) -> ReviewPayload:
    """OpenAI has no cache_control or adaptive-thinking equivalent, so the two
    cached/uncached blocks just get concatenated into one input string."""
    client = _openai_client(settings)
    combined_input = "\n\n".join(block["text"] for block in blocks)

    response = client.responses.parse(
        model=settings.openai_model,
        instructions=SYSTEM_PROMPT,
        input=combined_input,
        text_format=ReviewPayload,
    )

    if response.status == "incomplete":
        reason = getattr(response.incomplete_details, "reason", None)
        raise ReviewServiceError(
            502,
            "The review was cut off at the output limit "
            f"({reason or 'unknown reason'}). Try again.",
        )

    parsed = response.output_parsed
    if parsed is None:
        raise UnparseableReview("response carried no parsed output")
    return parsed


def generate_review(
    pr: PRMetadata,
    files: list[ChangedFile],
    context: list[ContextFile],
    skipped: list[SkippedFile],
    settings: Settings,
    tone: ReviewTone = ReviewTone.strict,
) -> ReviewPayload:
    """Ask the configured LLM for a structured review, retrying once on a bad payload."""
    blocks = build_prompt_blocks(pr, files, context, skipped, tone)

    if settings.review_provider == "openai":
        import openai as sdk

        call, label = _call_openai, "OpenAI"
    else:
        sdk = anthropic
        call, label = _call_anthropic, "Claude"

    try:
        return call(blocks, settings)
    except (ValidationError, UnparseableReview):
        logger.warning("%s returned an unparseable review; retrying once", label)
    except sdk.AuthenticationError as exc:
        raise ReviewServiceError(
            500, f"The server's {label} credentials are missing or invalid"
        ) from exc
    except sdk.RateLimitError as exc:
        raise ReviewServiceError(
            429, f"{label} is rate limited right now — try again shortly"
        ) from exc
    except sdk.APIConnectionError as exc:
        raise ReviewServiceError(504, f"Could not reach the {label} API") from exc
    except sdk.APIStatusError as exc:
        raise ReviewServiceError(502, f"The {label} API returned an error") from exc

    try:
        return call(blocks, settings)
    except (ValidationError, UnparseableReview) as exc:
        raise ReviewServiceError(
            502, "The review did not match the expected schema"
        ) from exc
    except sdk.APIError as exc:
        raise ReviewServiceError(502, f"The {label} API returned an error") from exc
