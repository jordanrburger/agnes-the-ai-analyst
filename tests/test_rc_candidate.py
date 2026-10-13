from __future__ import annotations

import importlib
import io
import json
import re
import sys
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest

RC_DIR = Path(__file__).resolve().parent.parent / "scripts" / "rc"
if str(RC_DIR) not in sys.path:
    sys.path.insert(0, str(RC_DIR))

candidate = importlib.import_module("candidate")
gh_api = importlib.import_module("gh_api")

IMAGE = "ghcr.io/keboola/agnes-the-ai-analyst"
REPO = "keboola/agnes-the-ai-analyst"
TAG = "stable-2026.10.321"
DIGEST = "sha256:" + "d1" * 32
OTHER_DIGEST = "sha256:" + "ab" * 32
COMMIT = "5924b4466125cd0c77b98fb985d2f969860c63d9"
OTHER_COMMIT = "0" * 40
TAG_OBJECT = "7b3c1d77408453749718281d0a1eebdd71f6a992"
RUN_ID = "38317527230"
STAMP = f"1.5.1+2026.10.{RUN_ID}"


def _config(tag: str | None = TAG, commit: str | None = COMMIT, stamp: str | None = STAMP) -> dict:
    env = ["PATH=/usr/local/bin", "AGNES_TAG=rapid"]
    if stamp is not None:
        env.append(f"AGNES_VERSION={stamp}")
    if tag is not None:
        env.append(f"AGNES_BUILD_TAG={tag}")
    if commit is not None:
        env.append(f"AGNES_COMMIT_SHA={commit}")
    return {"architecture": "amd64", "os": "linux", "config": {"Env": env}}


def test_good_inputs_have_no_problems():
    assert candidate.problems(night="2026-10-02", tag=TAG, digest=DIGEST, commit=COMMIT) == []


@pytest.mark.parametrize(
    ("kwargs", "fragment"),
    [
        ({"night": "2026-10-2"}, "YYYY-MM-DD"),
        ({"night": "2026-02-30"}, "calendar date"),
        ({"night": "2026-10-02\nrun=true"}, "YYYY-MM-DD"),
        ({"night": "2026-10-02", "tag": "rapid"}, "stable-YYYY.MM.N"),
        ({"night": "2026-10-02", "tag": "dev-2026.10.3"}, "stable-YYYY.MM.N"),
        ({"night": "2026-10-02", "tag": "stable-2026.10.12345"}, "stable-YYYY.MM.N"),
        ({"night": "2026-10-02", "digest": "sha256:" + "D1" * 32}, "lowercase hex"),
        ({"night": "2026-10-02", "digest": "d1" * 32}, "sha256:"),
        ({"night": "2026-10-02", "commit": COMMIT[:7]}, "40-character"),
        ({"night": "2026-10-02", "commit": COMMIT.upper()}, "40-character"),
    ],
)
def test_malformed_inputs_are_named(kwargs, fragment):
    found = candidate.problems(**kwargs)
    assert len(found) == 1 and fragment in found[0]


def test_check_command_exits_1_on_a_bad_input(capsys):
    assert candidate.main(["check", "--night", "2026-10-02", "--tag", TAG, "--digest", DIGEST, "--commit", COMMIT]) == 0
    assert candidate.main(["check", "--night", "2026-10-02", "--digest", "sha256:x"]) == candidate.EXIT_INVALID
    assert capsys.readouterr().out.startswith("::error::candidate_digest")


def test_build_identity_from_a_single_platform_image():
    assert candidate.build_identity(_config()) == (TAG, COMMIT)


def test_build_identity_takes_the_last_value_like_the_image_does():
    image = _config()
    image["config"]["Env"].append("AGNES_BUILD_TAG=stable-2026.10.322")
    assert candidate.build_identity(image) == ("stable-2026.10.322", COMMIT)


