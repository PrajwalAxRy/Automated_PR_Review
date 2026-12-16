"""Live GitHub API checks — opt-in, not part of the default suite.

These validate that the assumptions `github_service` makes about PyGithub and
the GitHub REST API still hold. Run with a real token:

    GITHUB_INTEGRATION_TOKEN=$(gh auth token) .venv/bin/python -m pytest \
        tests/test_github_integration.py -q

They hit public repositories read-only and burn a handful of API calls.
"""

import os

import pytest

from core.config import Settings
from models.schemas import ChangeType, SkipReason
from services.github_service import fetch_pr_context

TOKEN = os.environ.get("GITHUB_INTEGRATION_TOKEN")

pytestmark = pytest.mark.skipif(
    not TOKEN, reason="set GITHUB_INTEGRATION_TOKEN to run live GitHub tests"
)


def test_single_file_pr_yields_metadata_diff_and_context():
    metadata, files, context, skipped = fetch_pr_context(
        "https://github.com/psf/requests/pull/7609", TOKEN, Settings()
    )

    assert (metadata.owner, metadata.repo, metadata.number) == (
        "psf",
        "requests",
        7609,
    )
    assert metadata.base_ref == "main"
    assert len(metadata.base_sha) == 40
    assert len(metadata.head_sha) == 40

    assert len(files) == 1
    assert files[0].path == ".github/workflows/lock-issues.yml"
    assert files[0].change_type is ChangeType.modified
    assert files[0].patch and files[0].patch.startswith("@@")

    assert [c.path for c in context] == [".github/workflows/lock-issues.yml"]
    assert "Lock Threads" in context[0].content
    assert skipped == []


def test_github_reports_a_file_rename_as_add_plus_remove():
    """GitHub only reports `renamed` when it detects similarity — not always.

    Both halves are correctly skipped for context: the removed file has no head
    version, and the added file's full content is already in its patch.
    """
    _, files, context, skipped = fetch_pr_context(
        "https://github.com/octocat/Hello-World/pull/11049", TOKEN, Settings()
    )

    assert {f.change_type for f in files} == {ChangeType.added, ChangeType.removed}
    assert context == []
    assert {s.reason for s in skipped} == {SkipReason.removed, SkipReason.not_found}


def test_caps_are_enforced_against_a_real_multi_file_pr():
    url = "https://github.com/psf/requests/pull/7573"

    _, files, context, _ = fetch_pr_context(url, TOKEN, Settings())
    assert len(files) == 10
    assert context, "default caps should admit at least one context file"

    tight = Settings(max_context_files=1, max_context_file_bytes=50_000)
    _, _, tight_context, tight_skipped = fetch_pr_context(url, TOKEN, tight)
    assert len(tight_context) <= 1
    assert tight_skipped
