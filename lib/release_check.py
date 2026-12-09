#!/usr/bin/env python3
"""The release checks of the organization's release requirement (Requirement 34), for this repository. Standard library only; it reads git and files and changes nothing.

  python3 -I tools/release_check.py check --tag vX.Y.Z[-stage.N] [--ref REF] [--pre-tag] [--default-branch origin/main]
  python3 -I tools/release_check.py notes --tag vX.Y.Z[-stage.N] [--ref REF]
  python3 -I tools/release_check.py checks --json FILE [--ignore NAME ...] [--require NAME ...]
  python3 -I tools/release_check.py rc-for --tag vX.Y.Z [--ref REF]

`check` is the tag check (run in the release workflow, with the tag) and the pre-tag check (run by the maintainer on the commit before
the tag exists: `--pre-tag`). The manifest holds the target version and never the stage, so the tag's `vX.Y.Z` is compared with the
`VERSION` file at the commit and with the `## [X.Y.Z] - date` section of CHANGELOG.md at the commit. The commit must be on the default
branch. With a tag that exists (no `--pre-tag`) the tag must be an annotated tag that points at that commit. A FINAL tag must point at
the same commit as an existing `-rc.N` tag of the same X.Y.Z (final = the commit of the accepted candidate; it never rebuilds).
`notes` prints the release notes: the changelog section, with a first line that says which candidate it is.
`checks` reads the check runs of a commit (the JSON of `gh api repos/OWNER/REPO/commits/SHA/check-runs --paginate`) and fails unless
every run, apart from the ignored names, finished and succeeded (skipped and neutral count as fine), and every required name is there.
`rc-for` prints the name of the newest `-rc.N` tag of the same X.Y.Z that points at the commit (exit 1 when there is none).
"""
import argparse
import json
import re
import subprocess
import sys

TAG = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.([1-9]\d*))?$")
VERSION_LINE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
OK_CONCLUSIONS = {"success", "skipped", "neutral"}


def parse_tag(tag):
    """(core, stage, number) for a tag like v0.1.0-rc.2: ('0.1.0', 'rc', 2); a final gives ('0.1.0', None, None). None when the shape is wrong."""
    m = TAG.fullmatch(tag or "")
    if not m:
        return None
    return "%s.%s.%s" % m.group(1, 2, 3), m.group(4), int(m.group(5)) if m.group(5) else None


def git(repo, *args):
    done = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout.strip(), done.stderr.strip()


def commit_of(repo, ref):
    code, out, _ = git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return out if code == 0 else None


