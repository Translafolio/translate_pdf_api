"""The rules of the workflows: what each one may do, and in which order."""

import re
import unittest
from pathlib import Path

import yaml

type Json = dict[str, Json] | list[Json] | str | int | float | bool | None

_ROOT = Path(__file__).resolve().parents[2]
_GITHUB = _ROOT / ".github"
_WORKFLOWS = _GITHUB / "workflows"
_ACTIONS = _GITHUB / "actions"
_RELEASES = ("beta-release.yml", "release.yml")
_PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
_BUMP_FALLBACK = "${{ secrets.VERSION_BUMP_FALLBACK || github.token }}"


def _mapping(value: Json) -> dict[str, Json]:
    if not isinstance(value, dict):
        raise TypeError(f"expected a mapping, got {value!r}")
    return value


def _sequence(value: Json) -> list[Json]:
    if not isinstance(value, list):
        raise TypeError(f"expected a list, got {value!r}")
    return value


def _text(value: Json) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected text, got {value!r}")
    return value


def _load(path: Path) -> dict[str, Json]:
    """A YAML file. YAML 1.1 reads the key ``on`` as true, so it is renamed back."""
    raw = yaml.safe_load(path.read_text("utf-8"))
    return {("on" if key is True else str(key)): value for key, value in raw.items()}


def _at(node: Json, *path: str) -> Json:
    for key in path:
        node = _mapping(node)[key]
    return node


def _steps(path: Path, job: str = "") -> list[dict[str, Json]]:
    """The steps of a job of a workflow, or of a composite action."""
    document = _load(path)
    steps = (
        _at(document, "jobs", job, "steps") if job else _at(document, "runs", "steps")
    )
    return [_mapping(step) for step in _sequence(steps)]


def _step(path: Path, name: str, job: str = "") -> dict[str, Json]:
    return next(step for step in _steps(path, job) if step["name"] == name)


def _names(path: Path, job: str) -> list[str]:
    return [_text(step["name"]) for step in _steps(path, job)]


def _files() -> list[Path]:
    return [*sorted(_WORKFLOWS.glob("*.yml")), *sorted(_ACTIONS.glob("*/action.yml"))]


class PinningTest(unittest.TestCase):
    """What runs in a workflow cannot change under it."""

    def test_remote_actions_are_pinned_to_a_commit(self) -> None:
        """Full SHA, with the release it stands for."""
        for path in _files():
            for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                match = re.match(r"\s*(?:- )?uses: (.+)$", line)
                if match and not match.group(1).startswith("./"):
                    with self.subTest(file=path.name, line=number):
                        self.assertRegex(match.group(1), _PINNED)

    def test_local_actions_exist(self) -> None:
        """A renamed folder must not leave a workflow pointing nowhere."""
        for path in _files():
            for used in re.findall(r"uses: \./(\S+)", path.read_text("utf-8")):
                with self.subTest(file=path.name, uses=used):
                    self.assertTrue((_ROOT / used / "action.yml").is_file())

    def test_docker_images_are_pinned_by_digest(self) -> None:
        """So that Dependabot's docker updates raise the tag and the digest together."""
        for path in (_ROOT / "Dockerfile", _ACTIONS / "checks/gitleaks/Dockerfile"):
            text = path.read_text("utf-8")
            images = re.findall(r"^FROM (\S+)", text, re.MULTILINE)
            images += re.findall(r"--from=(\S+:\S+)", text)
            self.assertTrue(images)
            for image in images:
                with self.subTest(file=path.name, image=image):
                    self.assertRegex(image, r"@sha256:[0-9a-f]{64}$")

    def test_dependabot_covers_every_ecosystem(self) -> None:
        """Actions, packages, and both Dockerfiles, all into develop."""
        updates = [
            _mapping(u) for u in _sequence(_load(_GITHUB / "dependabot.yml")["updates"])
        ]

        self.assertEqual(
            {(u["package-ecosystem"], u["directory"]) for u in updates},
            {
                ("uv", "/"),
                ("github-actions", "/"),
                ("docker", "/"),
                ("docker", "/.github/actions/checks/gitleaks"),
            },
        )
        self.assertEqual({u["target-branch"] for u in updates}, {"develop"})


