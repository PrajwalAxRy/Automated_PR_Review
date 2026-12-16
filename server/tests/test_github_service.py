import pytest

from models.schemas import ChangeType, SkipReason
from services import github_service
from services.github_service import PRServiceError, fetch_pr_context
from tests.fakes import (
    FakeContent,
    FakeFile,
    FakeGithub,
    FakePR,
    FakeRepo,
    github_error,
    text_content,
)

PR_URL = "https://github.com/octocat/hello/pull/1"


@pytest.fixture
def patch_client(monkeypatch):
    """Swap the PyGithub client for a fake; returns the repo the service saw."""

    def _patch(repo_or_error):
        monkeypatch.setattr(
            github_service, "_client", lambda token: FakeGithub(repo_or_error)
        )
        return repo_or_error

    return _patch


def _fetch(settings):
    return fetch_pr_context(PR_URL, "gho_test_token", settings)


# --- metadata & diff --------------------------------------------------------


def test_returns_pr_metadata_and_diff(patch_client, settings):
    pr = FakePR([FakeFile("src/app.py", additions=3, deletions=1)])
    patch_client(FakeRepo(pr, {"src/app.py": text_content("print('hi')\n")}))

    metadata, files, context, skipped = _fetch(settings)

    assert (metadata.owner, metadata.repo, metadata.number) == ("octocat", "hello", 1)
    assert metadata.title == "Add a thing"
    assert metadata.body == "Does the thing."
    assert metadata.author == "octocat"
    assert metadata.base_ref == "main"
    assert metadata.base_sha == "base123"
    assert metadata.head_sha == "head456"

    assert len(files) == 1
    assert files[0].path == "src/app.py"
    assert files[0].change_type is ChangeType.modified
    assert files[0].additions == 3
    assert files[0].deletions == 1
    assert files[0].patch.startswith("@@")

    assert [c.path for c in context] == ["src/app.py"]
    assert context[0].content == "print('hi')\n"
    assert skipped == []


def test_context_is_read_from_the_base_sha(patch_client, settings):
    repo = patch_client(
        FakeRepo(FakePR([FakeFile("a.py")]), {"a.py": text_content("x = 1\n")})
    )

    _fetch(settings)

    assert repo.requested == [("a.py", "base123")]


def test_unknown_file_status_does_not_break_the_fetch(patch_client, settings):
    patch_client(FakeRepo(FakePR([FakeFile("a.py", status="future_status")]), {}))

    _, files, _, _ = _fetch(settings)

    assert files[0].change_type is ChangeType.changed


def test_renamed_file_reads_context_from_its_old_path(patch_client, settings):
    pr = FakePR(
        [FakeFile("new.py", status="renamed", previous_filename="old.py")]
    )
    repo = patch_client(FakeRepo(pr, {"old.py": text_content("legacy\n")}))

    _, files, context, skipped = _fetch(settings)

    assert repo.requested == [("old.py", "base123")]
    assert files[0].previous_path == "old.py"
    # Context is keyed by the *new* path so the LLM can match it to the diff.
    assert [c.path for c in context] == ["new.py"]
    assert skipped == []


# --- skip rules -------------------------------------------------------------


def test_removed_files_are_skipped(patch_client, settings):
    patch_client(FakeRepo(FakePR([FakeFile("gone.py", status="removed")]), {}))

    _, _, context, skipped = _fetch(settings)

    assert context == []
    assert [(s.path, s.reason) for s in skipped] == [("gone.py", SkipReason.removed)]


def test_added_files_are_skipped_without_calling_github(patch_client, settings):
    """An added file has no base version — the patch already has full content."""
    repo = patch_client(FakeRepo(FakePR([FakeFile("new.py", status="added")]), {}))

    _, _, context, skipped = _fetch(settings)

    assert context == []
    assert repo.requested == []  # no wasted 404 round-trip
    assert skipped[0].reason is SkipReason.not_found


def test_binary_files_are_skipped(patch_client, settings):
    pr = FakePR([FakeFile("logo.png"), FakeFile("ok.py")])
    patch_client(
        FakeRepo(
            pr,
            {
                "logo.png": FakeContent(b"\x89PNG\r\n\x00\x1a\n"),
                "ok.py": text_content("fine\n"),
            },
        )
    )

    _, _, context, skipped = _fetch(settings)

    assert [c.path for c in context] == ["ok.py"]
    assert [(s.path, s.reason) for s in skipped] == [("logo.png", SkipReason.binary)]


def test_invalid_utf8_is_treated_as_binary(patch_client, settings):
    patch_client(FakeRepo(FakePR([FakeFile("blob.dat")]), {"blob.dat": FakeContent(b"\xff\xfe\xfd")}))

    _, _, context, skipped = _fetch(settings)

    assert context == []
    assert skipped[0].reason is SkipReason.binary


