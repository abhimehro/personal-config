"""Local contract tests for the workflows that consume Trunk CI plans."""

import re
import shutil
import subprocess  # nosec B404
import tempfile
import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
SECURITY_JOBS = (
    "workflow-integrity",
    "trufflehog-secrets",
    "gitleaks-secrets",
    "shellcheck-security",
    "dependency-scan",
    "codeql-analysis",
    "sbom-generation",
)
VERDICT_JOBS = {
    "code-quality": (
        "recap-tools-smoke",
        "shell-quality",
        "python-quality",
        "security-gate",
        "test",
    ),
    "security-scan": SECURITY_JOBS,
    "mac-audit": ("shellcheck", "audit"),
}
MATRIX_JOBS = (
    ("security-scan", "codeql-analysis", "language", {"javascript", "python"}),
    ("mac-audit", "audit", "os", {"macos-15", "macos-26"}),
)
NEEDS_RESULT = re.compile(r"\$\{\{\s*needs\.([a-z0-9-]+)\.result\s*\}\}")


def expression(value):
    return " ".join(value.strip().removeprefix("${{").removesuffix("}}").split())


class TestDynamicCIWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jobs = {
            name: yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))[
                "jobs"
            ]
            for name in VERDICT_JOBS
        }

    def test_filter_only_runs_for_pull_requests_or_trunk_queue_refs(self):
        for workflow, jobs in self.jobs.items():
            with self.subTest(workflow=workflow):
                self.assertCountEqual(
                    expression(jobs["dynamic-ci"]["if"]).split(" || "),
                    [
                        "github.event_name == 'pull_request'",
                        "startsWith(github.ref, 'refs/heads/trunk-merge/')",
                    ],
                )

    def test_filter_exposes_each_consumed_output_from_the_trunk_step(self):
        for workflow, job_ids in VERDICT_JOBS.items():
            with self.subTest(workflow=workflow):
                filter_job = self.jobs[workflow]["dynamic-ci"]
                trunk_step = next(
                    step for step in filter_job["steps"] if step.get("id") == "dynamic-ci"
                )
                self.assertRegex(
                    trunk_step["uses"], r"^trunk-io/dynamic-ci@[0-9a-f]{40}$"
                )
                self.assertEqual(
                    expression(trunk_step["with"]["token"]), "secrets.TRUNK_API_TOKEN"
                )
                self.assertEqual(
                    filter_job["permissions"],
                    {"contents": "read", "pull-requests": "read"},
                )
                matrix_outputs = [
                    f"{job_id}-exclude"
                    for name, job_id, _, _ in MATRIX_JOBS
                    if name == workflow
                ]
                for output in (*job_ids, *matrix_outputs):
                    self.assertEqual(
                        expression(filter_job["outputs"][output]),
                        f"steps.{trunk_step['id']}.outputs.{output}",
                    )

    def test_job_gates_allow_missing_verdicts_and_honor_cancellation(self):
        # Only an explicit false skips a job. Missing outputs are normal for
        # pushes and scheduled runs where the filter itself did not run.
        for workflow, job_ids in VERDICT_JOBS.items():
            for job_id in job_ids:
                with self.subTest(workflow=workflow, job=job_id):
                    job = self.jobs[workflow][job_id]
                    needs = ["dynamic-ci"]
                    verdict = f"needs.dynamic-ci.outputs.{job_id} != 'false'"
                    guards = ["!cancelled()", verdict]
                    if (workflow, job_id) == ("mac-audit", "shellcheck"):
                        # The audit still needs its prerequisite when only
                        # ShellCheck receives a skip verdict.
                        guards[1] = (
                            f"({verdict} || needs.dynamic-ci.outputs.audit != 'false')"
                        )
                    if (workflow, job_id) == ("mac-audit", "audit"):
                        needs.append("shellcheck")
                        guards.append("needs.shellcheck.result == 'success'")
                    self.assertCountEqual(job["needs"], needs)
                    self.assertCountEqual(expression(job["if"]).split(" && "), guards)

    def test_matrix_uses_its_own_exclusions_and_defaults_to_all_variants(self):
        for workflow, job_id, axis, variants in MATRIX_JOBS:
            with self.subTest(workflow=workflow, job=job_id):
                strategy = self.jobs[workflow][job_id]["strategy"]
                self.assertIs(strategy["fail-fast"], False)
                self.assertCountEqual(strategy["matrix"][axis], variants)
                self.assertEqual(
                    expression(strategy["matrix"]["exclude"]),
                    f"fromJSON(needs.dynamic-ci.outputs.{job_id}-exclude || '[]')",
                )

    def run_report(self, job, results):
        """Substitute fixed GitHub result fixtures and run the actual step in Bash."""
        bash = shutil.which("bash")
        self.assertIsNotNone(bash, "Bash is required to run the workflow report step")
        script = job["steps"][0]["run"]
        script = NEEDS_RESULT.sub(lambda match: results[match[1]], script)
        self.assertNotIn("${{", script, "Unhandled GitHub expression in reporting step")
        with tempfile.TemporaryDirectory() as directory:
            return subprocess.run(  # nosec B603
                [bash, "--noprofile", "--norc", "-e", "-c", script],
                cwd=directory,
                env={"PATH": "/usr/bin:/bin"},
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )

    REPORTING_JOBS = (
        ("security-scan", "codeql-pass", ("codeql-analysis",)),
        ("mac-audit", "audit-pass", ("audit", "shellcheck")),
    )
    ACCEPTED_STATUSES = ("success", "skipped")
    REJECTED_STATUSES = ("failure", "cancelled", "")

    def assert_report_returns(self, job, results, returncode):
        result = self.run_report(job, results)
        self.assertEqual(result.returncode, returncode, result.stderr)

    def assert_reporting_job_wiring(self, job, dependencies):
        self.assertCountEqual(job["needs"], dependencies)
        self.assertEqual(expression(job["if"]), "!cancelled()")

    def assert_reporting_job_accepts_statuses(self, job, dependencies):
        for status in self.ACCEPTED_STATUSES:
            self.assert_report_returns(job, dict.fromkeys(dependencies, status), 0)

    def assert_reporting_job_rejects_status(self, job, dependencies, dependency, status):
        results = dict.fromkeys(dependencies, "skipped")
        results[dependency] = status
        self.assert_report_returns(job, results, 1)

    def assert_reporting_job_rejects_bad_dependencies(self, job, dependencies, dependency):
        for status in self.REJECTED_STATUSES:
            self.assert_reporting_job_rejects_status(
                job, dependencies, dependency, status
            )

    def assert_reporting_job_rejects_each_dependency(self, job, dependencies):
        for dependency in dependencies:
            self.assert_reporting_job_rejects_bad_dependencies(
                job, dependencies, dependency
            )

    def assert_reporting_job_behavior(self, workflow, job_id, dependencies):
        job = self.jobs[workflow][job_id]
        self.assert_reporting_job_wiring(job, dependencies)
        self.assert_reporting_job_accepts_statuses(job, dependencies)
        self.assert_reporting_job_rejects_each_dependency(job, dependencies)

    def test_matrix_checks_accept_skips_but_reject_any_bad_dependency(self):
        for workflow, job_id, dependencies in self.REPORTING_JOBS:
            with self.subTest(workflow=workflow, job=job_id):
                self.assert_reporting_job_behavior(workflow, job_id, dependencies)

    def test_security_summary_flags_each_failed_or_cancelled_scan(self):
        job = self.jobs["security-scan"]["summary"]
        self.assertCountEqual(job["needs"], SECURITY_JOBS)
        mixed_results = {
            scan: ("skipped" if index % 2 else "success")
            for index, scan in enumerate(SECURITY_JOBS)
        }
        for results in (mixed_results, dict.fromkeys(SECURITY_JOBS, "skipped")):
            with self.subTest(results=results):
                result = self.run_report(job, results)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("All security scans passed or were skipped", result.stdout)

        for scan in SECURITY_JOBS:
            for status in ("failure", "cancelled"):
                with self.subTest(scan=scan, status=status):
                    result = self.run_report(job, {**mixed_results, scan: status})
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("Some security scans failed", result.stdout)
                    self.assertNotIn("All security scans passed", result.stdout)
