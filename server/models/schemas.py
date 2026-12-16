from enum import Enum

from pydantic import BaseModel, Field


class GitHubUser(BaseModel):
    """The subset of GitHub's /user payload the frontend actually renders."""

    login: str
    id: int
    name: str | None = None
    avatar_url: str | None = None
    html_url: str | None = None


class MessageResponse(BaseModel):
    message: str


# --- PR analysis ------------------------------------------------------------


class ReviewTone(str, Enum):
    strict = "strict"
    junior_friendly = "junior_friendly"
    security_focused = "security_focused"


class PRAnalysisRequest(BaseModel):
    pr_url: str = Field(
        ...,
        description="Full GitHub pull request URL, e.g. https://github.com/o/r/pull/1",
    )
    tone: ReviewTone = ReviewTone.strict


class PRRef(BaseModel):
    """Identifies the pull request a URL resolved to."""

    owner: str
    repo: str
    number: int


class PRMetadata(BaseModel):
    owner: str
    repo: str
    number: int
    title: str
    body: str | None = None
    author: str | None = None
    state: str
    draft: bool = False
    html_url: str | None = None
    base_ref: str | None = None
    base_sha: str
    head_sha: str


class ChangeType(str, Enum):
    added = "added"
    modified = "modified"
    removed = "removed"
    renamed = "renamed"
    copied = "copied"
    changed = "changed"
    unchanged = "unchanged"


class ChangedFile(BaseModel):
    """One entry from the PR's file list, with its unified diff hunk."""

    path: str
    change_type: ChangeType
    additions: int = 0
    deletions: int = 0
    changes: int = 0
    previous_path: str | None = None
    # GitHub omits the patch for binary files and very large diffs.
    patch: str | None = None


class ContextFile(BaseModel):
    """Full base-branch source of a changed file, for surrounding context."""

    path: str
    content: str
    size: int


class SkipReason(str, Enum):
    binary = "binary"
    removed = "removed"
    too_large = "too_large"
    budget_exhausted = "budget_exhausted"
    not_found = "not_found"
    fetch_failed = "fetch_failed"


class SkippedFile(BaseModel):
    path: str
    reason: SkipReason


# --- AI review --------------------------------------------------------------


class RiskType(str, Enum):
    security = "security"
    logic = "logic"
    performance = "performance"
    style = "style"
    testing = "testing"
    maintainability = "maintainability"


class FileOverview(BaseModel):
    """One row of the context map: what changed in this file and why."""

    path: str
    change_type: str
    description: str


class ReviewComment(BaseModel):
    file: str
    line: int
    risk_type: RiskType
    comment: str


class ReviewPayload(BaseModel):
    """The schema Claude is constrained to produce via structured outputs."""

    summary: str
    files_changed_overview: list[FileOverview]
    review_comments: list[ReviewComment]


class PRAnalysisResponse(BaseModel):
    """PR metadata + diff + base-branch context + the generated review."""

    pr: PRMetadata
    files: list[ChangedFile]
    context_neighborhood: list[ContextFile]
    skipped_context: list[SkippedFile] = []
    review: ReviewPayload | None = None


# --- posting comments back to GitHub ----------------------------------------


class PostCommentRequest(BaseModel):
    pr_url: str
    file: str
    line: int = Field(..., ge=1)
    comment: str = Field(..., min_length=1)


class PostCommentResponse(BaseModel):
    id: int
    html_url: str | None = None
    file: str
    line: int
