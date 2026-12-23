"""The version rules of the release workflows, on throwaway repositories."""

import unittest

from ..support.workflow import Sandbox

_HOSTILE = "feature/$(touch PWNED1);`touch PWNED2`'\"; touch PWNED3 #"


class StableTest(unittest.TestCase):
    """release.yml: the version of main loses its pre-release suffix."""

    def setUp(self) -> None:
        self.box = Sandbox(self)

    def test_prerelease_becomes_stable(self) -> None:
        """A version commit is made, and the outputs name the release."""
        self.box.start("1.5.0b4")
        self.box.git("checkout", "main")

        result = self.box.script("version.sh", "stable")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.version(), "1.5.0")
        self.assertEqual(
            self.box.git("log", "-1", "--format=%s"), "chore: set stable version 1.5.0"
        )
        self.assertEqual(
            self.box.outputs(),
            {
                "changed": "true",
                "sha": self.box.git("rev-parse", "HEAD"),
                "version": "1.5.0",
                "tag": "v1.5.0",
            },
        )

    def test_stable_version_is_kept(self) -> None:
        """Nothing to commit when an earlier attempt already pushed it."""
        self.box.start("1.5.0")
        head = self.box.git("rev-parse", "HEAD")

        result = self.box.script("version.sh", "stable")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.box.outputs()["changed"], "false")

    def test_tag_on_this_commit_is_reused(self) -> None:
        """A re-run after the tag was made."""
        self.box.start("1.5.0")
        self.box.git("tag", "v1.5.0")
        self.box.git("push", "origin", "v1.5.0")

        result = self.box.script("version.sh", "stable")

        self.assertEqual(result.code, 0, result.text)

    def test_tag_on_another_commit_fails(self) -> None:
        """The version must be raised before another commit is released."""
        self.box.start("1.5.0")
        self.box.git("tag", "v1.5.0")
        self.box.git("push", "origin", "v1.5.0")
        self.box.commit("feat: more", {"more.txt": "more"})

        result = self.box.script("version.sh", "stable")

        self.assertEqual(result.code, 1)
        self.assertIn("v1.5.0 already points to", result.text)