def test_build_identity_from_a_multi_platform_index():
    assert candidate.build_identity({"linux/amd64": _config(), "linux/arm64": _config()}) == (TAG, COMMIT)
    with pytest.raises(candidate.CandidateError, match="different builds"):
        candidate.build_identity({"linux/amd64": _config(), "linux/arm64": _config(commit=OTHER_COMMIT)})


@pytest.mark.parametrize(
    ("image", "fragment"),
    [
        (_config(tag=None), "AGNES_BUILD_TAG None"),
        (_config(tag="unknown"), "AGNES_BUILD_TAG 'unknown'"),
        (_config(tag="sha-5924b44-rich"), "not a stable"),
        (_config(commit="unknown"), "AGNES_COMMIT_SHA 'unknown'"),
        ({"config": {}}, "AGNES_BUILD_TAG None"),
        ({}, "no config"),
        ([], "not a JSON object"),
    ],
)
def test_build_identity_refuses_an_image_that_does_not_name_a_stable_build(image, fragment):
    with pytest.raises(candidate.CandidateError, match=fragment):
        candidate.build_identity(image)


class FakeRunner:
    def __init__(self, answers: dict[tuple[str, str], object]):
        self.answers = answers
        self.commands: list[list[str]] = []

    def __call__(self, command):
        self.commands.append(list(command))
        assert command[:4] == ["docker", "buildx", "imagetools", "inspect"]
        reference, flag, template = command[4], command[5], command[6]
        assert flag == "--format"
        answer = self.answers[(reference, template)]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


def _registry(overrides: dict | None = None) -> tuple[candidate.Registry, FakeRunner]:
    answers = {
        (f"{IMAGE}:rapid", "{{json .Manifest}}"): {"digest": DIGEST, "mediaType": "x"},
        (f"{IMAGE}@{DIGEST}", "{{json .Image}}"): _config(),
        (f"{IMAGE}:{TAG}", "{{json .Manifest}}"): {"digest": DIGEST},
    }
    answers.update(overrides or {})
    runner = FakeRunner(answers)
    return candidate.Registry(runner), runner


def test_registry_reads_digests_like_promote_daily():
    registry, runner = _registry()
    assert registry.digest(f"{IMAGE}:rapid") == DIGEST
    assert runner.commands == [
        ["docker", "buildx", "imagetools", "inspect", f"{IMAGE}:rapid", "--format", "{{json .Manifest}}"]
    ]


@pytest.mark.parametrize("answer", ["not json", {"digest": "latest"}, ["x"]])
def test_registry_refuses_an_answer_without_a_digest(answer):
    registry, _ = _registry({(f"{IMAGE}:rapid", "{{json .Manifest}}"): answer})
    with pytest.raises(candidate.CandidateError):
        registry.digest(f"{IMAGE}:rapid")


def test_run_reports_a_failed_command_with_its_last_error_line():
    with pytest.raises(candidate.CandidateError, match="exit 3: second line"):
        candidate._run([sys.executable, "-c", "import sys; sys.stderr.write('first\\nsecond line\\n'); sys.exit(3)"])
    assert candidate._run([sys.executable, "-c", "print('ok')"]) == "ok\n"
    with pytest.raises(candidate.CandidateError, match="could not be started"):
        candidate._run(["/nonexistent/docker-binary"])


DEPRECATED = "deprecated-2026.10.321"


class FakeTags:
    def __init__(self, deprecated: set[str] | Exception = frozenset()):
        self.deprecated = deprecated
        self.asked: list[str] = []

    def exists(self, tag):
        self.asked.append(tag)
        if isinstance(self.deprecated, Exception):
            raise self.deprecated
        return tag in self.deprecated


