import unittest

from service.domain import semantics


def notice(identity, **changes):
    record = {'scope': 'yard', 'lease': 'South Annex', 'use': 'assembly', 'status': 'allow', 'amendment': 1,
              'predecessor': 0, 'effective': '2026-01-01', 'bulletin': 'Yard 1 annex'}
    return dict(semantics.clean(record | changes), id=identity)


class LeaseWatermarks(unittest.TestCase):
    def lookup(self, rows, **changes):
        query = {'scope': 'yard', 'lease': 'south annex', 'use': 'assembly', 'day': '2026-10-01'}
        return semantics.search(rows, semantics.query(query | changes))

    def test_identical_postings_are_deduplicated_by_meaning(self):
        response = self.lookup([notice('one'), notice('two', bulletin='Copy notice 2')])
        self.assertEqual(len(response['matches']), 1)
        self.assertEqual(len(response['matches'][0]['equivalent_sources']), 2)
        self.assertEqual(response['outcome'], 'covenant_allow')

    def test_different_meanings_for_same_amendment_prevent_resolution(self):
        _, errors = semantics.diagnose([notice('one'), notice('two', status='deny')])
        self.assertEqual(errors[0]['suspected_cause'], 'duplicate_amendment_conflict')

    def test_missing_predecessor_reports_the_contiguous_watermark(self):
        lost = notice('third', amendment=3, predecessor=2)
        _, errors = semantics.diagnose([notice('one'), lost])
        self.assertEqual(errors[0]['contiguous_watermark'], 1)
        self.assertEqual(errors[0]['amendment'], 3)

    def test_as_of_watermark_reads_prior_permission(self):
        newer = notice('second', amendment=2, predecessor=1, status='withdrawn', effective='2026-06-01')
        self.assertEqual(self.lookup([notice('one'), newer])['outcome'], 'covenant_withdrawn')
        self.assertEqual(self.lookup([notice('one'), newer], watermark=1)['outcome'], 'covenant_allow')

    def test_expired_amendment_does_not_restore_prior_rule_implicitly(self):
        newer = notice('second', amendment=2, predecessor=1, effective='2026-06-01', until='2026-08-01')
        self.assertEqual(self.lookup([notice('one'), newer])['outcome'], 'covenant_not_published_for_day')

    def test_amendment_effective_date_cannot_move_backwards(self):
        newer = notice('second', amendment=2, predecessor=1, effective='2025-06-01')
        _, errors = semantics.diagnose([notice('one'), newer])
        self.assertEqual(errors[0]['suspected_cause'], 'effective_date_moves_backwards')