class PullRequestTest(unittest.TestCase):
    """pull-request.yml: checks, and a build that goes nowhere."""

    def setUp(self) -> None:
        self.path = _WORKFLOWS / "pull-request.yml"
        self.workflow = _load(self.path)
        self.text = self.path.read_text("utf-8")

    def test_runs_on_pull_requests_into_develop_and_main(self) -> None:
        """Nothing else starts it."""
        self.assertEqual(
            self.workflow["on"], {"pull_request": {"branches": ["develop", "main"]}}
        )

    def test_jobs_are_the_required_checks(self) -> None:
        """The rulesets name these two."""
        jobs = _mapping(self.workflow["jobs"])

        self.assertEqual(sorted(jobs), ["branch-flow", "build"])
        for name, job in jobs.items():
            with self.subTest(job=name):
                self.assertEqual(_mapping(job)["runs-on"], "ubuntu-24.04")
                self.assertIn("timeout-minutes", _mapping(job))

    def test_can_only_read(self) -> None:
        """No token that could publish."""
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertNotIn("packages", self.text)

    def test_never_logs_in_or_pushes(self) -> None:
        """The image is built to prove the Dockerfile, with no token and no publish."""
        self.assertNotIn("image-publish", self.text)
        self.assertNotIn("token:", self.text.replace("GIT_TOKEN:", ""))
        self.assertNotIn("secrets.", self.text)
        build = _step(self.path, "Build image", "build")
        self.assertEqual(_mapping(build["with"])["channel"], "pr")

    def test_new_push_replaces_the_run(self) -> None:
        """One run for each ref."""
        self.assertEqual(
            self.workflow["concurrency"],
            {
                "group": "${{ github.workflow }}-${{ github.ref }}",
                "cancel-in-progress": True,
            },
        )

    def test_checkouts_keep_no_credentials(self) -> None:
        """The checks run the pull request's own code."""
        self.assertEqual(self.text.count("actions/checkout@"), 2)
        self.assertEqual(self.text.count("persist-credentials: false"), 2)

    def test_branch_names_never_reach_the_script_text(self) -> None:
        """They go through env, and only the environment is read."""
        for step in _steps(self.path, "branch-flow"):
            if "run" in step:
                self.assertNotIn("${{", _text(step["run"]))
        step = _step(self.path, "Check work branch > develop > main", "branch-flow")
        self.assertEqual(
            set(_mapping(step["env"])),
            {"BASE_REF", "HEAD_REF", "HEAD_REPO", "HEAD_SHA", "REPO"},
        )

    def test_version_must_differ_only_into_main(self) -> None:
        """A beta does not need its own version before the merge."""
        step = _step(self.path, "Check project version differs from main", "build")

        self.assertIn("github.base_ref == 'main'", _text(step["if"]))

    def test_secret_scan_reads_only_the_pull_request(self) -> None:
        """The releases read everything."""
        step = _step(self.path, "Run checks", "build")

        self.assertEqual(
            _mapping(step["with"]),
            {"gitleaks-log-opts": "origin/${{ github.base_ref }}..HEAD"},
        )