class GhcrOpener:
    def __init__(self, manifest_status: int | Exception = 404, token_answer: object = None):
        self.manifest_status = manifest_status
        self.token_answer = {"token": "pull-t0ken"} if token_answer is None else token_answer
        self.requests: list = []

    def __call__(self, request, timeout_s):
        self.requests.append(request)
        url = urlsplit(request.full_url)
        assert url.netloc == "ghcr.io"
        if url.path == "/token":
            if isinstance(self.token_answer, Exception):
                raise self.token_answer
            return _Response(json.dumps(self.token_answer).encode())
        assert request.get_method() == "HEAD"
        if isinstance(self.manifest_status, Exception):
            raise self.manifest_status
        if self.manifest_status == 200:
            return _Response(b"")
        raise urllib.error.HTTPError(request.full_url, self.manifest_status, "x", {}, None)


def _ghcr(opener) -> candidate.RegistryTags:
    return candidate.RegistryTags(IMAGE, "octocat", "t0ken-value", 30, opener)


def test_the_rollback_marker_is_named_like_rollback_yml_names_it():
    assert candidate.deprecated_tag(TAG) == DEPRECATED


def test_registry_tags_ask_the_registry_like_promote_daily():
    opener = GhcrOpener(manifest_status=200)
    assert _ghcr(opener).exists(DEPRECATED) is True
    token_request, manifest_request = opener.requests
    assert urlsplit(token_request.full_url).query == (
        "scope=repository%3Akeboola%2Fagnes-the-ai-analyst%3Apull&service=ghcr.io"
    )
    assert token_request.headers["Authorization"].startswith("Basic ")
    assert manifest_request.full_url == f"https://ghcr.io/v2/keboola/agnes-the-ai-analyst/manifests/{DEPRECATED}"
    assert manifest_request.headers["Authorization"] == "Bearer pull-t0ken"
    assert "application/vnd.oci.image.index.v1+json" in manifest_request.headers["Accept"]


def test_only_a_404_proves_the_marker_is_absent():
    assert _ghcr(GhcrOpener(manifest_status=404)).exists(DEPRECATED) is False


@pytest.mark.parametrize(
    "opener",
    [
        GhcrOpener(manifest_status=401),
        GhcrOpener(manifest_status=500),
        GhcrOpener(manifest_status=TimeoutError()),
        GhcrOpener(token_answer={"errors": []}),
        GhcrOpener(token_answer=urllib.error.HTTPError("https://ghcr.io/token", 403, "x", {}, None)),
        GhcrOpener(token_answer=TimeoutError()),
    ],
)
def test_an_unknown_answer_about_the_marker_stops_the_freeze(opener):
    with pytest.raises(candidate.CandidateError) as raised:
        _ghcr(opener).exists(DEPRECATED)
    assert "t0ken" not in str(raised.value)


class FakeGitHub:
    def __init__(self, objects: dict[str, dict | list[dict]]):
        self.objects = objects
        self.paths: list[str] = []

    def get(self, path, params=None):
        self.paths.append(path)
        answer = self.objects[path]
        if isinstance(answer, list):
            return answer.pop(0) if len(answer) > 1 else answer[0]
        return answer


RUN_PATH = f"/repos/{REPO}/actions/runs/{RUN_ID}"
JOBS_PATH = f"{RUN_PATH}/jobs"


def _run(status: str = "completed", **overrides) -> dict:
    return {"path": ".github/workflows/release.yml", "head_sha": COMMIT, "status": status, **overrides}


def _jobs(smoke: str = "success") -> dict:
    return {"jobs": [{"name": "build-and-push", "conclusion": "success"}, {"name": "smoke-test", "conclusion": smoke}]}


def _tags(**overrides) -> FakeGitHub:
    objects = {
        f"/repos/{REPO}/git/ref/tags/{TAG}": {"object": {"type": "tag", "sha": TAG_OBJECT}},
        f"/repos/{REPO}/git/tags/{TAG_OBJECT}": {"object": {"type": "commit", "sha": COMMIT}},
        RUN_PATH: _run(),
        JOBS_PATH: _jobs(),
    }
    objects.update(overrides)
    return FakeGitHub(objects)


def test_an_annotated_tag_is_peeled_to_its_commit():
    assert candidate.tag_commit(_tags(), REPO, TAG) == COMMIT


