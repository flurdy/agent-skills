"""jira-read.py: read-only CLI calls, normalised output, and failures that never read as empty."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SKILLS = SKILL.parent
SCRIPT = SKILL / "scripts" / "jira-read.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "jira-cli"
HELPER_PATH = "~/.agents/skills/pr-status/scripts/jira-read.py"
READ_ONLY = ["--read-only", "--agent", "--no-cache"]

# Replays a planned response per issue key, search page or named operation, and records every argv it was given.
STUB = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
plan = json.loads(os.environ["STUB_PLAN"])
if "validate-jql" in args:
    name = "validate"
elif "search" in args:
    name = "search " + args[args.index("--cursor") + 1] if "--cursor" in args else "search"
elif "--page-all" in args:
    name = args[-1] + " --page-all"
else:
    name = args[-1]
reply = plan.get(name)
if reply is None:
    sys.exit(99)
out = reply["stdout"]
sys.stdout.write(out if isinstance(out, str) else json.dumps(out))
sys.exit(reply["exit_code"])
"""


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


SEVERAL, ZERO = fixture("comment-list-several"), fixture("comment-list-zero")
MISSING, AUTH = fixture("missing-issue"), fixture("auth-rejected")
ISSUE, UNKNOWN_FIELD, ME = fixture("issue-get"), fixture("issue-get-unknown-field"), fixture("user-me")
FIRST, LAST, NO_ISSUES = fixture("search-page-first"), fixture("search-page-last"), fixture("search-empty")
VALID, BAD_FIELD = fixture("validate-ok"), fixture("validate-bad-field")
JQL = "assignee = currentUser()"
FIELDS = "summary,status,customfield_10020"
JOHN = {"author": "John Roe", "accountId": "account-2", "created": "2026-01-03T15:30:00.000+0000"}


def variant(reply, **metadata):
    changed = json.loads(json.dumps(reply))
    changed["stdout"]["metadata"].update(metadata)
    return changed


class JiraReadTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.bin = Path(scratch.name) / "bin"
        self.bin.mkdir()
        self.stub = self.bin / "jira"
        self.stub.write_text(STUB.format(python=sys.executable))
        self.stub.chmod(0o755)
        self.log = Path(scratch.name) / "calls.jsonl"
        self.empty = Path(scratch.name) / "empty"
        self.empty.mkdir()

    def read(self, keys, plan, **options):
        return self.call(["latest-comment", *keys], plan, **options)

    def call(self, arguments, plan, cli="stub", path=None):
        env = {"PATH": str(path or self.empty), "STUB_LOG": str(self.log), "STUB_PLAN": json.dumps(plan)}
        if cli == "stub":
            env["JIRA_READ_CLI"] = str(self.stub)
        elif cli:
            env["JIRA_READ_CLI"] = cli
        done = subprocess.run([sys.executable, str(SCRIPT), *arguments],
                              capture_output=True, text=True, env=env, check=False)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return done, calls

    def results(self, keys, plan, **options):
        return self.answer(["latest-comment", *keys], plan, **options)

    def answer(self, arguments, plan, **options):
        done, calls = self.call(arguments, plan, **options)
        return done.returncode, json.loads(done.stdout), calls

    def search(self, plan, *more, jql=JQL, **options):
        return self.answer(["search", "--jql", jql, "--fields", FIELDS, *more], {"validate": VALID, **plan}, **options)

    def test_zero_comments_is_an_answer_not_a_failure(self):
        code, results, _ = self.results(["ABC-1"], {"ABC-1": ZERO})
        self.assertEqual((code, results), (0, {"ABC-1": {"total": 0, "latest": None}}))

    def test_newest_comment_is_chosen_by_creation_time_not_position(self):
        code, results, _ = self.results(["ABC-2"], {"ABC-2": SEVERAL})
        self.assertEqual((code, results), (0, {"ABC-2": {"total": 3, "latest": JOHN}}))

    def test_output_carries_no_comment_body_or_email(self):
        done, _ = self.read(["ABC-2"], {"ABC-2": SEVERAL})
        self.assertNotIn("<body>", done.stdout)
        self.assertNotIn("example.invalid", done.stdout)

    def test_every_call_is_the_fixed_read_only_comment_list(self):
        _, _, calls = self.results(["ABC-1", "ABC-2"], {"ABC-1": ZERO, "ABC-2": SEVERAL})
        self.assertEqual(calls, [[*READ_ONLY, "comment", "list", "ABC-1"], [*READ_ONLY, "comment", "list", "ABC-2"]])

    def test_repeated_keys_are_read_once(self):
        _, results, calls = self.results(["ABC-1", "ABC-1"], {"ABC-1": ZERO})
        self.assertEqual((list(results), len(calls)), (["ABC-1"], 1))

    def test_default_cli_is_jira_on_path(self):
        code, results, calls = self.results(["ABC-1"], {"ABC-1": ZERO}, cli=None, path=self.bin)
        self.assertEqual((code, results["ABC-1"]["total"], len(calls)), (0, 0, 1))

    def test_missing_issue_fails_that_key_only(self):
        code, results, calls = self.results(["ABC-9", "ABC-2"], {"ABC-9": MISSING, "ABC-2": SEVERAL})
        self.assertEqual(code, 1)
        self.assertEqual(results["ABC-9"]["error"], "failed")
        self.assertIn("exit 4", results["ABC-9"]["detail"])
        self.assertEqual(results["ABC-2"], {"total": 3, "latest": JOHN})
        self.assertEqual(len(calls), 2)

    def test_rejected_credentials_are_distinct_and_not_retried_per_key(self):
        code, results, calls = self.results(["ABC-1", "ABC-2"], {"ABC-1": AUTH, "ABC-2": SEVERAL})
        self.assertEqual(code, 1)
        for key in ("ABC-1", "ABC-2"):
            self.assertEqual(results[key]["error"], "auth")
            self.assertIn("AUTH_REJECTED", results[key]["detail"])
        self.assertEqual(len(calls), 1)

    def test_no_cli_is_unavailable_for_every_key(self):
        for cli in (None, "/nonexistent/jira", f"{self.stub} --yes"):
            with self.subTest(cli=cli):
                code, results, calls = self.results(["ABC-1", "ABC-2"], {"ABC-1": ZERO}, cli=cli)
                self.assertEqual(code, 1)
                self.assertEqual({entry["error"] for entry in results.values()}, {"unavailable"})
                self.assertEqual(calls, [])

    def test_malformed_or_contradictory_output_is_a_failure(self):
        replies = {
            "not JSON": {"exit_code": 0, "stdout": "<html>Sign in</html>"},
            "empty": {"exit_code": 0, "stdout": ""},
            "not an object": {"exit_code": 0, "stdout": []},
            "no envelope": {"exit_code": 0, "stdout": {"data": []}},
            "no metadata": {"exit_code": 0, "stdout": {"status": "success", "data": []}},
            "error with exit 0": {**MISSING, "exit_code": 0},
            "success with nonzero exit": {**ZERO, "exit_code": 1},
            "total without comments": variant(ZERO, total=2),
            "comments without total": variant(SEVERAL, total=0),
            "total is not a number": variant(SEVERAL, total="3"),
            "unreadable created": {"exit_code": 0, "stdout": {
                "status": "success", "metadata": {"has_more": False, "total": 1},
                "data": [{"author": {"displayName": "Jane Doe"}, "created": "yesterday"}]}},
        }
        for name, reply in replies.items():
            with self.subTest(name):
                code, results, _ = self.results(["ABC-1"], {"ABC-1": reply})
                self.assertEqual((code, results["ABC-1"]["error"]), (1, "failed"))
                self.assertNotIn("total", results["ABC-1"])

    def test_a_partial_page_is_fetched_in_full_once(self):
        plan = {"ABC-2": variant(SEVERAL, has_more=True, total=40), "ABC-2 --page-all": SEVERAL}
        code, results, calls = self.results(["ABC-2"], plan)
        self.assertEqual((code, results["ABC-2"]["latest"]), (0, JOHN))
        self.assertEqual(calls[1], [*READ_ONLY, "--page-all", "comment", "list", "ABC-2"])
        self.assertEqual(len(calls), 2)

    def test_a_still_partial_list_is_a_failure(self):
        partial = variant(SEVERAL, has_more=True, total=40)
        code, results, calls = self.results(["ABC-2"], {"ABC-2": partial, "ABC-2 --page-all": partial})
        self.assertEqual((code, results["ABC-2"]["error"], len(calls)), (1, "failed", 2))

    def test_anything_but_an_issue_key_is_refused_before_any_call(self):
        for key in ("--yes", "abc-1", "ABC", "ABC-1;id", "ABC-1 --yes"):
            with self.subTest(key=key):
                done, calls = self.read([key], {})
                self.assertEqual((done.returncode, done.stdout, calls), (2, "", []))

    def test_only_documented_operations_exist(self):
        for arguments in ([], ["comment", "add", "ABC-1"], ["latest-comment"], ["issue", "ABC-1"],
                          ["search", "--jql", JQL], ["current-user", "ABC-1"]):
            with self.subTest(arguments=arguments):
                done = subprocess.run([sys.executable, str(SCRIPT), *arguments], capture_output=True, text=True,
                                      env={"PATH": str(self.empty)}, check=False)
                self.assertEqual(done.returncode, 2)

    def test_issue_fields_keep_jiras_own_nesting(self):
        code, results, calls = self.answer(["issue", "ABC-1", "--fields", FIELDS], {"ABC-1": ISSUE})
        issue = results["ABC-1"]
        self.assertEqual((code, issue["key"], list(issue["fields"])), (0, "ABC-1", FIELDS.split(",")))
        self.assertEqual(issue["fields"]["status"]["statusCategory"]["key"], "indeterminate")
        self.assertEqual(issue["fields"]["customfield_10020"][0]["state"], "active")
        self.assertTrue(issue["self"].startswith("https://"))
        self.assertEqual(calls, [[*READ_ONLY, "--full", "--fields", "key,self," + FIELDS, "issue", "get", "ABC-1"]])

    def test_an_empty_field_is_null_and_an_unknown_field_is_absent(self):
        _, results, _ = self.answer(["issue", "ABC-1", "--fields", "summary,duedate"], {"ABC-1": ISSUE})
        self.assertEqual(results["ABC-1"]["fields"], {"summary": "<summary>", "duedate": None})
        _, results, _ = self.answer(["issue", "ABC-1", "--fields", "summary,nosuchfield"], {"ABC-1": UNKNOWN_FIELD})
        self.assertEqual(results["ABC-1"]["fields"], {"summary": "<summary>"})

    def test_issue_and_search_output_carry_no_email(self):
        arguments = ["issue", "ABC-1", "--fields", "assignee"]
        done, _ = self.call(arguments, {"ABC-1": ISSUE})
        self.assertIn("Jane Doe", done.stdout)
        self.assertNotIn("example.invalid", done.stdout)
        done, _ = self.call(["search", "--jql", JQL, "--fields", "assignee"], {"validate": VALID, "search": LAST})
        self.assertIn("Jane Doe", done.stdout)
        self.assertNotIn("example.invalid", done.stdout)

    def test_a_missing_issue_fails_that_key_only(self):
        plan = {"ABC-9": MISSING, "ABC-1": ISSUE}
        code, results, _ = self.answer(["issue", "ABC-9", "ABC-1", "--fields", "summary"], plan)
        self.assertEqual((code, results["ABC-9"]["error"]), (1, "failed"))
        self.assertIn("NOT_FOUND", results["ABC-9"]["detail"])
        self.assertEqual(results["ABC-1"]["fields"], {"summary": "<summary>"})

    def test_an_answer_for_another_issue_is_a_failure(self):
        code, results, _ = self.answer(["issue", "ABC-7", "--fields", "summary"], {"ABC-7": ISSUE})
        self.assertEqual((code, results["ABC-7"]["error"]), (1, "failed"))

    def test_current_user_is_only_the_account_id(self):
        code, result, calls = self.answer(["current-user"], {"me": ME})
        self.assertEqual((code, result), (0, {"accountId": "account-1"}))
        self.assertEqual(calls, [[*READ_ONLY, "user", "me"]])

    def test_current_user_failures_are_errors(self):
        nameless = {"exit_code": 0, "stdout": {"status": "success", "data": {"displayName": "Jane Doe"}}}
        for reply, kind in ((AUTH, "auth"), (nameless, "failed")):
            with self.subTest(kind):
                code, result, _ = self.answer(["current-user"], {"me": reply})
                self.assertEqual((code, result["error"]), (1, kind))
        self.log.unlink()
        code, result, calls = self.answer(["current-user"], {}, cli=None)
        self.assertEqual((code, result["error"], calls), (1, "unavailable", []))

    def test_search_follows_every_page(self):
        code, result, calls = self.search({"search": FIRST, "search cursor-2": LAST})
        self.assertEqual((code, result["isLast"]), (0, True))
        self.assertEqual([issue["key"] for issue in result["issues"]], ["ABC-1", "ABC-3", LAST["stdout"]["data"][0]["key"]])
        self.assertIsNone(result["issues"][1]["fields"]["customfield_10020"])
        query = [*READ_ONLY, "--full", "issue", "search", "--jql", JQL, "--search-fields", FIELDS, "--max-results"]
        self.assertEqual(calls, [[*READ_ONLY, "issue", "validate-jql", "--jql", JQL],
                                 [*query, "50"], [*query, "48", "--cursor", "cursor-2"]])

    def test_search_stopped_by_the_limit_says_it_is_incomplete(self):
        code, result, calls = self.search({"search": FIRST}, "--max", "2")
        self.assertEqual((code, result["isLast"], len(result["issues"]), len(calls)), (0, False, 2, 2))

    def test_an_empty_search_is_an_answer(self):
        code, result, _ = self.search({"search": NO_ISSUES})
        self.assertEqual((code, result), (0, {"isLast": True, "issues": []}))

    def test_a_query_jira_cannot_resolve_never_reads_as_empty(self):
        # The CLI answers an unknown field, status or project with a successful, empty search.
        code, result, calls = self.search({"validate": BAD_FIELD, "search": NO_ISSUES}, jql="nosuchfield = 1")
        self.assertEqual((code, result["error"], len(calls)), (1, "failed", 1))
        self.assertIn("nosuchfield", result["detail"])

    def test_an_unreadable_validation_stops_the_search(self):
        for data in (None, {}, {"queries": []}, {"queries": [{"query": JQL}]}, {"queries": ["?"]}):
            with self.subTest(data=data):
                self.log.unlink(missing_ok=True)
                reply = {"exit_code": 0, "stdout": {"status": "success", "data": data}}
                code, result, calls = self.search({"validate": reply, "search": NO_ISSUES})
                self.assertEqual((code, result["error"], len(calls)), (1, "failed", 1))

    def test_a_failed_page_fails_the_search(self):
        without_cursor = variant(FIRST)
        del without_cursor["stdout"]["metadata"]["cursor"]
        broken = {
            "refused sign-in": ({"search": AUTH}, "auth"),
            "later page refused": ({"search": FIRST, "search cursor-2": AUTH}, "auth"),
            "same cursor again": ({"search": FIRST, "search cursor-2": FIRST}, "failed"),
            "more without a cursor": ({"search": without_cursor}, "failed"),
            "count disagrees": ({"search": variant(NO_ISSUES, count=3)}, "failed"),
            "no has_more": ({"search": variant(NO_ISSUES, has_more=None)}, "failed"),
            "row without a key": ({"search": {"exit_code": 0, "stdout": {
                "status": "success", "data": [{}], "metadata": {"count": 1, "has_more": False}}}}, "failed"),
        }
        for name, (plan, kind) in broken.items():
            with self.subTest(name):
                code, result, _ = self.search(plan)
                self.assertEqual((code, result["error"]), (1, kind))
                self.assertNotIn("issues", result)

    def test_option_like_or_malformed_arguments_are_refused_before_any_call(self):
        for arguments in (["search", "--jql=--yes", "--fields", "summary"], ["search", "--jql", " ", "--fields", "summary"],
                          ["search", "--jql", JQL, "--fields=--yes"], ["search", "--jql", JQL, "--fields", "*all"],
                          ["search", "--jql", JQL, "--fields", "summary", "--max", "0"],
                          ["issue", "ABC-1", "--fields", "summary,,status"], ["issue", "abc-1", "--fields", "summary"]):
            with self.subTest(arguments=arguments):
                done, calls = self.call(arguments, {})
                self.assertEqual((done.returncode, done.stdout, calls), (2, "", []))


