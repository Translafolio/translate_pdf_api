"""Which tags and labels the image gets, and what is pushed. No Docker, no registry."""

import json
import unittest

from ..support.workflow import Result, Sandbox

_SHA = "0123456789abcdef0123456789abcdef01234567"
_OTHER = "fedcba9876543210fedcba9876543210fedcba98"
_IMAGE = "ghcr.io/my-org/translate_pdf_api"


def _config(revision: str | None) -> str:
    labels = {} if revision is None else {"org.opencontainers.image.revision": revision}
    return json.dumps(
        {"architecture": "amd64", "config": {"Labels": labels}}, separators=(",", ":")
    )


def _index(*revisions: str) -> str:
    """What an image index with one image for each platform looks like."""
    return json.dumps(
        {
            f"linux/{platform}": json.loads(_config(revision))
            for platform, revision in zip(("amd64", "arm64"), revisions, strict=False)
        },
        separators=(",", ":"),
    )


class ImageTest(unittest.TestCase):
    """plan and publish, as image-build and image-publish run them."""

    def setUp(self) -> None:
        self.box = Sandbox(self)
        self.box.start("1.5.0")
        self.log = self.box.install_fake_docker()

    def run_script(self, command: str, **given: str) -> Result:
        """Run a command with the data of a beta of 1.5.0b1 unless told otherwise."""
        env = {
            "REPOSITORY": "My-Org/translate_pdf_api",
            "CHANNEL": "beta",
            "VERSION": "1.5.0b1",
            "SHA": _SHA,
            **given,
        }
        return self.box.script("image.sh", command, env=env)

    def calls(self) -> list[str]:
        """What was asked of docker."""
        return self.log.read_text("utf-8").splitlines()

    def test_beta_tags(self) -> None:
        """The version, develop, and the commit. Never latest."""
        self.box.answer("ghcr.io/my-org/translate_pdf_api:1.5.0b1: not found\n", 1)

        result = self.run_script("plan")

        self.assertEqual(result.code, 0, result.text)
        outputs = self.box.outputs()
        self.assertEqual(
            outputs["tags"].splitlines(),
            [f"{_IMAGE}:1.5.0b1", f"{_IMAGE}:develop", f"{_IMAGE}:sha-0123456"],
        )
        self.assertEqual(outputs["mode"], "publish")
        self.assertEqual(outputs["image"], _IMAGE)
        self.assertEqual(outputs["version-tag"], f"{_IMAGE}:1.5.0b1")
        self.assertNotIn("latest", outputs["tags"])

    def test_registry_can_be_another_host(self) -> None:
        """Only to try the script on a registry of its own."""
        self.box.answer("not found", 1)

        result = self.run_script("plan", REGISTRY="localhost:5000")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(
            self.box.outputs()["tags"].splitlines()[0],
            "localhost:5000/my-org/translate_pdf_api:1.5.0b1",
        )

    def test_stable_tags(self) -> None:
        """The version, latest, and the commit. Never develop."""
        self.box.answer("manifest unknown", 1)

        result = self.run_script("plan", CHANNEL="stable", VERSION="1.5.0")

        self.assertEqual(result.code, 0, result.text)
        outputs = self.box.outputs()
        self.assertEqual(
            outputs["tags"].splitlines(),
            [f"{_IMAGE}:1.5.0", f"{_IMAGE}:latest", f"{_IMAGE}:sha-0123456"],
        )
        self.assertNotIn("develop", outputs["tags"])

    def test_pull_request_only_builds(self) -> None:
        """One tag, and the registry is not asked."""
        result = self.run_script("plan", CHANNEL="pr", VERSION="")

        self.assertEqual(result.code, 0, result.text)
        outputs = self.box.outputs()
        self.assertEqual(outputs["tags"], f"{_IMAGE}:sha-0123456")
        self.assertEqual(outputs["mode"], "build")
        self.assertEqual(self.calls(), [])

    def test_labels(self) -> None:
        """The source links the package to the repository."""
        self.run_script("plan")

        labels = self.box.outputs()["labels"].splitlines()
        self.assertEqual(
            labels,
            [
                "org.opencontainers.image.title=translate_pdf_api",
                "org.opencontainers.image.source=https://github.com/My-Org/translate_pdf_api",
                f"org.opencontainers.image.revision={_SHA}",
                "org.opencontainers.image.licenses=AGPL-3.0-only",
                "org.opencontainers.image.version=1.5.0b1",
            ],
        )

    def test_pull_request_labels_have_no_version(self) -> None:
        """It has none yet."""
        self.run_script("plan", CHANNEL="pr", VERSION="")

        self.assertNotIn("version", self.box.outputs()["labels"])

    def test_registry_is_asked_for_the_version(self) -> None:
        """Only the version tag."""
        self.run_script("plan")

        self.assertEqual(
            self.calls(),
            [
                f"buildx imagetools inspect --format {{{{json .Image}}}} {_IMAGE}:1.5.0b1"
            ],
        )

    def test_package_that_was_never_pushed(self) -> None:
        """GitHub answers a first publish with a refusal. The push is what settles it."""
        for answer in (
            "failed to authorize: ... 403 Forbidden",
            "denied: permission_denied",
            "unauthorized: authentication required",
            "NAME_UNKNOWN: repository name not known",
        ):
            with self.subTest(answer=answer):
                self.box.answer(answer, 1)

                result = self.run_script("plan")

                self.assertEqual(result.code, 0, result.text)
                self.assertEqual(self.box.outputs()["mode"], "publish")

    def test_version_of_this_commit_is_reused(self) -> None:
        """A re-run after the push: only the floating tags move."""
        self.box.answer(_config(_SHA))

        result = self.run_script("plan")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.outputs()["mode"], "reuse")
        self.assertIn("only its other tags move", result.stdout)

    def test_index_of_this_commit_is_reused(self) -> None:
        """Every platform comes from the one build."""
        self.box.answer(_index(_SHA, _SHA))

        self.run_script("plan")

        self.assertEqual(self.box.outputs()["mode"], "reuse")

    def test_version_of_another_commit_fails(self) -> None:
        """Nothing would be published over it."""
        self.box.answer(_config(_OTHER))

        result = self.run_script("plan")

        self.assertEqual(result.code, 1)
        self.assertIn(
            f"{_IMAGE}:1.5.0b1 is already in the registry for another commit ({_OTHER})",
            result.text,
        )
        self.assertNotIn("mode", self.box.outputs())

    def test_index_with_another_commit_fails(self) -> None:
        """One foreign platform is enough."""
        self.box.answer(_index(_SHA, _OTHER))

        result = self.run_script("plan")

        self.assertEqual(result.code, 1)
        self.assertIn("for another commit", result.text)

    def test_version_without_a_revision_fails(self) -> None:
        """It exists, and nobody can say where it came from."""
        self.box.answer(_config(None))

        result = self.run_script("plan")

        self.assertEqual(result.code, 1)
        self.assertIn("no revision label", result.text)

    def test_registry_failure_stops_the_run(self) -> None:
        """A network error is not the same as no image."""
        self.box.answer("dial tcp: lookup ghcr.io: i/o timeout", 1)

        result = self.run_script("plan")

        self.assertEqual(result.code, 1)
        self.assertIn("Could not look up", result.text)
        self.assertIn("i/o timeout", result.stderr)
        self.assertNotIn("mode", self.box.outputs())

    def test_plus_in_a_version_becomes_a_dash(self) -> None:
        """Docker tags cannot hold it, and the version check allows it nowhere else."""
        result = self.run_script("plan", VERSION="1.5.0b1+local")

        self.assertEqual(result.code, 1)
        self.assertIn("pre-release version", result.text)

    def test_versions_must_fit_the_channel(self) -> None:
        """latest never comes from develop, and a beta is never stable."""
        cases = [
            ("beta", "1.5.0"),
            ("beta", "1.5"),
            ("beta", "latest"),
            ("stable", "1.5.0b1"),
            ("stable", "1.5.0rc1"),
            ("stable", "1.5.0+abc"),
            ("stable", ""),
            ("stable", "1.5.0\nlatest"),
        ]
        for channel, version in cases:
            with self.subTest(channel=channel, version=version):
                result = self.run_script("plan", CHANNEL=channel, VERSION=version)

                self.assertEqual(result.code, 1)
                self.assertIn("image needs", result.text)
        self.assertEqual(self.calls(), [])

    def test_other_prerelease_kinds_are_betas(self) -> None:
        """alpha and release candidates, if one is ever set by hand."""
        self.box.answer("not found", 1)
        for version in ("2.0.0a1", "2.0.0rc3"):
            with self.subTest(version=version):
                result = self.run_script("plan", VERSION=version)

                self.assertEqual(result.code, 0, result.text)

    def test_bad_inputs_fail(self) -> None:
        """Whatever the workflow gives is checked."""
        cases = [
            {"CHANNEL": "latest"},
            {"CHANNEL": ""},
            {"REPOSITORY": "no-slash"},
            {"REPOSITORY": "a/b$(touch PWNED)"},
            {"REPOSITORY": "a/b c"},
            {"REGISTRY": "ghcr.io/evil"},
            {"REGISTRY": "$(touch PWNED)"},
            {"SHA": "0123456"},
            {"SHA": _SHA.upper()},
            {"SHA": f"{_SHA}\nlatest"},
        ]
        for given in cases:
            with self.subTest(given=given):
                result = self.run_script("plan", **given)

                self.assertEqual(result.code, 1)
                self.assertIn("::error::", result.stdout)
        self.assertEqual(sorted(self.box.work.glob("PWNED*")), [])

    def test_publish_pushes_every_tag_version_first(self) -> None:
        """The order the registry sees them in."""
        result = self.run_script("publish", MODE="publish")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(
            self.calls(),
            [
                f"push {_IMAGE}:1.5.0b1",
                f"push {_IMAGE}:develop",
                f"push {_IMAGE}:sha-0123456",
            ],
        )

    def test_publish_of_a_stable_version(self) -> None:
        """latest only here."""
        self.run_script("publish", MODE="publish", CHANNEL="stable", VERSION="1.5.0")

        self.assertEqual(
            self.calls(),
            [
                f"push {_IMAGE}:1.5.0",
                f"push {_IMAGE}:latest",
                f"push {_IMAGE}:sha-0123456",
            ],
        )

    def test_reuse_moves_the_other_tags_in_the_registry(self) -> None:
        """No push and no build: the registry copies the manifest."""
        result = self.run_script("publish", MODE="reuse")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(
            self.calls(),
            [
                (
                    "buildx imagetools create "
                    f"--tag {_IMAGE}:develop --tag {_IMAGE}:sha-0123456 {_IMAGE}:1.5.0b1"
                )
            ],
        )

    def test_publish_needs_a_mode(self) -> None:
        """Nothing is pushed on a guess."""
        for mode in ("", "build", "publish; rm -rf x"):
            with self.subTest(mode=mode):
                result = self.run_script("publish", MODE=mode)

                self.assertEqual(result.code, 1)
                self.assertIn("MODE must be publish or reuse", result.text)
        self.assertEqual(self.calls(), [])

    def test_publish_checks_the_channel_too(self) -> None:
        """A stable version cannot be pushed as a beta, so not as develop."""
        result = self.run_script("publish", MODE="publish", VERSION="1.5.0")

        self.assertEqual(result.code, 1)
        self.assertEqual(self.calls(), [])

    def test_failed_push_stops(self) -> None:
        """The rest is not pushed."""
        docker = self.box.bin / "docker"
        docker.write_text(
            '#!/usr/bin/env bash\necho "$*" >> "$FAKE_DOCKER_LOG"\nexit 1\n'
        )

        result = self.run_script("publish", MODE="publish")

        self.assertNotEqual(result.code, 0)
        self.assertEqual(self.calls(), [f"push {_IMAGE}:1.5.0b1"])

    def test_unknown_command(self) -> None:
        """A mistake of the workflow."""
        result = self.run_script("build")

        self.assertEqual(result.code, 2)
        self.assertIn("Unknown command: build", result.stderr)