class BetaTest(unittest.TestCase):
    """beta-release.yml: the next beta from the merged branch."""

    def setUp(self) -> None:
        self.box = Sandbox(self)

    def beta(self, branch: str, main: str, develop: str) -> str:
        """The version a merge of ``branch`` leads to."""
        self.box.start(main)
        self.box.git("checkout", "develop")
        if develop != main:
            # The beta that develop holds was released, and the branch came after it.
            self.box.release_version("develop", develop)
            self.box.git("tag", f"v{develop}")
            self.box.git("push", "origin", "--tags")
            self.box.commit("fix: merged work", {"work.txt": branch})
        result = self.box.script("version.sh", "beta", env={"PR_HEAD_REF": branch})
        self.assertEqual(result.code, 0, result.text)
        return self.box.version()

    def test_branch_type_picks_the_release(self) -> None:
        """Features raise the minor version, everything else the patch."""
        cases = [
            ("feature/login", "1.2.0", "1.2.0", "1.3.0b1"),
            ("feat/login", "1.2.0", "1.2.0", "1.3.0b1"),
            ("fix/login", "1.2.0", "1.2.0", "1.2.1b1"),
            ("bugfix/login", "1.2.0", "1.2.0", "1.2.1b1"),
            ("hotfix/login", "1.2.0", "1.2.0", "1.2.1b1"),
            ("chore/login", "1.2.0", "1.2.0", "1.2.1b1"),
            ("dependabot/uv/x-1", "1.2.0", "1.2.0", "1.2.1b1"),
            ("", "1.2.0", "1.2.0", "1.2.1b1"),
        ]
        for branch, main, develop, expected in cases:
            with self.subTest(branch=branch):
                self.setUp()
                self.assertEqual(self.beta(branch, main, develop), expected)

    def test_open_beta_only_moves_its_number(self) -> None:
        """A beta of an equal or higher release is kept."""
        cases = [
            ("fix/a", "1.2.0", "1.2.1b1", "1.2.1b2"),
            ("fix/a", "1.2.0", "1.3.0b1", "1.3.0b2"),
            ("feature/a", "1.2.0", "1.3.0b1", "1.3.0b2"),
            ("fix/a", "1.2.0", "2.0.0b1", "2.0.0b2"),
            ("feature/a", "1.2.0", "2.0.0b3", "2.0.0b4"),
        ]
        for branch, main, develop, expected in cases:
            with self.subTest(branch=branch, develop=develop):
                self.setUp()
                self.assertEqual(self.beta(branch, main, develop), expected)

    def test_lower_beta_is_raised(self) -> None:
        """A feature on a patch beta moves on to the next minor release."""
        self.assertEqual(self.beta("feature/a", "1.2.0", "1.2.1b2"), "1.3.0b1")

    def test_stable_version_on_develop_starts_a_beta(self) -> None:
        """After the release was merged back, develop holds the stable version."""
        self.assertEqual(self.beta("fix/a", "1.3.0", "1.3.0"), "1.3.1b1")

    def test_outputs_and_commit(self) -> None:
        """The version commit is made, not pushed."""
        self.beta("fix/a", "1.2.0", "1.2.0")

        self.assertEqual(
            self.box.git("log", "-1", "--format=%s"), "chore: bump beta version 1.2.1b1"
        )
        self.assertEqual(
            self.box.outputs(),
            {
                "changed": "true",
                "version": "1.2.1b1",
                "sha": self.box.git("rev-parse", "HEAD"),
            },
        )
        self.assertEqual(self.box.version("origin/develop"), "1.2.0")

    def test_released_numbers_are_skipped(self) -> None:
        """A beta number already released from another commit is never reused."""
        self.box.start("1.2.0")
        self.box.release_version("develop", "1.2.1b1")
        self.box.git("checkout", "develop")
        old = self.box.git("rev-parse", "HEAD")
        for number in (1, 2):
            self.box.git("tag", f"v1.2.1b{number}", old)
        self.box.git("push", "origin", "--tags")
        self.box.commit("fix: more", {"more.txt": "more"})

        result = self.box.script("version.sh", "beta", env={"PR_HEAD_REF": "fix/a"})

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.version(), "1.2.1b3")
        self.assertEqual(self.box.outputs()["changed"], "true")

    def test_number_released_from_this_commit_is_reused(self) -> None:
        """A re-run after the release was made finds nothing to change."""
        self.box.start("1.2.0")
        self.box.release_version("develop", "1.2.1b1")
        self.box.git("checkout", "develop")
        self.box.git("tag", "v1.2.1b1")
        self.box.git("push", "origin", "--tags")
        head = self.box.git("rev-parse", "HEAD")

        result = self.box.script("version.sh", "beta", env={"PR_HEAD_REF": "fix/a"})

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.git("rev-parse", "HEAD"), head)
        self.assertEqual(
            self.box.outputs(),
            {"changed": "false", "version": "1.2.1b1", "sha": head},
        )

    def test_hostile_branch_name_runs_nothing(self) -> None:
        """The branch name is data: it only chooses a feature."""
        self.box.start("1.2.0")
        self.box.git("checkout", "develop")

        result = self.box.script("version.sh", "beta", env={"PR_HEAD_REF": _HOSTILE})

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.version(), "1.3.0b1")
        self.assertEqual(sorted(self.box.work.glob("PWNED*")), [])
        self.assertEqual(sorted(self.box.root.glob("PWNED*")), [])