def changelog_section(text, core):
    """The lines under `## [core] - date`, up to the next `## ` heading, or None when there is no such dated section."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^## \[" + re.escape(core) + r"\] - \d{4}-\d{2}-\d{2}\s*$", line):
            start = i
            break
    if start is None:
        return None
    body = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body).strip("\n")


def rc_tags(repo, core):
    """{tag: commit} for every `vCORE-rc.N` tag."""
    code, out, _ = git(repo, "tag", "--list", "v%s-rc.*" % core)
    found = {}
    for name in out.splitlines():
        parsed = parse_tag(name)
        if parsed and parsed[0] == core and parsed[1] == "rc" and git(repo, "cat-file", "-t", "refs/tags/" + name)[1] == "tag":
            sha = commit_of(repo, "refs/tags/" + name)
            if sha:
                found[name] = sha
    return found


def check(repo, tag, ref, pre_tag, default_branch):
    """A list of problems; empty when the tag (or, with pre_tag, the commit) may be released."""
    problems = []
    parsed = parse_tag(tag)
    if not parsed:
        return ["the tag %r is not vX.Y.Z or vX.Y.Z-alpha|beta|rc.N" % tag]
    core, stage, _ = parsed
    sha = commit_of(repo, ref or "HEAD") if pre_tag else commit_of(repo, "refs/tags/" + tag)
    if not sha:
        return ["cannot resolve %s" % ((ref or "HEAD") if pre_tag else "refs/tags/" + tag)]
    if pre_tag:
        # a tag is never moved: if the name is taken, locally or on the remote (after git fetch --tags), the version is gone
        if git(repo, "rev-parse", "--verify", "--quiet", "refs/tags/" + tag)[0] == 0:
            problems.append("the tag %s already exists: a tag is never moved, use the next number" % tag)
    else:
        code, kind, _ = git(repo, "cat-file", "-t", "refs/tags/" + tag)
        if code != 0:
            problems.append("the tag %s does not exist" % tag)
        elif kind != "tag":
            problems.append("the tag %s is not an annotated tag (git tag -a)" % tag)
        if ref:
            want = commit_of(repo, ref)
            if want and want != sha:
                problems.append("the tag %s points at %s, not at %s" % (tag, sha, want))
    code, version, _ = git(repo, "show", "%s:VERSION" % sha)
    version = version.strip()
    if code != 0:
        problems.append("the commit has no VERSION file")
    elif not VERSION_LINE.fullmatch(version):
        problems.append("VERSION holds %r: it must be exactly X.Y.Z, never a stage" % version)
    elif version != core:
        problems.append("VERSION is %s but the tag is for %s" % (version, core))
    code, text, _ = git(repo, "show", "%s:CHANGELOG.md" % sha)
    section = changelog_section(text, core) if code == 0 else None
    if section is None:
        problems.append("CHANGELOG.md has no '## [%s] - YYYY-MM-DD' section at the commit" % core)
    elif not section.strip():
        problems.append("the CHANGELOG.md section for %s is empty" % core)
    code, _, _ = git(repo, "merge-base", "--is-ancestor", sha, default_branch)
    if code != 0:
        problems.append("the commit %s is not on %s" % (sha, default_branch))
    if stage is None:
        rcs = rc_tags(repo, core)
        if not any(rc_sha == sha for rc_sha in rcs.values()):
            problems.append("a final tag must be the commit of an existing v%s-rc.N tag (found: %s)" % (core, ", ".join(sorted(rcs)) or "none"))
    return problems


def notes(repo, tag, ref):
    parsed = parse_tag(tag)
    if not parsed:
        raise SystemExit("the tag %r is not a release tag" % tag)
    core, stage, number = parsed
    sha = commit_of(repo, ref)
    if not sha:
        raise SystemExit("cannot resolve " + ref)
    code, text, _ = git(repo, "show", "%s:CHANGELOG.md" % sha)
    section = changelog_section(text, core) if code == 0 else None
    if section is None:
        raise SystemExit("CHANGELOG.md has no '## [%s] - YYYY-MM-DD' section" % core)
    if not section.strip():
        raise SystemExit("the CHANGELOG.md section for %s is empty" % core)
    head = "Version %s." % core if stage is None else "%s %d of %s." % ({"alpha": "Alpha", "beta": "Beta", "rc": "Release candidate"}[stage], number, core)
    return head + "\n\n" + section + "\n"


def load_runs(text):
    """The check runs from the output of `gh api ... --paginate`: one JSON object per page, written one after the other."""
    decoder = json.JSONDecoder()
    pos, runs = 0, []
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            return {"check_runs": runs}
        obj, pos = decoder.raw_decode(text, pos)
        if isinstance(obj, dict):
            runs.extend(obj.get("check_runs", []))


def runs_problems(data, ignore, require):
    runs = data.get("check_runs", []) if isinstance(data, dict) else []
    problems = []
    seen = set()
    for run in runs:
        name = run.get("name", "")
        if name in ignore:
            continue
        seen.add(name)
        if run.get("status") != "completed":
            problems.append("check %r has not finished (%s)" % (name, run.get("status")))
        elif run.get("conclusion") not in OK_CONCLUSIONS:
            problems.append("check %r finished with %s" % (name, run.get("conclusion")))
    for name in require:
        if name not in seen:
            problems.append("the required check %r is missing" % name)
    if not runs:
        problems.append("the commit has no check runs")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "notes", "rc-for"):
        p = sub.add_parser(name)
        p.add_argument("--tag", required=True)
        p.add_argument("--ref", default=None)
        p.add_argument("--repo", default=".")
        if name == "check":
            p.add_argument("--pre-tag", action="store_true")
            p.add_argument("--default-branch", default="origin/main")
    p = sub.add_parser("checks")
    p.add_argument("--json", required=True)
    p.add_argument("--ignore", action="append", default=[])
    p.add_argument("--require", action="append", default=[])
    args = ap.parse_args(argv)

    if args.cmd == "checks":
        with open(args.json, encoding="utf-8") as f:
            problems = runs_problems(load_runs(f.read()), set(args.ignore), args.require)
        for line in problems:
            print("FAIL " + line)
        if not problems:
            print("ok: every check run succeeded")
        return 1 if problems else 0
    if args.cmd == "check":
        ref = args.ref
        problems = check(args.repo, args.tag, ref, args.pre_tag, args.default_branch)
        for line in problems:
            print("FAIL " + line)
        if not problems:
            sha = commit_of(args.repo, (ref or "HEAD") if args.pre_tag else "refs/tags/" + args.tag)
            print("ok: %s is releasable at %s%s" % (args.tag, sha, " (pre-tag check; no tag was needed)" if args.pre_tag else ""))
        return 1 if problems else 0
    if args.cmd == "notes":
        sys.stdout.write(notes(args.repo, args.tag, args.ref or "refs/tags/" + args.tag))
        return 0
    parsed = parse_tag(args.tag)
    if not parsed or parsed[1] is not None:
        print("rc-for takes a final tag vX.Y.Z", file=sys.stderr)
        return 2
    sha = commit_of(args.repo, args.ref or "refs/tags/" + args.tag)
    rcs = {t: s for t, s in rc_tags(args.repo, parsed[0]).items() if s == sha}
    if not rcs:
        return 1
    print(sorted(rcs, key=lambda t: parse_tag(t)[2])[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