def test_blobs_github_will_not_inline_are_skipped(patch_client, settings):
    """GitHub returns encoding='none' for blobs over ~1MB."""
    patch_client(
        FakeRepo(
            FakePR([FakeFile("huge.py")]),
            {"huge.py": FakeContent(b"x", encoding="none", size=10)},
        )
    )

    _, _, context, skipped = _fetch(settings)

    assert context == []
    assert skipped[0].reason is SkipReason.binary


def test_files_over_the_per_file_cap_are_skipped(patch_client, settings):
    settings.max_context_file_bytes = 10
    pr = FakePR([FakeFile("big.py"), FakeFile("small.py")])
    patch_client(
        FakeRepo(
            pr,
            {
                "big.py": text_content("x" * 50),
                "small.py": text_content("ok"),
            },
        )
    )

    _, _, context, skipped = _fetch(settings)

    assert [c.path for c in context] == ["small.py"]
    assert [(s.path, s.reason) for s in skipped] == [("big.py", SkipReason.too_large)]


def test_file_count_cap_is_enforced(patch_client, settings):
    settings.max_context_files = 2
    paths = [f"f{i}.py" for i in range(5)]
    patch_client(
        FakeRepo(
            FakePR([FakeFile(p) for p in paths]),
            {p: text_content("body\n") for p in paths},
        )
    )

    _, _, context, skipped = _fetch(settings)

    assert [c.path for c in context] == ["f0.py", "f1.py"]
    assert all(s.reason is SkipReason.budget_exhausted for s in skipped)
    assert len(skipped) == 3


def test_total_byte_budget_is_enforced(patch_client, settings):
    settings.max_context_total_bytes = 12
    paths = ["a.py", "b.py", "c.py"]
    patch_client(
        FakeRepo(
            FakePR([FakeFile(p) for p in paths]),
            {p: text_content("x" * 5) for p in paths},
        )
    )

    _, _, context, skipped = _fetch(settings)

    # 5 + 5 fits in 12; the third would reach 15, so it is dropped.
    assert [c.path for c in context] == ["a.py", "b.py"]
    assert [(s.path, s.reason) for s in skipped] == [
        ("c.py", SkipReason.budget_exhausted)
    ]


def test_context_size_is_reported_in_bytes_not_characters(patch_client, settings):
    patch_client(FakeRepo(FakePR([FakeFile("u.py")]), {"u.py": text_content("héllo")}))

    _, _, context, _ = _fetch(settings)

    assert context[0].content == "héllo"
    assert context[0].size == 6  # 5 chars, 6 UTF-8 bytes


def test_a_single_file_failure_does_not_fail_the_request(patch_client, settings):
    pr = FakePR([FakeFile("broken.py"), FakeFile("ok.py")])
    patch_client(
        FakeRepo(
            pr,
            {"broken.py": github_error(500), "ok.py": text_content("fine\n")},
        )
    )

    _, _, context, skipped = _fetch(settings)

    assert [c.path for c in context] == ["ok.py"]
    assert [(s.path, s.reason) for s in skipped] == [
        ("broken.py", SkipReason.fetch_failed)
    ]


def test_missing_base_file_is_reported_as_not_found(patch_client, settings):
    patch_client(FakeRepo(FakePR([FakeFile("ghost.py")]), {}))

    _, _, context, skipped = _fetch(settings)

    assert context == []
    assert skipped[0].reason is SkipReason.not_found


def test_directory_path_is_skipped(patch_client, settings):
    patch_client(FakeRepo(FakePR([FakeFile("pkg")]), {"pkg": [FakeContent(b"a")]}))

    _, _, context, skipped = _fetch(settings)

    assert context == []
    assert skipped[0].reason is SkipReason.fetch_failed


# --- error mapping ----------------------------------------------------------


def test_missing_repo_or_pr_maps_to_404(patch_client, settings):
    from github import UnknownObjectException

    patch_client(UnknownObjectException(404, {"message": "Not Found"}, None))

    with pytest.raises(PRServiceError) as exc:
        _fetch(settings)

    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "github_status,expected",
    [(401, 401), (403, 403), (500, 502), (502, 502)],
)
def test_github_errors_map_to_sensible_statuses(
    patch_client, settings, github_status, expected
):
    patch_client(github_error(github_status))

    with pytest.raises(PRServiceError) as exc:
        _fetch(settings)

    assert exc.value.status_code == expected


def test_invalid_url_is_rejected_before_any_github_call(patch_client, settings):
    patch_client(github_error(500))  # would blow up if reached

    with pytest.raises(PRServiceError) as exc:
        fetch_pr_context("https://evil.test/o/r/pull/1", "tok", settings)

    assert exc.value.status_code == 400
