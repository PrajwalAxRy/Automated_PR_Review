import pytest

from models.schemas import ReviewPayload
from services import github_service, review_service
from services.github_service import PRServiceError
from tests.fakes import FakeFile, FakeGithub, FakePR, FakeRepo, text_content

PR_URL = "https://github.com/octocat/hello/pull/1"

STUB_REVIEW = ReviewPayload(
    summary="Looks reasonable.",
    files_changed_overview=[
        {"path": "src/app.py", "change_type": "modified", "description": "Tweaks"}
    ],
    review_comments=[
        {
            "file": "src/app.py",
            "line": 1,
            "risk_type": "logic",
            "comment": "Check the empty case.",
        }
    ],
)


@pytest.fixture
def fake_github(monkeypatch):
    def _install(repo_or_error):
        monkeypatch.setattr(
            github_service, "_client", lambda token: FakeGithub(repo_or_error)
        )

    return _install


@pytest.fixture(autouse=True)
def stub_review(monkeypatch):
    """Router tests exercise wiring, not prompt quality — never call Claude."""
    calls = []

    def _generate(pr, files, context, skipped, settings, tone):
        calls.append((pr, files, context, skipped, settings, tone))
        return STUB_REVIEW

    monkeypatch.setattr(review_service, "generate_review", _generate)
    return calls


def test_analyze_requires_authentication(client, fake_github):
    fake_github(FakeRepo(FakePR([]), {}))

    response = client.post("/pr/analyze", json={"pr_url": PR_URL})

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"


def test_analyze_returns_the_full_payload(authed_client, fake_github):
    pr = FakePR(
        [
            FakeFile("src/app.py", additions=3, deletions=1),
            FakeFile("README.md", status="added"),
            FakeFile("old.txt", status="removed"),
        ]
    )
    fake_github(FakeRepo(pr, {"src/app.py": text_content("print('hi')\n")}))

    response = authed_client.post("/pr/analyze", json={"pr_url": PR_URL})

    assert response.status_code == 200
    body = response.json()

    assert body["pr"]["number"] == 1
    assert body["pr"]["title"] == "Add a thing"
    assert body["pr"]["base_sha"] == "base123"

    assert [f["path"] for f in body["files"]] == [
        "src/app.py",
        "README.md",
        "old.txt",
    ]
    assert body["files"][1]["change_type"] == "added"

    assert [c["path"] for c in body["context_neighborhood"]] == ["src/app.py"]
    assert body["context_neighborhood"][0]["content"] == "print('hi')\n"

    assert {s["path"]: s["reason"] for s in body["skipped_context"]} == {
        "README.md": "not_found",
        "old.txt": "removed",
    }


def test_analyze_rejects_a_non_github_url(authed_client, fake_github):
    fake_github(FakeRepo(FakePR([]), {}))

    response = authed_client.post(
        "/pr/analyze", json={"pr_url": "https://evil.test/o/r/pull/1"}
    )

    assert response.status_code == 400
    assert "github.com" in response.json()["detail"]


def test_analyze_requires_a_pr_url_field(authed_client):
    assert authed_client.post("/pr/analyze", json={}).status_code == 422


def test_analyze_propagates_service_errors(authed_client, monkeypatch):
    def boom(*args, **kwargs):
        raise PRServiceError(404, "Could not find octocat/hello#1")

    monkeypatch.setattr(github_service, "fetch_pr_context", boom)

    response = authed_client.post("/pr/analyze", json={"pr_url": PR_URL})

    assert response.status_code == 404
    assert response.json()["detail"] == "Could not find octocat/hello#1"


def test_analyze_respects_configured_caps(authed_client, fake_github, settings):
    settings.max_context_files = 1
    paths = ["a.py", "b.py"]
    fake_github(
        FakeRepo(
            FakePR([FakeFile(p) for p in paths]),
            {p: text_content("body\n") for p in paths},
        )
    )

    body = authed_client.post("/pr/analyze", json={"pr_url": PR_URL}).json()

    assert [c["path"] for c in body["context_neighborhood"]] == ["a.py"]
    assert body["skipped_context"] == [
        {"path": "b.py", "reason": "budget_exhausted"}
    ]


def test_analyze_includes_the_generated_review(authed_client, fake_github):
    fake_github(
        FakeRepo(
            FakePR([FakeFile("src/app.py")]), {"src/app.py": text_content("x = 1\n")}
        )
    )

    body = authed_client.post("/pr/analyze", json={"pr_url": PR_URL}).json()

    assert body["review"]["summary"] == "Looks reasonable."
    assert body["review"]["review_comments"][0]["risk_type"] == "logic"


def test_review_receives_the_fetched_diff_and_context(
    authed_client, fake_github, stub_review
):
    fake_github(
        FakeRepo(
            FakePR([FakeFile("src/app.py")]), {"src/app.py": text_content("x = 1\n")}
        )
    )

    authed_client.post("/pr/analyze", json={"pr_url": PR_URL})

    pr, files, context, skipped, _, _ = stub_review[0]
    assert pr.number == 1
    assert [f.path for f in files] == ["src/app.py"]
    assert [c.path for c in context] == ["src/app.py"]
    assert skipped == []


def test_review_failures_propagate_with_their_status(authed_client, fake_github, monkeypatch):
    from services.review_service import ReviewServiceError

    def boom(*args, **kwargs):
        raise ReviewServiceError(429, "Claude is rate limited right now")

    monkeypatch.setattr(review_service, "generate_review", boom)
    fake_github(FakeRepo(FakePR([FakeFile("a.py")]), {"a.py": text_content("x\n")}))

    response = authed_client.post("/pr/analyze", json={"pr_url": PR_URL})

    assert response.status_code == 429
    assert response.json()["detail"] == "Claude is rate limited right now"


def test_no_review_is_attempted_when_the_pr_fetch_fails(
    authed_client, fake_github, stub_review
):
    fake_github(FakeRepo(FakePR([]), {}))

    response = authed_client.post(
        "/pr/analyze", json={"pr_url": "https://evil.test/o/r/pull/1"}
    )

    assert response.status_code == 400
    assert stub_review == []  # no wasted LLM spend on a bad URL


def test_tone_is_forwarded_to_the_review_service(
    authed_client, fake_github, stub_review
):
    fake_github(FakeRepo(FakePR([FakeFile("a.py")]), {"a.py": text_content("x\n")}))

    authed_client.post(
        "/pr/analyze", json={"pr_url": PR_URL, "tone": "security_focused"}
    )

    assert stub_review[0][5].value == "security_focused"


def test_tone_defaults_to_strict_when_omitted(
    authed_client, fake_github, stub_review
):
    fake_github(FakeRepo(FakePR([FakeFile("a.py")]), {"a.py": text_content("x\n")}))

    authed_client.post("/pr/analyze", json={"pr_url": PR_URL})

    assert stub_review[0][5].value == "strict"


def test_an_unknown_tone_is_rejected(authed_client, fake_github):
    fake_github(FakeRepo(FakePR([]), {}))

    response = authed_client.post(
        "/pr/analyze", json={"pr_url": PR_URL, "tone": "sarcastic"}
    )

    assert response.status_code == 422