class JiraCliGrantTest(unittest.TestCase):
    def test_no_skill_grants_the_jira_cli_itself(self):
        for skill_file in sorted(SKILLS.glob("*/SKILL.md")):
            grants = re.search(r'^allowed-tools: "(.*)"$', skill_file.read_text().split("---", 2)[1], re.M)
            for grant in (grants[1].split(",") if grants else []):
                with self.subTest(skill=skill_file.parent.name, grant=grant.strip()):
                    self.assertIsNone(re.match(r"Bash\((\S*/)?jira[ :)]", grant.strip()))

    @staticmethod
    def grants(skill_file):
        found = re.search(r'^allowed-tools: "(.*)"$', skill_file.read_text().split("---", 2)[1], re.M)
        return {grant.strip() for grant in found[1].split(",")} if found else set()

    def test_jira_reading_skills_link_the_shared_contract(self):
        for skill_file in sorted(SKILLS.glob("*/SKILL.md")):
            # Confluence reads its /wiki paths through the Jira adapter under its own reader rules.
            if skill_file.parent.name == "confluence" or not {"mcp__jira__jira_get", "mcp__jira__*"} & self.grants(skill_file):
                continue
            with self.subTest(skill=skill_file.parent.name):
                self.assertRegex(skill_file.read_text(), r"\((\.\./pr-status/)?references/read-backends\.md[#)]")

    def test_jira_grants_stay_least_privilege(self):
        helper = f"Bash({HELPER_PATH}:*)"
        for skill_file in sorted(SKILLS.glob("*/SKILL.md")):
            grants, text = self.grants(skill_file), skill_file.read_text()
            used = re.search(re.escape(HELPER_PATH) + r" (latest-comment|issue|search|current-user)\b", text)
            with self.subTest(skill=skill_file.parent.name):
                self.assertNotIn("mcp__jira__*", grants)
                self.assertEqual(helper in grants, bool(used))

    def test_pr_status_reads_jira_through_the_helper(self):
        text = (SKILLS / "pr-status" / "SKILL.md").read_text()
        frontmatter = text.split("---", 2)[1]
        self.assertIn(f"Bash({HELPER_PATH}:*)", frontmatter)
        self.assertIn(f"{HELPER_PATH} latest-comment", text)
        self.assertIn("mcp__jira__jira_get", frontmatter)
        self.assertIn("(references/read-backends.md)", text)
        reference = (SKILL / "references" / "read-backends.md").read_text()
        self.assertIn(f"Bash({HELPER_PATH}:*)", reference)
        self.assertNotIn("~/.agents/skills/jira-ticket/", text + reference)


if __name__ == "__main__":
    unittest.main()
