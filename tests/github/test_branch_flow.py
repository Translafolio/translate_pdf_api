"""The branch flow of pull requests: work branch > develop > main."""

import unittest

from ..support.workflow import Result, Sandbox

_HOSTILE = "feature/$(touch PWNED1);`touch PWNED2`'\"; touch PWNED3 #"


class BranchFlowTest(unittest.TestCase):
    """pull-request.yml runs the script on every pull request."""

    def setUp(self) -> None:
        self.box = Sandbox(self)
        self.box.start("1.2.0")

    def check(
        self,
        base: str,
        head: str,
        sha: str | None = None,
        repo: str = "owner/repo",
    ) -> Result:
        """Run the check as the workflow does, with the pull request's data."""
        return self.box.script(
            "branch-flow.sh",
            env={
                "BASE_REF": base,
                "HEAD_REF": head,
                "HEAD_REPO": repo,
                "REPO": "owner/repo",
                "HEAD_SHA": sha or self.box.git("rev-parse", head),
            },
        )

    def stable_release_on_main(self) -> None:
        """main has a commit that develop has not got, as after a release."""
        self.box.release_version("main", "1.3.0")

    def branch(self, name: str, start: str) -> str:
        """A work branch with a commit, started from ``start``. Returns the commit."""
        self.box.git("checkout", "-b", name, start)
        sha = self.box.commit("fix: work", {"work.txt": name})
        self.box.git("push", "origin", name)
        return sha

    def test_develop_into_main(self) -> None:
        """The only way into main."""
        result = self.check("main", "develop")

        self.assertEqual(result.code, 0, result.text)
        self.assertIn("Branch flow is fine: develop into main.", result.stdout)

    def test_work_branch_into_main_fails(self) -> None:
        """It goes into develop first."""
        self.branch("feature/a", "origin/develop")

        result = self.check("main", "feature/a")

        self.assertEqual(result.code, 1)
        self.assertIn("Only develop can be merged into main", result.text)

    def test_fork_named_develop_into_main_fails(self) -> None:
        """Only the branch of this repository counts, not the name."""
        result = self.check("main", "develop", repo="stranger/repo")

        self.assertEqual(result.code, 1)
        self.assertIn("Only develop can be merged into main", result.text)

    def test_work_branch_into_develop(self) -> None:
        """The normal pull request."""
        self.branch("feature/a", "origin/develop")

        result = self.check("develop", "feature/a")

        self.assertEqual(result.code, 0, result.text)

    def test_work_branch_into_develop_after_a_release(self) -> None:
        """main is ahead, but the branch was made from develop."""
        self.stable_release_on_main()
        self.branch("fix/a", "origin/develop")

        result = self.check("develop", "fix/a")

        self.assertEqual(result.code, 0, result.text)

    def test_branch_made_from_main_is_rejected(self) -> None:
        """Merging it would pull a stable release into develop."""
        self.stable_release_on_main()
        self.branch("feature/a", "origin/main")

        result = self.check("develop", "feature/a")

        self.assertEqual(result.code, 1)
        self.assertIn("chore: version 1.3.0", result.stdout)
        self.assertIn("was not made from develop", result.text)

    def test_fork_branch_made_from_main_is_rejected(self) -> None:
        """A fork is held to the same rule."""
        self.stable_release_on_main()
        sha = self.branch("feature/a", "origin/main")

        result = self.check("develop", "develop", sha=sha, repo="stranger/repo")

        self.assertEqual(result.code, 1)
        self.assertIn("was not made from develop", result.text)

    def test_other_bases_fail(self) -> None:
        """Pull requests go into develop or main."""
        for base in ("release/v1.2.0", "feature/a", ""):
            with self.subTest(base=base):
                result = self.check(base, "develop")

                self.assertEqual(result.code, 1)
                self.assertIn("go into develop or main", result.text)

    def test_hostile_branch_name_runs_nothing(self) -> None:
        """Branch names are data, whichever way the pull request goes."""
        sha = self.branch("fix/a", "origin/develop")
        for base in ("main", "develop"):
            with self.subTest(base=base):
                result = self.check(base, _HOSTILE, sha=sha)

                self.assertEqual(result.code, 0 if base == "develop" else 1)
                self.assertEqual(sorted(self.box.work.glob("PWNED*")), [])
                self.assertEqual(sorted(self.box.root.glob("PWNED*")), [])
