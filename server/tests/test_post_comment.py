import pytest

from services import github_service
from services.github_service import PRServiceError, commentable_lines
from tests.fakes import FakeFile, FakeGithub, FakePR, FakeRepo, github_error

PR_URL = "https://github.com/octocat/hello/pull/1"

PATCH = """@@ -1,3 +1,4 @@
 context_a
-gone
+added_one
+added_two
 context_b
@@ -20,2 +22,2 @@
 ctx
+later
"""


# --- hunk parsing -----------------------------------------------------------


def test_maps_hunks_to_new_side_line_numbers():
    assert commentable_lines(PATCH) == {1, 2, 3, 4, 22, 23}


def test_removed_lines_are_not_commentable():
    """A '-' line exists only on the base side, so it has no new-side number."""
    lines = commentable_lines("@@ -1,2 +1,1 @@\n-deleted\n kept\n")
    assert lines == {1}


def test_no_newline_marker_is_ignored():
    lines = commentable_lines("@@ -1,1 +1,1 @@\n+only\n\\ No newline at end of file")
    assert lines == {1}


def test_missing_patch_yields_nothing():
    assert commentable_lines(None) == set()
    assert commentable_lines("") == set()


def test_text_before_the_first_hunk_is_ignored():
    assert commentable_lines("diff --git a/x b/x\nindex 1..2\n") == set()


# --- posting ----------------------------------------------------------------


class FakeComment:
    def __init__(self, id=987):
        self.id = id
        self.html_url = "https://github.com/octocat/hello/pull/1#discussion_r987"


class RecordingPR(FakePR):
    def __init__(self, files, fail_with: Exception | None = None):
        super().__init__(files)
        self.created: list[dict] = []
        self._fail_with = fail_with

    def create_review_comment(self, **kwargs):
        if self._fail_with:
            raise self._fail_with
        self.created.append(kwargs)
        return FakeComment()


class RecordingRepo(FakeRepo):
    def get_commit(self, sha: str):
        return f"commit:{sha}"


@pytest.fixture
def fake_github(monkeypatch):
    def _install(repo):
        monkeypatch.setattr(
            github_service, "_client", lambda token: FakeGithub(repo)
        )
        return repo

    return _install


def _repo(files, fail_with=None) -> RecordingRepo:
    return RecordingRepo(RecordingPR(files, fail_with), {})


def test_posts_the_comment_with_the_head_commit_and_right_side(fake_github):
    repo = fake_github(_repo([FakeFile("src/app.py", patch=PATCH)]))

    comment_id, html_url = github_service.post_review_comment(
        PR_URL, "src/app.py", 3, "Consider the empty case.", "tok"
    )

    assert comment_id == 987
    assert html_url.endswith("#discussion_r987")

    sent = repo._pr.created[0]
    assert sent["path"] == "src/app.py"
    assert sent["line"] == 3
    assert sent["side"] == "RIGHT"
    assert sent["body"] == "Consider the empty case."
    # Must anchor to the PR's head commit, not the base.
    assert sent["commit"] == "commit:head456"


def test_rejects_a_line_outside_the_diff(fake_github):
    repo = fake_github(_repo([FakeFile("src/app.py", patch=PATCH)]))

    with pytest.raises(PRServiceError) as exc:
        github_service.post_review_comment(
            PR_URL, "src/app.py", 500, "nope", "tok"
        )

    assert exc.value.status_code == 400
    assert "not part of this pull request's diff" in exc.value.detail
    assert repo._pr.created == []  # never reached GitHub


def test_rejects_a_file_not_in_the_pr(fake_github):
    repo = fake_github(_repo([FakeFile("src/app.py", patch=PATCH)]))

    with pytest.raises(PRServiceError) as exc:
        github_service.post_review_comment(PR_URL, "other.py", 1, "hi", "tok")

    assert exc.value.status_code == 400
    assert "not part of" in exc.value.detail
    assert repo._pr.created == []


def test_rejects_a_file_with_no_patch(fake_github):
    fake_github(_repo([FakeFile("logo.png", patch=None)]))

    with pytest.raises(PRServiceError) as exc:
        github_service.post_review_comment(PR_URL, "logo.png", 1, "hi", "tok")

    assert exc.value.status_code == 400
    assert "no diff to comment on" in exc.value.detail


def test_rejects_a_non_github_url(fake_github):
    fake_github(_repo([FakeFile("a.py", patch=PATCH)]))

    with pytest.raises(PRServiceError) as exc:
        github_service.post_review_comment(
            "https://evil.test/o/r/pull/1", "a.py", 1, "hi", "tok"
        )

    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    "github_status,expected",
    [(401, 401), (403, 403), (422, 400), (500, 502)],
)
def test_github_failures_map_to_sensible_statuses(
    fake_github, github_status, expected
):
    fake_github(
        _repo([FakeFile("a.py", patch=PATCH)], fail_with=github_error(github_status))
    )

    with pytest.raises(PRServiceError) as exc:
        github_service.post_review_comment(PR_URL, "a.py", 1, "hi", "tok")

    assert exc.value.status_code == expected


# --- the route --------------------------------------------------------------


def test_endpoint_requires_authentication(client, fake_github):
    fake_github(_repo([FakeFile("a.py", patch=PATCH)]))

    response = client.post(
        "/pr/comments",
        json={"pr_url": PR_URL, "file": "a.py", "line": 1, "comment": "hi"},
    )

    assert response.status_code == 401


def test_endpoint_posts_and_returns_the_comment(authed_client, fake_github):
    fake_github(_repo([FakeFile("src/app.py", patch=PATCH)]))

    response = authed_client.post(
        "/pr/comments",
        json={
            "pr_url": PR_URL,
            "file": "src/app.py",
            "line": 3,
            "comment": "Consider the empty case.",
        },
    )

    assert response.status_code == 201
    assert response.json() == {
        "id": 987,
        "html_url": "https://github.com/octocat/hello/pull/1#discussion_r987",
        "file": "src/app.py",
        "line": 3,
    }


def test_endpoint_surfaces_an_invalid_line_as_400(authed_client, fake_github):
    fake_github(_repo([FakeFile("src/app.py", patch=PATCH)]))

    response = authed_client.post(
        "/pr/comments",
        json={"pr_url": PR_URL, "file": "src/app.py", "line": 999, "comment": "x"},
    )

    assert response.status_code == 400
    assert "not part of this pull request's diff" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"pr_url": PR_URL, "file": "a.py", "line": 0, "comment": "x"},  # line < 1
        {"pr_url": PR_URL, "file": "a.py", "line": 1, "comment": ""},  # empty body
        {"pr_url": PR_URL, "file": "a.py", "line": 1},  # missing comment
        {"file": "a.py", "line": 1, "comment": "x"},  # missing pr_url
    ],
)
def test_endpoint_validates_its_payload(authed_client, body):
    assert authed_client.post("/pr/comments", json=body).status_code == 422
