"""Fetch a pull request's diff plus the base-branch source of each changed file.

Everything here is synchronous (PyGithub is a blocking client); the routes that
call it are declared with ``def`` so FastAPI runs them in a threadpool.
"""

import logging
import re
from urllib.parse import urlparse

from github import Auth, Github, GithubException, UnknownObjectException
from github.ContentFile import ContentFile
from github.PullRequest import PullRequest

from core.config import Settings
from models.schemas import (
    ChangedFile,
    ChangeType,
    ContextFile,
    PRMetadata,
    PRRef,
    SkippedFile,
    SkipReason,
)

logger = logging.getLogger(__name__)

# Only real github.com PRs — refuse anything else so a crafted URL can't point
# the server at an internal host (SSRF).
ALLOWED_HOSTS = {"github.com", "www.github.com"}
_PR_PATH = re.compile(
    r"^/(?P<owner>[A-Za-z0-9._-]+)/(?P<repo>[A-Za-z0-9._-]+?)(?:\.git)?"
    r"/pull/(?P<number>\d+)/?$"
)

# Change types where the base branch has no prior version of the file.
_NO_BASE_VERSION = {ChangeType.added, ChangeType.copied}


class PRServiceError(Exception):
    """A failure worth surfacing to the caller with a specific status code."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def parse_pr_url(pr_url: str) -> PRRef:
    """Turn a GitHub PR URL into ``owner/repo#number``, or raise a 400."""
    candidate = (pr_url or "").strip()
    if not candidate:
        raise PRServiceError(400, "Pull request URL is required")

    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"}:
        raise PRServiceError(400, "Pull request URL must start with http:// or https://")
    # netloc carries any user:pass@ or :port — hostname is just the host.
    if (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
        raise PRServiceError(400, "Only github.com pull request URLs are supported")

    match = _PR_PATH.match(parsed.path)
    if not match:
        raise PRServiceError(
            400,
            "Expected a URL like https://github.com/{owner}/{repo}/pull/{number}",
        )

    return PRRef(
        owner=match["owner"],
        repo=match["repo"],
        number=int(match["number"]),
    )


def _client(token: str) -> Github:
    return Github(auth=Auth.Token(token))


def _change_type(status: str) -> ChangeType:
    try:
        return ChangeType(status)
    except ValueError:
        # GitHub occasionally adds statuses; don't fail the whole review over it.
        logger.warning("Unrecognized file status from GitHub: %s", status)
        return ChangeType.changed


def _metadata(ref: PRRef, pr: PullRequest) -> PRMetadata:
    return PRMetadata(
        owner=ref.owner,
        repo=ref.repo,
        number=ref.number,
        title=pr.title,
        body=pr.body,
        author=pr.user.login if pr.user else None,
        state=pr.state,
        draft=bool(pr.draft),
        html_url=pr.html_url,
        base_ref=pr.base.ref,
        base_sha=pr.base.sha,
        head_sha=pr.head.sha,
    )


def _decode(content: ContentFile) -> str | None:
    """UTF-8 text of a blob, or ``None`` when it is binary or unreadable."""
    if content.encoding not in ("base64", None):
        # "none" is what GitHub returns for blobs it won't inline (>1MB).
        return None
    try:
        raw = content.decoded_content
    except (GithubException, AssertionError, ValueError):
        return None
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _fetch_context(
    repo,
    files: list[ChangedFile],
    base_sha: str,
    settings: Settings,
) -> tuple[list[ContextFile], list[SkippedFile]]:
    """Pull each changed file's base-branch source, within the configured caps."""
    context: list[ContextFile] = []
    skipped: list[SkippedFile] = []
    total_bytes = 0

    for changed in files:
        if changed.change_type is ChangeType.removed:
            # The file is gone on the head branch; the diff is the whole story.
            skipped.append(SkippedFile(path=changed.path, reason=SkipReason.removed))
            continue
        if changed.change_type in _NO_BASE_VERSION:
            # No prior version exists — the patch already carries full content.
            skipped.append(SkippedFile(path=changed.path, reason=SkipReason.not_found))
            continue

        if len(context) >= settings.max_context_files:
            skipped.append(
                SkippedFile(path=changed.path, reason=SkipReason.budget_exhausted)
            )
            continue

        # Renames move the file, so the base branch still holds the old path.
        base_path = changed.previous_path or changed.path

        try:
            content = repo.get_contents(base_path, ref=base_sha)
        except UnknownObjectException:
            skipped.append(
                SkippedFile(path=changed.path, reason=SkipReason.not_found)
            )
            continue
        except GithubException:
            logger.warning("Could not fetch base content for %s", base_path)
            skipped.append(
                SkippedFile(path=changed.path, reason=SkipReason.fetch_failed)
            )
            continue

        if isinstance(content, list):
            # The path resolved to a directory — nothing to use as file context.
            skipped.append(
                SkippedFile(path=changed.path, reason=SkipReason.fetch_failed)
            )
            continue

        if content.size > settings.max_context_file_bytes:
            skipped.append(SkippedFile(path=changed.path, reason=SkipReason.too_large))
            continue

        text = _decode(content)
        if text is None:
            skipped.append(SkippedFile(path=changed.path, reason=SkipReason.binary))
            continue

        size = len(text.encode("utf-8"))
        if total_bytes + size > settings.max_context_total_bytes:
            skipped.append(
                SkippedFile(path=changed.path, reason=SkipReason.budget_exhausted)
            )
            continue

        total_bytes += size
        context.append(ContextFile(path=changed.path, content=text, size=size))

    return context, skipped


def fetch_pr_context(
    pr_url: str, token: str, settings: Settings
) -> tuple[PRMetadata, list[ChangedFile], list[ContextFile], list[SkippedFile]]:
    """Resolve a PR URL to its metadata, diff, and base-branch context files."""
    ref = parse_pr_url(pr_url)
    client = _client(token)

    try:
        repo = client.get_repo(f"{ref.owner}/{ref.repo}")
        pr = repo.get_pull(ref.number)
        changed_files = [
            ChangedFile(
                path=f.filename,
                change_type=_change_type(f.status),
                additions=f.additions,
                deletions=f.deletions,
                changes=f.changes,
                previous_path=getattr(f, "previous_filename", None),
                patch=f.patch,
            )
            for f in pr.get_files()
        ]
        metadata = _metadata(ref, pr)
        context, skipped = _fetch_context(
            repo, changed_files, metadata.base_sha, settings
        )
    except UnknownObjectException as exc:
        raise PRServiceError(
            404,
            f"Could not find {ref.owner}/{ref.repo}#{ref.number} — check the URL "
            "and that your GitHub account can access this repository.",
        ) from exc
    except GithubException as exc:
        status = exc.status or 502
        if status == 401:
            raise PRServiceError(401, "GitHub rejected the session token") from exc
        if status == 403:
            raise PRServiceError(
                403, "GitHub denied access (rate limit or insufficient scope)"
            ) from exc
        raise PRServiceError(502, "GitHub API request failed") from exc

    return metadata, changed_files, context, skipped


_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<start>\d+)(?:,(?P<count>\d+))? @@")


