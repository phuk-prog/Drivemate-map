import json
import unittest
from tools.ci_failure_learning import review

class FailureLearningTest(unittest.TestCase):
    def result(self, previous=(), run=10, attempt=1):
        return review(7, run, attempt, 'a'*40, [
            {'id': 1, 'name': 'private journey', 'conclusion': 'failure',
             'steps': [{'name': 'secret map fixture address', 'conclusion': 'failure'}]},
            {'id': 2, 'name': 'passed', 'conclusion': 'success', 'steps': []}], previous)

    def test_history_deduplicates_attempts_of_same_run(self):
        first = self.result()
        again = self.result([first, first], attempt=2)
        self.assertEqual(again['failures'][0]['occurrences_in_retained_runs'], 1)
        self.assertFalse(again['failures'][0]['recurring_stage'])
        later = self.result([first, again], run=11)
        self.assertEqual(later['failures'][0]['occurrences_in_retained_runs'], 2)
        self.assertTrue(later['failures'][0]['recurring_stage'])

    def test_report_excludes_names_and_passed_jobs(self):
        result = self.result()
        self.assertEqual(len(result['failures']), 1)
        self.assertEqual(result['failures'][0]['category'], 'pinned-data')
        encoded = json.dumps(result)
        for private in ('private journey', 'secret map fixture address', 'passed'):
            self.assertNotIn(private, encoded)

    def test_runner_timeout_without_steps_is_recorded(self):
        result = review(7, 10, 1, 'a'*40,
            [{'id': 1, 'name': 'runner', 'conclusion': 'timed_out', 'steps': []}], [])
        self.assertEqual(len(result['failures']), 1)

    def test_old_schema_does_not_count_as_history(self):
        first = self.result()
        first['schema'] = 2
        result = self.result([first], run=11)
        self.assertEqual(result['failures'][0]['occurrences_in_retained_runs'], 1)