def test_a_lightweight_tag_is_its_commit():
    github = _tags(**{f"/repos/{REPO}/git/ref/tags/{TAG}": {"object": {"type": "commit", "sha": COMMIT}}})
    assert candidate.tag_commit(github, REPO, TAG) == COMMIT


def test_a_tag_of_a_tree_or_a_loop_is_refused():
    tree = _tags(**{f"/repos/{REPO}/git/tags/{TAG_OBJECT}": {"object": {"type": "tree", "sha": COMMIT}}})
    with pytest.raises(candidate.CandidateError, match="not a commit"):
        candidate.tag_commit(tree, REPO, TAG)
    loop = _tags(**{f"/repos/{REPO}/git/tags/{TAG_OBJECT}": {"object": {"type": "tag", "sha": TAG_OBJECT}}})
    with pytest.raises(candidate.CandidateError, match="nested deeper"):
        candidate.tag_commit(loop, REPO, TAG)
    empty = _tags(**{f"/repos/{REPO}/git/ref/tags/{TAG}": {"message": "Not Found"}})
    with pytest.raises(candidate.CandidateError, match="no object"):
        candidate.tag_commit(empty, REPO, TAG)


NOW = datetime(2026, 10, 1, 22, 33, 12, 999, tzinfo=UTC)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _freeze(registry, github, night="2026-10-02", tags=None, clock=None, wait_s=600, poll_s=30):
    clock = FakeClock() if clock is None else clock
    return candidate.freeze(
        night=night,
        image=IMAGE,
        channel="rapid",
        repo=REPO,
        registry=registry,
        tags=FakeTags() if tags is None else tags,
        github=github,
        now=NOW,
        wait_s=wait_s,
        poll_s=poll_s,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )


def test_freeze_records_the_build_behind_rapid():
    registry, _ = _registry()
    frozen = _freeze(registry, _tags())
    assert frozen == candidate.Candidate(
        night="2026-10-02",
        candidate_tag=TAG,
        candidate_digest=DIGEST,
        candidate_commit=COMMIT,
        frozen_at="2026-10-01T22:33:12Z",
    )


def test_freeze_reads_the_channel_tag_once_and_the_build_by_its_digest():
    registry, runner = _registry()
    _freeze(registry, _tags())
    assert [command[4] for command in runner.commands] == [f"{IMAGE}:rapid", f"{IMAGE}@{DIGEST}", f"{IMAGE}:{TAG}"]


def test_freeze_refuses_when_the_stable_tag_is_another_build():
    registry, _ = _registry({(f"{IMAGE}:{TAG}", "{{json .Manifest}}"): {"digest": OTHER_DIGEST}})
    with pytest.raises(candidate.CandidateError, match="not freezing"):
        _freeze(registry, _tags())


def test_freeze_asks_for_the_rollback_marker_of_the_build_it_found():
    registry, _ = _registry()
    tags = FakeTags()
    _freeze(registry, _tags(), tags=tags)
    assert tags.asked == [DEPRECATED]


def test_freeze_refuses_a_build_a_rollback_marked_deprecated():
    registry, _ = _registry()
    github = _tags()
    with pytest.raises(candidate.CandidateError, match=f"carries :{DEPRECATED}"):
        _freeze(registry, github, tags=FakeTags({DEPRECATED}))
    assert github.paths == []


def test_freeze_stops_when_the_rollback_marker_cannot_be_read():
    registry, _ = _registry()
    with pytest.raises(candidate.CandidateError, match="could not confirm"):
        _freeze(registry, _tags(), tags=FakeTags(candidate.CandidateError("could not confirm")))


def test_freeze_refuses_when_the_git_tag_is_another_commit():
    registry, _ = _registry()
    github = _tags(**{f"/repos/{REPO}/git/tags/{TAG_OBJECT}": {"object": {"type": "commit", "sha": OTHER_COMMIT}}})
    with pytest.raises(candidate.CandidateError, match="points at 0000"):
        _freeze(registry, github)


