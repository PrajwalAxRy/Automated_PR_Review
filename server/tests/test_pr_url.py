import pytest

from services.github_service import PRServiceError, parse_pr_url


@pytest.mark.parametrize(
    "url,owner,repo,number",
    [
        ("https://github.com/octocat/hello/pull/1", "octocat", "hello", 1),
        ("https://github.com/octocat/hello/pull/42/", "octocat", "hello", 42),
        ("http://github.com/octocat/hello/pull/7", "octocat", "hello", 7),
        ("https://www.github.com/octocat/hello/pull/7", "octocat", "hello", 7),
        ("  https://github.com/octocat/hello/pull/7  ", "octocat", "hello", 7),
        # .git suffix on the repo segment
        ("https://github.com/octocat/hello.git/pull/9", "octocat", "hello", 9),
        # dots, dashes and underscores are all legal in repo names
        ("https://github.com/a-b/c.d_e/pull/1234", "a-b", "c.d_e", 1234),
        # Copied straight from the browser, fragments and query params included
        ("https://github.com/o/r/pull/3?w=1", "o", "r", 3),
        ("https://github.com/o/r/pull/3#discussion_r123", "o", "r", 3),
    ],
)
def test_parses_valid_urls(url, owner, repo, number):
    ref = parse_pr_url(url)
    assert (ref.owner, ref.repo, ref.number) == (owner, repo, number)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a url",
        "github.com/o/r/pull/1",  # no scheme
        "https://github.com/octocat/hello",  # no /pull
        "https://github.com/octocat/hello/pulls/1",
        "https://github.com/octocat/hello/pull/",
        "https://github.com/octocat/hello/pull/abc",
        "https://github.com/octocat/hello/pull/1/files",
        "https://github.com/octocat/hello/issues/1",
    ],
)
def test_rejects_malformed_urls(url):
    with pytest.raises(PRServiceError) as exc:
        parse_pr_url(url)
    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    "url",
    [
        # Look-alike and internal hosts must not be reachable (SSRF guard).
        "https://gitlab.com/o/r/pull/1",
        "https://github.com.evil.test/o/r/pull/1",
        "https://evil.test/github.com/o/r/pull/1",
        "https://localhost/o/r/pull/1",
        "https://127.0.0.1/o/r/pull/1",
        "https://169.254.169.254/o/r/pull/1",
        "https://api.github.com/o/r/pull/1",
        "file:///etc/passwd",
        # Credentials in the netloc must not smuggle a different host past the check.
        "https://github.com@evil.test/o/r/pull/1",
    ],
)
def test_rejects_non_github_hosts(url):
    with pytest.raises(PRServiceError) as exc:
        parse_pr_url(url)
    assert exc.value.status_code == 400
