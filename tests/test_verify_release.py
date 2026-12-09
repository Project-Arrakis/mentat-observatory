"""lib/verify-release.sh: production installs a final annotated tag that is on origin/main; a test target also a candidate tag or a commit id (Requirement 34)."""
import os, shutil, subprocess, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERIFY = os.path.join(ROOT, "lib", "verify-release.sh")


class VerifyCommit(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = dict(os.environ, HOME=self.home, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")
        self.git("init", "-q", "-b", "main")
        with open(os.path.join(self.dir, "a.txt"), "w") as f:
            f.write("one\n")
        self.git("add", "a.txt")
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-m", "first")
        self.first = self.git("rev-parse", "HEAD").strip()
        self.git("update-ref", "refs/remotes/origin/main", self.first)  # as after a fetch: the commit is on main

    def git(self, *args):
        done = subprocess.run(["git", "-C", self.dir] + list(args), capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def run_test(self, *args):
        return self.run_check("--target", "test", *args)

    def run_check(self, *args):
        done = subprocess.run(["sh", VERIFY] + list(args), capture_output=True, text=True, env=self.env)
        return done.returncode, done.stdout + done.stderr

    def test_the_exact_commit_of_a_clean_checkout_is_ok(self):
        code, out = self.run_test(self.first, self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn("ok " + self.first, out)

    def test_another_commit_is_refused_and_both_ids_are_named(self):
        with open(os.path.join(self.dir, "a.txt"), "w") as f:
            f.write("two\n")
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-a", "-m", "second")
        code, out = self.run_test(self.first, self.dir)
        self.assertEqual(code, 1)
        self.assertIn(self.first, out)
        self.assertIn(self.git("rev-parse", "HEAD").strip(), out)

    def test_a_changed_or_an_untracked_file_is_refused(self):
        with open(os.path.join(self.dir, "a.txt"), "w") as f:
            f.write("changed\n")
        self.assertEqual(self.run_test(self.first, self.dir)[0], 1)
        self.git("checkout", "--", "a.txt")
        self.assertEqual(self.run_test(self.first, self.dir)[0], 0)
        with open(os.path.join(self.dir, "stray.txt"), "w") as f:
            f.write("x\n")
        self.assertEqual(self.run_test(self.first, self.dir)[0], 1)

    def test_a_short_or_odd_id_or_a_missing_folder_is_a_usage_error(self):
        for bad in ("", self.first[:12], self.first.upper(), "main", self.first + "0", "../" + self.first[:37]):
            self.assertEqual(self.run_test(bad, self.dir)[0], 2, bad)
        self.assertEqual(self.run_test(self.first, os.path.join(self.dir, "nowhere"))[0], 2)

    def test_a_folder_that_is_not_a_checkout_is_refused(self):
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, True)
        self.assertEqual(self.run_test(self.first, other)[0], 1)

    # Requirement 34: production takes a final annotated tag that is on origin/main; a test target also a candidate tag or a commit id.
    def tag(self, name, annotated=True):
        if annotated:
            self.git("-c", "commit.gpgsign=false", "tag", "-a", name, "-m", name)
        else:
            self.git("tag", name)

    def test_production_accepts_a_final_annotated_tag_and_prints_what_it_resolved(self):
        self.tag("v0.1.0")
        code, out = self.run_check("v0.1.0", self.dir)
        self.assertEqual(code, 0, out)
        for line in ("tag      v0.1.0 (annotated)", "commit   " + self.first, "on main  yes", "stage    final", "ok v0.1.0 " + self.first):
            self.assertIn(line, out)

    def test_production_refuses_a_commit_id_and_a_candidate_tag(self):
        self.tag("v0.1.0")
        self.tag("v0.1.0-rc.1")
        self.assertEqual(self.run_check(self.first, self.dir)[0], 2)
        code, out = self.run_check("v0.1.0-rc.1", self.dir)
        self.assertEqual(code, 2)
        self.assertIn("final tag", out)
        self.assertEqual(self.run_check("--target", "prod", self.first, self.dir)[0], 2)

    def test_a_test_target_accepts_a_candidate_tag_and_names_its_stage(self):
        self.tag("v0.1.0-rc.2")
        code, out = self.run_test("v0.1.0-rc.2", self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn("stage    rc.2", out)

    def test_a_lightweight_or_a_missing_tag_is_refused(self):
        self.tag("v0.1.0", annotated=False)
        code, out = self.run_check("v0.1.0", self.dir)
        self.assertEqual(code, 1)
        self.assertIn("not an annotated tag", out)
        code, out = self.run_check("v0.2.0", self.dir)
        self.assertEqual(code, 1)
        self.assertIn("not in this checkout", out)

    def test_a_tag_whose_commit_is_not_on_origin_main_is_refused(self):
        with open(os.path.join(self.dir, "a.txt"), "w") as f:
            f.write("two\n")
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-a", "-m", "second")
        self.tag("v0.1.0")
        code, out = self.run_check("v0.1.0", self.dir)
        self.assertEqual(code, 1)
        self.assertIn("not on origin/main", out)

    def test_a_checkout_without_origin_main_is_refused_with_the_fetch_hint(self):
        self.tag("v0.1.0")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, out = self.run_check("v0.1.0", self.dir)
        self.assertEqual(code, 1)
        self.assertIn("git fetch origin", out)

    def test_odd_tag_names_and_options_are_usage_errors(self):
        for bad in ("v1.0", "v01.0.0", "v1.0.0-rc1", "v1.0.0-rc.0", "v1.0.0-gamma.1", "v1.0.0-alpha.1", "1.0.0", "v1.0.0+x", "v1.0.0\nv1.0.1"):
            self.assertEqual(self.run_test(bad, self.dir)[0], 2, bad)
        self.assertEqual(self.run_check("--target", "staging", "v1.0.0", self.dir)[0], 2)
        self.assertEqual(self.run_check("--bogus", "v1.0.0", self.dir)[0], 2)



if __name__ == "__main__":
    unittest.main()
