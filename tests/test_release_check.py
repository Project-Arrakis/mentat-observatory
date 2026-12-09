"""tools/release_check.py: the release checks of the organization's release requirement (Requirement 34). Each test builds a small git repository in a scratch folder."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(ROOT, "lib")]

import release_check  # noqa: E402

CHANGELOG = "# Changelog\n\n## [Unreleased]\n\n- later\n\n## [0.1.0] - 2026-12-10\n\n### Added\n\n- the first thing\n\n## [0.0.9] - 2026-12-01\n\n- older\n"


@unittest.skipUnless(shutil.which("git"), "needs git")
class ReleaseCheck(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        self.env = dict(os.environ, HOME=home, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")
        self.git("init", "-q", "-b", "main")
        self.write("VERSION", "0.1.0\n")
        self.write("CHANGELOG.md", CHANGELOG)
        self.commit("release 0.1.0")
        self.sha = self.git("rev-parse", "HEAD").strip()
        self.git("update-ref", "refs/remotes/origin/main", self.sha)

    def git(self, *args):
        done = subprocess.run(["git", "-C", self.dir] + list(args), capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", newline="") as f:
            f.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-m", message)

    def tag(self, name, annotated=True):
        if annotated:
            self.git("-c", "commit.gpgsign=false", "tag", "-a", name, "-m", name)
        else:
            self.git("tag", name)

    def problems(self, tag, **kw):
        return release_check.check(self.dir, tag, kw.get("ref"), kw.get("pre_tag", False), "origin/main")

    def test_tag_shapes(self):
        self.assertEqual(release_check.parse_tag("v0.1.0"), ("0.1.0", None, None))
        self.assertEqual(release_check.parse_tag("v12.0.3-rc.10"), ("12.0.3", "rc", 10))
        self.assertEqual(release_check.parse_tag("v1.0.0-beta.1"), ("1.0.0", "beta", 1))
        for bad in ("v1.0.0\n", "1.0.0", "v1.0", "v01.0.0", "v1.0.0-rc1", "v1.0.0-rc.0", "v1.0.0-rc.01", "v1.0.0-final.1", "v1.0.0+build", "design/v1.0.0", ""):
            self.assertIsNone(release_check.parse_tag(bad), bad)

    def test_a_candidate_tag_on_a_good_commit_passes_before_and_after_tagging(self):
        self.assertEqual(self.problems("v0.1.0-beta.1", pre_tag=True), [])
        self.tag("v0.1.0-beta.1")
        self.assertEqual(self.problems("v0.1.0-beta.1"), [])

    def test_the_stage_is_never_in_the_manifest(self):
        self.write("VERSION", "0.1.0-rc.1\n")
        self.commit("stage in the manifest")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        out = self.problems("v0.1.0-rc.1", pre_tag=True)
        self.assertTrue(any("never a stage" in p for p in out), out)

    def test_a_version_that_differs_from_the_tag_is_refused(self):
        out = self.problems("v0.2.0-rc.1", pre_tag=True)
        self.assertTrue(any("VERSION is 0.1.0 but the tag is for 0.2.0" in p for p in out), out)

    def test_a_missing_or_undated_changelog_section_is_refused(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n\n- no date\n")
        self.commit("no date")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        out = self.problems("v0.1.0-rc.1", pre_tag=True)
        self.assertTrue(any("no '## [0.1.0] - YYYY-MM-DD' section" in p for p in out), out)

    def test_a_commit_that_is_not_on_the_default_branch_is_refused(self):
        self.write("a.txt", "x\n")
        self.commit("not merged")
        out = self.problems("v0.1.0-rc.1", pre_tag=True)
        self.assertTrue(any("is not on origin/main" in p for p in out), out)

    def test_a_lightweight_tag_and_a_missing_tag_are_refused(self):
        self.tag("v0.1.0-rc.1", annotated=False)
        self.assertTrue(any("not an annotated tag" in p for p in self.problems("v0.1.0-rc.1")))
        self.assertTrue(any("does not exist" in p or "cannot resolve" in p for p in self.problems("v0.1.0-rc.2")))

    def test_a_tag_must_point_at_the_given_commit(self):
        self.tag("v0.1.0-rc.1")
        self.write("a.txt", "x\n")
        self.commit("later")
        self.assertTrue(any("not at" in p for p in self.problems("v0.1.0-rc.1", ref="HEAD")))
        self.assertEqual(self.problems("v0.1.0-rc.1", ref=self.sha), [])

    def test_a_final_tag_needs_a_candidate_tag_on_the_same_commit(self):
        self.assertTrue(any("existing v0.1.0-rc.N tag" in p for p in self.problems("v0.1.0", pre_tag=True)))
        self.tag("v0.1.0-rc.1")
        self.assertEqual(self.problems("v0.1.0", pre_tag=True), [])
        self.tag("v0.1.0")
        self.assertEqual(self.problems("v0.1.0"), [])

    def test_a_final_tag_on_another_commit_than_the_candidate_is_refused(self):
        self.tag("v0.1.0-rc.1")
        self.write("a.txt", "fix\n")
        self.commit("a fix after the candidate")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        out = self.problems("v0.1.0", pre_tag=True)
        self.assertTrue(any("existing v0.1.0-rc.N tag" in p for p in out), out)
        # the candidate of another version does not count
        self.tag("v0.2.0-rc.1")
        self.assertTrue(any("existing v0.1.0-rc.N tag" in p for p in self.problems("v0.1.0", pre_tag=True)))

    def test_rc_for_names_the_newest_candidate_on_the_commit(self):
        self.tag("v0.1.0-rc.1")
        self.tag("v0.1.0-rc.2")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = release_check.main(["rc-for", "--tag", "v0.1.0", "--ref", self.sha, "--repo", self.dir])
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().strip(), "v0.1.0-rc.2")

    def test_the_pre_tag_check_refuses_a_name_that_is_already_taken(self):
        self.tag("v0.1.0-beta.1")
        self.assertTrue(any("already exists" in p for p in self.problems("v0.1.0-beta.1", pre_tag=True)))
        self.assertEqual(self.problems("v0.1.0-beta.2", pre_tag=True), [])

    def test_text_that_is_not_in_the_windows_code_page_is_read_as_utf8(self):
        with open(os.path.join(self.dir, "CHANGELOG.md"), "wb") as f:
            f.write(("# Changelog" + chr(10) + chr(10) + "## [0.1.0] - 2026-12-10" + chr(10) + chr(10) + "- a check mark " + chr(0x2713) + " and a dash " + chr(0x2014) + " and " + chr(0xe9) + chr(10)).encode("utf-8"))
        self.commit("non-ascii changelog")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(self.problems("v0.1.0-rc.1", pre_tag=True), [])
        _, out, _ = release_check.git(self.dir, "show", "HEAD:CHANGELOG.md")
        self.assertIn(chr(0x2713), out)

    def test_an_empty_changelog_section_is_refused(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## Unreleased\n\n## [0.1.0] - 2026-12-10\n\n## [0.0.9] - 2026-12-01\n\n- older\n")
        self.commit("empty section")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertTrue(any("is empty" in p for p in self.problems("v0.1.0-beta.1", pre_tag=True)))
        with self.assertRaises(SystemExit):
            release_check.notes(self.dir, "v0.1.0-beta.1", "HEAD")

    def test_a_lightweight_candidate_tag_does_not_make_a_final_possible(self):
        self.tag("v0.1.0-rc.1", annotated=False)
        self.assertTrue(any("existing v0.1.0-rc.N tag" in p for p in self.problems("v0.1.0", pre_tag=True)))

    def test_notes_are_the_changelog_section_with_a_first_line_for_the_candidate(self):
        text = release_check.notes(self.dir, "v0.1.0-rc.2", self.sha)
        self.assertTrue(text.startswith("Release candidate 2 of 0.1.0.\n\n"), text)
        self.assertIn("the first thing", text)
        self.assertNotIn("older", text)
        self.assertNotIn("later", text)
        self.assertTrue(release_check.notes(self.dir, "v0.1.0", self.sha).startswith("Version 0.1.0.\n"))
        self.assertTrue(release_check.notes(self.dir, "v0.1.0-beta.1", self.sha).startswith("Beta 1 of 0.1.0.\n"))
        with self.assertRaises(SystemExit):
            release_check.notes(self.dir, "v0.3.0-rc.1", self.sha)

    def test_the_check_run_gate(self):
        good = {"check_runs": [{"name": "test", "status": "completed", "conclusion": "success"},
                               {"name": "optional", "status": "completed", "conclusion": "skipped"}]}
        self.assertEqual(release_check.runs_problems(good, set(), ["test"]), [])
        bad = {"check_runs": [{"name": "test", "status": "completed", "conclusion": "failure"},
                              {"name": "scan", "status": "in_progress", "conclusion": None},
                              {"name": "release", "status": "in_progress", "conclusion": None}]}
        out = release_check.runs_problems(bad, {"release"}, ["test", "vendor drift check"])
        self.assertEqual(len(out), 3, out)
        self.assertTrue(any("finished with failure" in p for p in out))
        self.assertTrue(any("has not finished" in p for p in out))
        self.assertTrue(any("required check 'vendor drift check' is missing" in p for p in out))
        self.assertTrue(release_check.runs_problems({"check_runs": []}, set(), []))

    def test_pages_written_one_after_the_other_are_all_read(self):
        pages = json.dumps({"check_runs": [{"name": "a", "status": "completed", "conclusion": "success"}]}) + "\n" + \
            json.dumps({"check_runs": [{"name": "b", "status": "completed", "conclusion": "failure"}]}) + "\n"
        data = release_check.load_runs(pages)
        self.assertEqual([r["name"] for r in data["check_runs"]], ["a", "b"])
        self.assertEqual(len(release_check.runs_problems(data, set(), [])), 1)
        self.assertEqual(release_check.load_runs("")["check_runs"], [])

    def test_the_cli_exit_codes(self):
        path = os.path.join(self.dir, "runs.json")
        with open(path, "w") as f:
            json.dump({"check_runs": [{"name": "test", "status": "completed", "conclusion": "success"}]}, f)
        self.assertEqual(release_check.main(["checks", "--json", path, "--require", "test"]), 0)
        self.assertEqual(release_check.main(["checks", "--json", path, "--require", "nothing"]), 1)
        self.assertEqual(release_check.main(["check", "--tag", "v0.1.0-rc.1", "--repo", self.dir, "--pre-tag"]), 0)
        self.assertEqual(release_check.main(["check", "--tag", "nonsense", "--repo", self.dir, "--pre-tag"]), 1)


class Repository(unittest.TestCase):
    def test_the_version_file_of_this_repository_holds_only_x_y_z(self):
        with open(os.path.join(ROOT, "VERSION"), encoding="utf-8") as f:
            self.assertRegex(f.read().strip(), release_check.VERSION_LINE.pattern)


if __name__ == "__main__":
    unittest.main()