class DiffersFromMainTest(unittest.TestCase):
    """pull-request.yml: a pull request into main must raise the version."""

    def setUp(self) -> None:
        self.box = Sandbox(self)
        self.box.start("1.2.0")
        self.box.git("checkout", "develop")

    def test_same_version_fails(self) -> None:
        """It is the version main has."""
        result = self.box.script("version.sh", "differs-from-main")

        self.assertEqual(result.code, 1)
        self.assertIn("Project version 1.2.0 matches main", result.text)

    def test_new_version_passes(self) -> None:
        """Any other version is fine."""
        self.box.write_version("1.2.1b1")

        result = self.box.script("version.sh", "differs-from-main")

        self.assertEqual(result.code, 0, result.text)


class PushTest(unittest.TestCase):
    """The push of a version commit, and the script's own rules."""

    def setUp(self) -> None:
        self.box = Sandbox(self)
        self.box.start("1.2.0")

    def test_pushes_head_to_a_ref(self) -> None:
        """The workflow names the branch."""
        sha = self.box.commit("fix: it", {"it.txt": "it"})

        result = self.box.script("version.sh", "push", "HEAD:refs/heads/develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.git("rev-parse", "origin/develop"), sha)

    def test_ref_is_required(self) -> None:
        """Pushing nothing is a mistake of the workflow."""
        result = self.box.script("version.sh", "push")

        self.assertEqual(result.code, 2)
        self.assertIn("Usage", result.stderr)

    def test_unknown_command(self) -> None:
        """Another name is a mistake of the workflow."""
        result = self.box.script("version.sh", "publish")

        self.assertEqual(result.code, 2)
        self.assertIn("Unknown command: publish", result.stderr)

    def test_token_goes_to_git_through_the_environment(self) -> None:
        """No credential is written to the repository's own settings."""
        sha = self.box.commit("fix: it", {"it.txt": "it"})

        result = self.box.script(
            "version.sh",
            "push",
            "HEAD:refs/heads/develop",
            env={"GIT_TOKEN": "s3cret-token"},
        )

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.git("rev-parse", "origin/develop"), sha)
        config = (self.box.work / ".git" / "config").read_text("utf-8")
        self.assertNotIn("s3cret-token", config)
        self.assertNotIn("extraheader", config)
        self.assertNotIn("s3cret-token", result.text)


class ReleaseBranchTest(unittest.TestCase):
    """release.yml: release/vX.Y.Z stays at the released commit."""

    def setUp(self) -> None:
        self.box = Sandbox(self)
        self.box.start("1.5.0")
        self.box.git("checkout", "main")

    def test_branch_is_created(self) -> None:
        """The released commit gets its branch."""
        result = self.box.script("version.sh", "release-branch")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(
            self.box.git("rev-parse", "origin/release/v1.5.0"),
            self.box.git("rev-parse", "HEAD"),
        )

    def test_rerun_keeps_the_branch(self) -> None:
        """A branch on this commit is left as it is."""
        self.box.script("version.sh", "release-branch")

        result = self.box.script("version.sh", "release-branch")

        self.assertEqual(result.code, 0, result.text)
        self.assertIn("already points to", result.stdout)

    def test_branch_on_another_commit_is_never_moved(self) -> None:
        """A second commit with the same version stops the release."""
        self.box.script("version.sh", "release-branch")
        old = self.box.git("rev-parse", "origin/release/v1.5.0")
        self.box.commit("fix: it", {"it.txt": "it"})

        result = self.box.script("version.sh", "release-branch")

        self.assertEqual(result.code, 1)
        self.assertIn("release/v1.5.0 already points to", result.text)
        self.assertEqual(
            self.box.git("ls-remote", "origin", "release/v1.5.0").split()[0], old
        )