def commentable_lines(patch: str | None) -> set[int]:
    """New-side line numbers a review comment may anchor to.

    GitHub only accepts a comment on a line inside one of the diff's hunks, and
    only on the added or context lines — not on a removed line, which has no
    position on the new side.
    """
    if not patch:
        return set()

    lines: set[int] = set()
    cursor = 0

    for raw in patch.splitlines():
        header = _HUNK_HEADER.match(raw)
        if header:
            cursor = int(header["start"])
            continue
        if cursor == 0:
            continue  # text before the first hunk header

        if raw.startswith("-"):
            continue  # removed: exists only on the base side
        if raw.startswith("\\"):
            continue  # "\ No newline at end of file"
        # Added ("+") and context (" ") lines both occupy a new-side line.
        lines.add(cursor)
        cursor += 1

    return lines


def post_review_comment(
    pr_url: str, path: str, line: int, body: str, token: str
) -> tuple[int, str | None]:
    """Post an inline review comment as the authenticated user.

    Returns ``(comment_id, html_url)``. Raises ``PRServiceError`` with a 400 when
    the target line is not part of the PR's diff, since GitHub would otherwise
    reject it with an opaque 422.
    """
    ref = parse_pr_url(pr_url)
    client = _client(token)

    try:
        repo = client.get_repo(f"{ref.owner}/{ref.repo}")
        pr = repo.get_pull(ref.number)

        target = next((f for f in pr.get_files() if f.filename == path), None)
        if target is None:
            raise PRServiceError(
                400, f"{path} is not part of {ref.owner}/{ref.repo}#{ref.number}"
            )

        allowed = commentable_lines(target.patch)
        if not allowed:
            raise PRServiceError(
                400,
                f"{path} has no diff to comment on (binary file, or the diff was "
                "too large for GitHub to return).",
            )
        if line not in allowed:
            raise PRServiceError(
                400,
                f"Line {line} of {path} is not part of this pull request's diff. "
                "GitHub only accepts comments on lines shown in the diff.",
            )

        comment = pr.create_review_comment(
            body=body,
            commit=repo.get_commit(pr.head.sha),
            path=path,
            line=line,
            side="RIGHT",
        )
    except UnknownObjectException as exc:
        raise PRServiceError(
            404, f"Could not find {ref.owner}/{ref.repo}#{ref.number}"
        ) from exc
    except GithubException as exc:
        status = exc.status or 502
        if status == 401:
            raise PRServiceError(401, "GitHub rejected the session token") from exc
        if status == 403:
            raise PRServiceError(
                403,
                "GitHub denied the comment — your token needs write access to "
                "this repository.",
            ) from exc
        if status == 422:
            raise PRServiceError(
                400, "GitHub rejected the comment position for this diff"
            ) from exc
        raise PRServiceError(502, "GitHub API request failed") from exc

    return comment.id, getattr(comment, "html_url", None)