class ReleaseTest(unittest.TestCase):
    """beta-release.yml and release.yml publish only after a merge."""

    def test_start_only_when_a_pull_request_is_merged(self) -> None:
        """No manual start, no push trigger."""
        for name, base, job in (
            ("beta-release.yml", "develop", "beta"),
            ("release.yml", "main", "release"),
        ):
            with self.subTest(workflow=name):
                workflow = _load(_WORKFLOWS / name)
                self.assertEqual(
                    workflow["on"],
                    {"pull_request": {"types": ["closed"], "branches": [base]}},
                )
                self.assertIn(
                    "github.event.pull_request.merged == true",
                    _text(_at(workflow, "jobs", job, "if")),
                )

    def test_forks_cannot_publish_a_beta(self) -> None:
        """Their token cannot write, so the run would only fail."""
        workflow = _load(_WORKFLOWS / "beta-release.yml")

        self.assertIn(
            "head.repo.full_name == github.repository",
            _text(_at(workflow, "jobs", "beta", "if")),
        )

    def test_permissions_allow_the_image_and_the_tags(self) -> None:
        """Nothing more."""
        for name in _RELEASES:
            with self.subTest(workflow=name):
                self.assertEqual(
                    _load(_WORKFLOWS / name)["permissions"],
                    {"contents": "write", "packages": "write"},
                )

    def test_runs_wait_for_each_other(self) -> None:
        """A second merge never cancels a release that is half done."""
        for name in _RELEASES:
            with self.subTest(workflow=name):
                self.assertNotIn(
                    "cancel-in-progress",
                    _mapping(_load(_WORKFLOWS / name)["concurrency"]),
                )

    def test_checkouts_keep_no_credentials(self) -> None:
        """Only the steps that fetch or push get a token."""
        for name, job in (("beta-release.yml", "beta"), ("release.yml", "release")):
            with self.subTest(workflow=name):
                checkout = _mapping(_steps(_WORKFLOWS / name, job)[0]["with"])
                self.assertIs(checkout["persist-credentials"], False)
                self.assertEqual(checkout["fetch-depth"], 0)

    def test_releases_check_out_their_own_branch(self) -> None:
        """The latest one, not the commit that started the run."""
        for name, job, branch in (
            ("beta-release.yml", "beta", "develop"),
            ("release.yml", "release", "main"),
        ):
            with self.subTest(workflow=name):
                checkout = _mapping(_steps(_WORKFLOWS / name, job)[0]["with"])
                self.assertEqual(checkout["ref"], branch)

    def test_bump_token_only_reaches_the_steps_that_fetch_or_push(self) -> None:
        """The checks and the image never see it."""
        for name, job in (("beta-release.yml", "beta"), ("release.yml", "release")):
            for step in _steps(_WORKFLOWS / name, job):
                with self.subTest(workflow=name, step=step["name"]):
                    if "VERSION_BUMP_FALLBACK" in yaml.safe_dump(step):
                        self.assertIn("version.sh", _text(step["run"]))
                        self.assertEqual(
                            _mapping(step["env"])["GIT_TOKEN"], _BUMP_FALLBACK
                        )

    def test_the_registry_token_is_the_default_one(self) -> None:
        """Only the build step logs in, with the job's own token."""
        for name, job in (("beta-release.yml", "beta"), ("release.yml", "release")):
            with self.subTest(workflow=name):
                build = _step(_WORKFLOWS / name, "Build image", job)
                self.assertEqual(
                    _mapping(build["with"])["token"], "${{ github.token }}"
                )

    def test_beta_order(self) -> None:
        """Checks, version commit, image built, commit pushed, image pushed, release."""
        self.assertEqual(
            _names(_WORKFLOWS / "beta-release.yml", "beta"),
            [
                "Check out develop",
                "Set up uv",
                "Check out beta SDK",
                "Build beta SDK wheel",
                "Run checks",
                "Set beta version",
                "Build image",
                "Push beta version to develop",
                "Publish image",
                "Create GitHub pre-release",
                "Publish GitHub pre-release",
            ],
        )

    def test_only_beta_checks_and_packages_the_sdk_wheel(self) -> None:
        beta = _WORKFLOWS / "beta-release.yml"
        checkout = _mapping(_step(beta, "Check out beta SDK", "beta")["with"])
        self.assertEqual(checkout["repository"], "Translafolio/translate_pdf")
        self.assertEqual(checkout["ref"], "develop")
        self.assertIs(checkout["persist-credentials"], False)
        self.assertEqual(_at(_step(beta, "Run checks", "beta"), "with", "beta-sdk"), "true")
        checks = _ACTIONS / "checks/action.yml"
        self.assertEqual(_at(_load(checks), "inputs", "beta-sdk", "default"), "false")
        build = _step(_ACTIONS / "image-build/action.yml", "Build image")
        self.assertEqual(
            _at(build, "with", "build-args"), "BETA_SDK=${{ inputs.channel == 'beta' }}"
        )
        for path in (checks, _ROOT / "Dockerfile"):
            self.assertIn("dist/sdk/translate_pdf-*.whl", path.read_text("utf-8"))

    def test_beta_files_are_added_before_publishing(self) -> None:
        """GitHub refuses new files on a published release."""
        path = _WORKFLOWS / "beta-release.yml"
        created = _mapping(_step(path, "Create GitHub pre-release", "beta")["with"])
        published = _step(path, "Publish GitHub pre-release", "beta")

        self.assertIs(created["draft"], True)
        self.assertIn("--draft=false", _text(published["run"]))
        self.assertEqual(_mapping(published["env"])["TAG"], created["tag_name"])

    def test_release_order(self) -> None:
        """The two steps that can conflict come last."""
        self.assertEqual(
            _names(_WORKFLOWS / "release.yml", "release"),
            [
                "Check out main",
                "Set up uv",
                "Set stable version",
                "Run checks",
                "Build image",
                "Push stable version to main",
                "Publish image",
                "Create GitHub release",
                "Keep the released commit on a release branch",
                "Merge main back into develop",
            ],
        )

    def test_channels_and_commits(self) -> None:
        """develop is beta, main is stable, and the image is of the version commit."""
        for name, job, channel, version_step in (
            ("beta-release.yml", "beta", "beta", "beta"),
            ("release.yml", "release", "stable", "stable"),
        ):
            for title in ("Build image", "Publish image"):
                with self.subTest(workflow=name, step=title):
                    given = _mapping(_step(_WORKFLOWS / name, title, job)["with"])
                    self.assertEqual(given["channel"], channel)
                    self.assertEqual(
                        given["sha"], f"${{{{ steps.{version_step}.outputs.sha }}}}"
                    )
                    self.assertEqual(
                        given["version"],
                        f"${{{{ steps.{version_step}.outputs.version }}}}",
                    )

    def test_version_commits_go_to_their_own_branch(self) -> None:
        """beta to develop, stable to main."""
        for name, job, title, ref in (
            ("beta-release.yml", "beta", "Push beta version to develop", "develop"),
            ("release.yml", "release", "Push stable version to main", "main"),
        ):
            with self.subTest(workflow=name):
                step = _step(_WORKFLOWS / name, title, job)
                self.assertEqual(
                    step["run"],
                    f"bash .github/scripts/version.sh push HEAD:refs/heads/{ref}",
                )
                self.assertEqual(
                    step["if"],
                    "steps.beta.outputs.changed == 'true'"
                    if ref == "develop"
                    else "steps.stable.outputs.changed == 'true'",
                )


