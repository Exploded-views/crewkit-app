"""Rules on .github/workflows/ci.yml that keep CI fast and complete. Text checks only."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
SPECS = sorted(p.name for p in (ROOT / "tests" / "mutants").glob("*.json"))


def jobs(text):
    """{job id: its text} for the top-level jobs."""
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([a-z][a-z0-9-]*):\n", body)
    return dict(zip(parts[1::2], parts[2::2]))


class ShardTests(unittest.TestCase):
    def shards(self):
        return re.findall(r"(?m)^ +specs: \"([^\"]+)\"$", CI)

    def test_every_mutation_spec_runs_in_exactly_one_shard(self):
        named = [name for line in self.shards() for name in line.split()]
        self.assertEqual(sorted(named), SPECS)

    def test_there_are_several_shards_and_none_is_empty(self):
        shards = self.shards()
        self.assertGreaterEqual(len(shards), 3)
        self.assertTrue(all(line.split() for line in shards))

    def test_the_mutation_step_runs_its_shard_specs(self):
        self.assertIn('read -ra names <<< "$NAMES"', jobs(CI)["mutants"])
        self.assertIn('python3 tools/mutate.py "${names[@]/#/tests/mutants/}"', jobs(CI)["mutants"])
        self.assertIn("NAMES: ${{ matrix.specs }}", jobs(CI)["mutants"])
        self.assertIn("fail-fast: false", jobs(CI)["mutants"])

    def test_no_spec_runs_the_whole_suite(self):
        for name in SPECS:
            suite = json.loads((ROOT / "tests" / "mutants" / name).read_text(encoding="utf-8"))["suite"]
            self.assertNotIn("discover", suite, name)


class GateTests(unittest.TestCase):
    def test_every_job_has_a_timeout_of_at_most_20_minutes(self):
        for name, text in jobs(CI).items():
            minutes = re.search(r"(?m)^    timeout-minutes: (\d+)$", text)
            self.assertIsNotNone(minutes, name)
            self.assertLessEqual(int(minutes.group(1)), 20, name)

    def test_ci_ok_needs_every_other_job_runs_always_and_fails_unless_all_succeeded(self):
        all_jobs = jobs(CI)
        gate = all_jobs["ci-ok"]
        needs = re.search(r"(?m)^    needs: \[([^\]]*)\]$", gate)
        self.assertIsNotNone(needs)
        self.assertEqual(sorted(n.strip() for n in needs.group(1).split(",")), sorted(set(all_jobs) - {"ci-ok"}))
        self.assertIn("if: always()", gate)
        for name in set(all_jobs) - {"ci-ok"}:
            self.assertIn("needs." + name + ".result", gate, name)

    def test_ci_ok_compares_each_needs_result_to_success(self):
        gate = jobs(CI)["ci-ok"]
        self.assertIn("TESTS: ${{ needs.tests.result }}", gate)
        self.assertIn("MUTANTS: ${{ needs.mutants.result }}", gate)
        self.assertIn('[ "$TESTS" = success ]', gate)
        self.assertIn('[ "$MUTANTS" = success ]', gate)

    def test_permissions_stay_read_only(self):
        self.assertIn("permissions:\n  contents: read\n", CI)
        self.assertNotRegex(CI, r"(?m)^ +permissions:")


if __name__ == "__main__":
    unittest.main()