def test_freeze_waits_for_the_release_run_of_the_build_behind_rapid_to_pass_its_smoke_test():
    registry, runner = _registry()
    github = _tags(**{RUN_PATH: [_run("in_progress"), _run("in_progress"), _run()]})
    clock = FakeClock()
    assert _freeze(registry, github, clock=clock).candidate_tag == TAG
    assert clock.sleeps == [30, 30]
    assert [command[4] for command in runner.commands].count(f"{IMAGE}:rapid") == 3
    assert github.paths.count(JOBS_PATH) == 1


def test_freeze_gives_up_when_the_release_run_does_not_finish_in_time():
    registry, _ = _registry()
    github = _tags(**{RUN_PATH: _run("in_progress")})
    clock = FakeClock()
    with pytest.raises(candidate.CandidateError, match=f"run {RUN_ID} of {TAG} has not finished within 90 s"):
        _freeze(registry, github, clock=clock, wait_s=90, poll_s=30)
    assert clock.sleeps == [30, 30, 30]
    assert f"/repos/{REPO}/git/ref/tags/{TAG}" not in github.paths


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({JOBS_PATH: _jobs(smoke="failure")}, "no smoke-test job that passed"),
        ({JOBS_PATH: {"jobs": []}}, "no smoke-test job that passed"),
        ({RUN_PATH: _run(head_sha=OTHER_COMMIT)}, "is not a .github/workflows/release.yml run"),
        ({RUN_PATH: _run(path=".github/workflows/image-rich.yml")}, "is not a .github/workflows/release.yml run"),
    ],
)
def test_freeze_refuses_a_build_its_release_run_does_not_vouch_for(overrides, fragment):
    registry, _ = _registry()
    with pytest.raises(candidate.CandidateError, match=fragment):
        _freeze(registry, _tags(**overrides))


@pytest.mark.parametrize("stamp", [f"1.5.1+2026.9.{RUN_ID}", STAMP])
def test_the_release_run_is_read_from_the_stamp_the_build_writes(stamp):
    assert candidate.build_run(_config(stamp=stamp)) == RUN_ID


@pytest.mark.parametrize("stamp", [None, "1.5.1", "1.5.1+2026.10.", "1.5.1+not-a-date.456"])
def test_freeze_refuses_a_build_that_names_no_release_run(stamp):
    registry, _ = _registry({(f"{IMAGE}@{DIGEST}", "{{json .Image}}"): _config(stamp=stamp)})
    with pytest.raises(candidate.CandidateError, match="AGNES_VERSION"):
        _freeze(registry, _tags())


@pytest.mark.parametrize("night", ["2026-10-02", "2026-10-01", "2026-09-15"])
def test_freeze_takes_tonight_or_an_earlier_night(night):
    registry, _ = _registry()
    assert _freeze(registry, _tags(), night=night).night == night


@pytest.mark.parametrize("night", ["2026-10-03", "2026-10-05"])
def test_freeze_refuses_a_night_that_has_not_started_before_reading_anything(night):
    registry, runner = _registry()
    with pytest.raises(candidate.CandidateError, match="has not started yet"):
        _freeze(registry, _tags(), night=night)
    assert runner.commands == []


def test_freeze_refuses_a_bad_night_before_reading_anything():
    registry, runner = _registry()
    with pytest.raises(candidate.CandidateError, match="YYYY-MM-DD"):
        _freeze(registry, _tags(), night="tonight")
    assert runner.commands == []


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


CLI_NIGHT = "2026-09-15"


def _cli_env(tmp_path: Path) -> dict[str, str]:
    return {
        "GH_TOKEN": "t0ken-value",
        "GITHUB_ACTOR": "octocat",
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }


def _cli_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "freeze",
        "--night",
        CLI_NIGHT,
        "--image",
        IMAGE,
        "--channel",
        "rapid",
        "--repo",
        REPO,
        "--api-url",
        "https://api.github.com",
        "--token-env",
        "GH_TOKEN",
        "--timeout-s",
        "30",
        "--wait-s",
        "600",
        "--poll-s",
        "30",
        "--out",
        str(tmp_path / "rc-freeze" / "candidate.json"),
        *extra,
    ]


