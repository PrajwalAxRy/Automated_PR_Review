"""Minimal stand-ins for the PyGithub objects `github_service` touches."""

import base64

from github import GithubException, UnknownObjectException


class FakeFile:
    def __init__(
        self,
        filename: str,
        status: str = "modified",
        additions: int = 1,
        deletions: int = 0,
        patch: str | None = "@@ -1 +1 @@\n-a\n+b",
        previous_filename: str | None = None,
    ):
        self.filename = filename
        self.status = status
        self.additions = additions
        self.deletions = deletions
        self.changes = additions + deletions
        self.patch = patch
        self.previous_filename = previous_filename


class FakeContent:
    """A blob. Pass raw bytes; `encoding` mimics GitHub's base64/none split."""

    def __init__(self, raw: bytes, encoding: str = "base64", size: int | None = None):
        self.encoding = encoding
        self.size = len(raw) if size is None else size
        self._raw = raw

    @property
    def decoded_content(self) -> bytes:
        if self.encoding != "base64":
            raise AssertionError("unsupported encoding")
        return base64.b64decode(base64.b64encode(self._raw))


class FakeUser:
    def __init__(self, login: str):
        self.login = login


class FakeRef:
    def __init__(self, ref: str, sha: str):
        self.ref = ref
        self.sha = sha


class FakePR:
    def __init__(
        self,
        files: list[FakeFile],
        title: str = "Add a thing",
        body: str | None = "Does the thing.",
        base_sha: str = "base123",
        head_sha: str = "head456",
    ):
        self.title = title
        self.body = body
        self.user = FakeUser("octocat")
        self.state = "open"
        self.draft = False
        self.html_url = "https://github.com/octocat/hello/pull/1"
        self.base = FakeRef("main", base_sha)
        self.head = FakeRef("feature", head_sha)
        self._files = files

    def get_files(self):
        return self._files


class FakeRepo:
    """`contents` maps path -> FakeContent, or an Exception to raise."""

    def __init__(self, pr: FakePR, contents: dict | None = None):
        self._pr = pr
        self._contents = contents or {}
        self.requested: list[tuple[str, str]] = []

    def get_pull(self, number: int) -> FakePR:
        return self._pr

    def get_contents(self, path: str, ref: str):
        self.requested.append((path, ref))
        if path not in self._contents:
            raise UnknownObjectException(404, {"message": "Not Found"}, None)
        value = self._contents[path]
        if isinstance(value, Exception):
            raise value
        return value


class FakeGithub:
    def __init__(self, repo: FakeRepo | Exception):
        self._repo = repo

    def get_repo(self, full_name: str):
        if isinstance(self._repo, Exception):
            raise self._repo
        return self._repo


def text_content(text: str, **kwargs) -> FakeContent:
    return FakeContent(text.encode("utf-8"), **kwargs)


def github_error(status: int) -> GithubException:
    return GithubException(status, {"message": "boom"}, None)