class SyncDevelopTest(unittest.TestCase):
    """release.yml: main is merged back into develop."""

    def setUp(self) -> None:
        self.box = Sandbox(self)
        self.box.start("1.4.0")

    def develop(self) -> str:
        """Where develop is on the origin."""
        return self.box.git("ls-remote", "origin", "refs/heads/develop").split()[0]

    def diverge(self, main: str, develop: str) -> None:
        """Both branches changed the version, and develop has more besides."""
        self.box.release_version("main", main)
        self.box.release_version("develop", develop)

    def test_develop_with_main_is_left_alone(self) -> None:
        """Nothing to merge."""
        before = self.develop()

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertIn("develop already has main.", result.stdout)
        self.assertEqual(self.develop(), before)

    def test_fast_forward(self) -> None:
        """develop behind main moves to it, without a merge commit."""
        main = self.box.release_version("main", "1.5.0")

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.develop(), main)

    def test_main_wins_over_a_beta_of_the_same_release(self) -> None:
        """1.5.0 over 1.5.0b4."""
        self.diverge("1.5.0", "1.5.0b4")

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.version("HEAD"), "1.5.0")
        self.assertEqual(self.box.version("origin/develop"), "1.5.0")
        self.assertEqual(
            self.box.git("rev-parse", "origin/develop"),
            self.box.git("rev-parse", "HEAD"),
        )
        lock = self.box.git("show", "origin/develop:uv.lock")
        self.assertIn('version = "1.5.0"', lock)
        self.assertIn(
            "chore: merge main 1.5.0 into develop",
            self.box.git("log", "-1", "--format=%s"),
        )
        self.assertTrue(
            self.box.run(
                ["git", "merge-base", "--is-ancestor", "origin/main", "origin/develop"]
            ).code
            == 0
        )

    def test_newer_release_on_develop_wins(self) -> None:
        """develop moved on to 1.6.0b1 while 1.5.0 was released."""
        self.diverge("1.5.0", "1.6.0b1")

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertEqual(self.box.version("origin/develop"), "1.6.0b1")
        self.assertIn(
            'version = "1.6.0b1"', self.box.git("show", "origin/develop:uv.lock")
        )

    def test_other_conflicts_fail_and_leave_develop(self) -> None:
        """Code is never merged by guessing."""
        self.box.git("checkout", "main")
        self.box.commit("fix: one way", {"app.py": "one\n"})
        self.box.git("push", "origin", "main")
        self.box.git("checkout", "develop")
        self.box.commit("fix: other way", {"app.py": "other\n"})
        self.box.git("push", "origin", "develop")
        before = self.develop()

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 1)
        self.assertIn("conflicts in app.py", result.text)
        self.assertEqual(self.develop(), before)
        # The merge was given up, not left half done in the clone.
        self.assertFalse((self.box.work / ".git" / "MERGE_HEAD").exists())
        self.assertEqual(self.box.git("status", "--porcelain"), "")

    def test_push_that_loses_a_race_starts_again(self) -> None:
        """The second attempt works from the new develop."""
        self.diverge("1.5.0", "1.5.0b4")
        self.reject_pushes(1)

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertIn("attempt 1 of 3", result.text)
        self.assertEqual(self.box.version("origin/develop"), "1.5.0")

    def test_gives_up_after_three_attempts(self) -> None:
        """Then it is merged by hand."""
        self.diverge("1.5.0", "1.5.0b4")
        before = self.develop()
        self.reject_pushes(3)

        result = self.box.script("version.sh", "sync-develop")

        self.assertEqual(result.code, 1)
        self.assertIn("Could not push main into develop", result.text)
        self.assertEqual(self.develop(), before)

    def reject_pushes(self, count: int) -> None:
        """Make the origin refuse the next pushes to develop, as a race would."""
        counter = self.box.root / "rejected"
        counter.write_text("0", "utf-8")
        hook = self.box.origin / "hooks" / "pre-receive"
        hook.write_text(
            "#!/usr/bin/env bash\n"
            f'done_="$(cat "{counter}")"\n'
            f'if [[ "$done_" -lt {count} ]]; then\n'
            f'  echo $((done_ + 1)) > "{counter}"\n'
            "  exit 1\n"
            "fi\n",
            "utf-8",
        )
        hook.chmod(0o755)