@pytest.fixture
def served(monkeypatch):
    registry, _ = _registry()
    monkeypatch.setattr(candidate, "Registry", lambda: registry)
    objects = _tags().objects

    ghcr = GhcrOpener(manifest_status=404)

    def fake_urlopen(request, timeout):
        if urlsplit(request.full_url).netloc == "ghcr.io":
            return ghcr(request, timeout)
        assert request.headers["Authorization"] == "Bearer t0ken-value"
        return _Response(json.dumps(objects[urlsplit(request.full_url).path]).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return ghcr


def test_cli_writes_candidate_json_outputs_and_summary(tmp_path, served, capsys):
    assert candidate.main(_cli_args(tmp_path), _cli_env(tmp_path)) == 0
    data = json.loads((tmp_path / "rc-freeze" / "candidate.json").read_text())
    assert set(data) == {"night", "candidate_tag", "candidate_digest", "candidate_commit", "frozen_at"}
    assert (data["night"], data["candidate_tag"], data["candidate_digest"], data["candidate_commit"]) == (
        CLI_NIGHT,
        TAG,
        DIGEST,
        COMMIT,
    )
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", data["frozen_at"])
    outputs = (tmp_path / "output").read_text().splitlines()
    assert outputs[:4] == [
        f"night={CLI_NIGHT}",
        f"candidate_tag={TAG}",
        f"candidate_digest={DIGEST}",
        f"candidate_commit={COMMIT}",
    ]
    assert outputs[4].startswith("frozen_at=")
    assert TAG in (tmp_path / "summary").read_text()
    assert "t0ken-value" not in capsys.readouterr().out


def test_cli_asks_the_registry_for_the_rollback_marker(tmp_path, served):
    assert candidate.main(_cli_args(tmp_path), _cli_env(tmp_path)) == 0
    assert [urlsplit(request.full_url).path for request in served.requests] == [
        "/token",
        f"/v2/keboola/agnes-the-ai-analyst/manifests/{DEPRECATED}",
    ]


@pytest.mark.parametrize("name", ["GH_TOKEN", "GITHUB_ACTOR"])
def test_cli_fails_fast_without_a_token(tmp_path, served, capsys, name):
    env = _cli_env(tmp_path)
    del env[name]
    assert candidate.main(_cli_args(tmp_path), env) == candidate.EXIT_ERROR
    assert name in capsys.readouterr().out
    assert not (tmp_path / "rc-freeze" / "candidate.json").exists()


def test_cli_fails_loudly_when_github_cannot_be_read(tmp_path, monkeypatch, capsys):
    registry, _ = _registry()
    monkeypatch.setattr(candidate, "Registry", lambda: registry)

    ghcr = GhcrOpener(manifest_status=404)

    def fake_urlopen(request, timeout):
        if urlsplit(request.full_url).netloc == "ghcr.io":
            return ghcr(request, timeout)
        raise TimeoutError

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert candidate.main(_cli_args(tmp_path), _cli_env(tmp_path)) == candidate.EXIT_ERROR
    assert "could not be read" in capsys.readouterr().out
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(
    ("flag", "value"),
    [("--image", "ghcr.io/keboola/agnes:rapid"), ("--channel", "Rapid;rm"), ("--api-url", "http://api.github.com")],
)
def test_cli_refuses_bad_arguments(tmp_path, served, flag, value):
    args = _cli_args(tmp_path)
    args[args.index(flag) + 1] = value
    assert candidate.main(args, _cli_env(tmp_path)) == candidate.EXIT_ERROR


def test_github_client_refuses_an_empty_token():
    with pytest.raises(gh_api.GitHubError, match="no GitHub token"):
        gh_api.GitHub("https://api.github.com", "", 30)