class ActionsTest(unittest.TestCase):
    """The composite actions."""

    def test_checks_run_everything_and_report_every_failure(self) -> None:
        """Lint steps run after a failure, and the test servers always stop."""
        path = _ACTIONS / "checks/action.yml"
        steps = {_text(step["name"]): step for step in _steps(path)}

        self.assertEqual(
            list(steps),
            [
                "Scan repository for leaked secrets",
                "Install project and development dependencies",
                "Check database scripts and start the test servers",
                "Check coverage",
                "Check Ruff",
                "Check mypy",
                "Check the API contract",
                "Stop the test servers",
            ],
        )
        for name in ("Check Ruff", "Check mypy", "Check the API contract"):
            self.assertIn("!cancelled()", _text(steps[name]["if"]))
        self.assertEqual(steps["Stop the test servers"]["if"], "${{ always() }}")
        self.assertIn("--locked", _text(steps["Check coverage"]["run"]))

    def test_secret_scan_reads_only_what_it_is_given(self) -> None:
        """The range comes through an input and the environment."""
        path = _ACTIONS / "checks/action.yml"
        scan = _steps(path)[0]

        self.assertEqual(_at(_load(path), "inputs", "gitleaks-log-opts", "default"), "")
        self.assertEqual(
            _mapping(scan["env"])["LOG_OPTS"], "${{ inputs.gitleaks-log-opts }}"
        )

    def test_image_build_never_pushes(self) -> None:
        """It loads the image, so a failed commit push leaves nothing behind."""
        build = _step(_ACTIONS / "image-build/action.yml", "Build image")

        self.assertIs(_mapping(build["with"])["push"], False)
        self.assertEqual(
            _mapping(build["with"])["load"], "${{ inputs.channel != 'pr' }}"
        )

    def test_image_build_logs_in_only_with_a_token(self) -> None:
        """A pull request has none."""
        login = _step(
            _ACTIONS / "image-build/action.yml", "Log in to GitHub Container Registry"
        )

        self.assertEqual(login["if"], "inputs.token != ''")
        self.assertEqual(_mapping(login["with"])["registry"], "ghcr.io")

    def test_actions_pass_data_through_the_environment(self) -> None:
        """No expression inside a script."""
        for path in sorted(_ACTIONS.glob("*/action.yml")):
            for step in _steps(path):
                if "run" in step:
                    with self.subTest(action=path.parent.name, step=step["name"]):
                        self.assertNotIn("${{", _text(step["run"]))
