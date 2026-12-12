import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from service.application import Application
from service.domain import countersign, projection, workflow
from service.errors import ServiceError
from service.scenario import load_steps, play

ROSTER = ['mia', 'noah', 'olga', 'pim', 'quinn', 'rita']


def shift(name, members):
    return {'shift': name, 'on_duty': members}


def authorization_input(authorization='month-one', groups=None, shifts=None):
    groups = groups or [
        ['mia', 'noah', 'olga'], ['noah', 'olga', 'pim'], ['olga', 'pim', 'quinn'],
        ['pim', 'quinn', 'rita'], ['mia', 'quinn', 'rita'], ['mia', 'noah', 'pim', 'quinn'],
    ]
    shifts = shifts or [
        shift('morning', ['mia', 'noah', 'olga', 'pim']),
        shift('afternoon', ['noah', 'olga', 'pim', 'quinn']),
        shift('night', ['olga', 'pim', 'quinn', 'rita']),
        shift('weekend', ['mia', 'noah', 'quinn', 'rita']),
    ]
    return {'authorization': authorization, 'roster': ROSTER, 'groups': groups, 'shifts': shifts}


class AuthorizationPlanning(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Application(Path(folder.name) / 'countersign.db', workflow.configure, workflow.ACTIONS)

    def test_register_returns_effective_guarantees_and_persists_them(self):
        result = self.app.dispatch('register-countersign-authorization', authorization_input())[0]
        self.assertTrue(result['effective'])
        self.assertTrue(result['resume_groups'])
        self.assertTrue(result['archive_groups'])
        for key in ('guarantee_total', 'resume_shifts', 'both_shifts'):
            self.assertGreaterEqual(result[key], 0)
        self.assertEqual(len(result['digest']), 64)
        reread = self.app.dispatch('read-countersign-authorization', {})[0]
        self.assertEqual(reread['resume_groups'], result['resume_groups'])
        self.assertEqual(reread['archive_groups'], result['archive_groups'])
        self.assertEqual(reread['guarantee_total'], result['guarantee_total'])

    def test_one_group_may_serve_both_desks(self):
        group = [ROSTER[:3]]
        shifts = [shift('s1', ROSTER[:3]), shift('s2', ROSTER[3:]), shift('s3', ROSTER)]
        result = self.app.dispatch('register-countersign-authorization',
                                   authorization_input(groups=group, shifts=shifts))[0]
        self.assertEqual(result['resume_groups'], [sorted(ROSTER[:3])])
        self.assertEqual(result['archive_groups'], [sorted(ROSTER[:3])])
        # With one member away the desk cannot complete; with the full group two shifts work.
        self.assertEqual(result['resume_shifts'], 2)
        # With one member away each desk still staffs one of its two shifts, so the
        # worst month still carries one resume and one archive case per absence.
        self.assertEqual(result['guarantee_total'], 4)
        self.assertEqual(result['both_shifts'], 2)

    def test_repeated_registration_is_rejected_while_one_is_effective(self):
        self.app.dispatch('register-countersign-authorization', authorization_input())
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch('register-countersign-authorization',
                              authorization_input(authorization='month-two'))
        self.assertEqual(caught.exception.code, 'authorization_already_effective')

    def test_inputs_are_validated(self):
        bad_cases = [
            ({'roster': ROSTER[:5]}, 'roster'),
            ({'groups': [['mia', 'noah']]}, 'three or four'),
            ({'groups': [['mia', 'noah', 'mia']]}, 'same reviewer twice'),
            ({'groups': [['mia', 'noah', 'sam']]}, 'absent from the roster'),
            ({'groups': [ROSTER[:3], ROSTER[:3]]}, 'duplicate group'),
            ({'groups': [ROSTER[:3]] * 0}, '1–16'),
            ({'shifts': []}, '1–24'),
            ({'shifts': [shift('s1', ['mia', 'mia'])]}, 'distinct roster'),
        ]
        for override, phrase in bad_cases:
            with self.subTest(phrase=phrase):
                payload = authorization_input()
                payload.update(override)
                with self.assertRaises(ServiceError) as caught:
                    self.app.dispatch('register-countersign-authorization', payload)
                self.assertEqual(caught.exception.status, 422)
                self.assertIn(phrase, caught.exception.response()['error']['message'])

    def test_planner_matches_an_independent_brute_force_reference(self):
        import random
        rnd = random.Random(2026)
        for _ in range(40):
            count = rnd.randint(1, 8)
            groups, seen = [], set()
            while len(groups) < count:
                members = frozenset(rnd.sample(range(6), rnd.choice((3, 4))))
                if members not in seen:
                    seen.add(members)
                    groups.append([ROSTER[i] for i in members])
            shifts = [shift(f's{si}', [ROSTER[i] for i in rnd.sample(range(6), rnd.randint(1, 6))])
                      for si in range(rnd.randint(1, 10))]
            plan = countersign.plan_authorization(ROSTER, [frozenset(g) for g in groups],
                                                  [(s['shift'], frozenset(s['on_duty'])) for s in shifts])
            expected = brute_force(ROSTER, [frozenset(g) for g in groups],
                                   [(s['shift'], frozenset(s['on_duty'])) for s in shifts])
            self.assertEqual((plan['guarantee_total'], plan['resume_shifts'], plan['both_shifts']), expected)

    def test_max_size_plan_finishes_well_inside_the_desk_budget(self):
        import random
        rnd = random.Random(99)
        groups, seen = [], set()
        while len(groups) < 16:
            members = frozenset(rnd.sample(range(6), rnd.choice((3, 4))))
            if members not in seen:
                seen.add(members)
                groups.append([ROSTER[i] for i in members])
        shifts = [shift(f's{i}', [ROSTER[j] for j in rnd.sample(range(6), rnd.randint(2, 6))])
                  for i in range(24)]
        start = time.perf_counter()
        plan = countersign.plan_authorization(ROSTER, [frozenset(g) for g in groups],
                                              [(s['shift'], frozenset(s['on_duty'])) for s in shifts])
        self.assertLess(time.perf_counter() - start, 0.8)
        self.assertTrue(plan['resume_indexes'] and plan['archive_indexes'])
        # Every facing pair shares at least two reviewers, blocking opposite full opinions.
        chosen = [frozenset(groups[i]) for i in plan['resume_indexes']]
        facing = [frozenset(groups[i]) for i in plan['archive_indexes']]
        self.assertTrue(all(len(a & b) >= 2 for a in chosen for b in facing))


def brute_force(roster, groups, shifts):
    full = (1 << len(groups)) - 1

    def shift_count(mask, leave):
        covered = set()
        bits = mask
        while bits:
            b = bits & -bits
            gi = b.bit_length() - 1
            members = groups[gi] if leave == 6 else groups[gi] - {roster[leave]}
            for si, (_, duty) in enumerate(shifts):
                if members <= duty:
                    covered.add(si)
            bits -= b
        return len(covered)

    best = None
    for resume_mask in range(1, full + 1):
        allowed = full
        bits = resume_mask
        while bits:
            b = bits & -bits
            gi = b.bit_length() - 1
            allowed &= sum(1 << b2 for b2 in range(len(groups))
                           if len(groups[gi] & groups[b2]) >= 2)
            bits -= b
        if not allowed:
            continue
        total = min(shift_count(resume_mask, k) + shift_count(allowed, k) for k in range(6))
        resume_guarantee = min(shift_count(resume_mask, k) for k in range(6))
        archive_guarantee = min(shift_count(allowed, k) for k in range(6))
        score = (total, shift_count(resume_mask, 6), min(resume_guarantee, archive_guarantee))
        if best is None or score > best:
            best = score
    return best


class CountersignCaseFlow(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'flow.db'
        self.app = Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        play(self.app, load_steps('fixtures/demo.json'))
        self.app.dispatch('register-countersign-authorization', authorization_input())
        # A fresh report against the current generation backs the old-edition case.
        self.report = self.app.dispatch('check-amendment-watermarks', {'scope': 'tern-mills'})[0]['report']

    def reopen(self):
        return Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)

    def test_open_case_keys_one_reply_to_one_case_and_snapshots_authorization(self):
        opened = self.app.dispatch('open-countersign-case', {
            'reply': 'reply-77', 'report': self.report, 'edition': 'intake-two'})[0]
        self.assertTrue(opened['created'])
        self.assertEqual(opened['status'], 'open')
        self.assertIsNone(opened['conclusion'])
        with self.assertRaises(ServiceError) as caught:
            self.app.dispatch('open-countersign-case', {
                'reply': 'reply-77', 'report': self.report, 'edition': 'intake-two'})
        self.assertEqual(caught.exception.code, 'countersign_case_exists')
        # The report must belong to the named original edition's generation.
        with self.assertRaises(ServiceError) as mismatch:
            self.app.dispatch('open-countersign-case', {
                'reply': 'reply-78', 'report': self.report, 'edition': 'intake-one'})
        self.assertEqual(mismatch.exception.code, 'countersign_report_mismatch')
        with self.assertRaises(ServiceError) as missing:
            self.app.dispatch('open-countersign-case', {
                'reply': 'reply-79', 'report': self.report, 'edition': 'unknown-edition'})
        self.assertEqual(missing.exception.code, 'countersign_report_mismatch')

    def test_full_resume_group_closes_the_case_and_ignores_extra_signatures(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-77', 'report': self.report, 'edition': 'intake-two'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        group = auth['resume_groups'][0]
        for reviewer in group:
            view = self.app.dispatch('record-countersign-signature', {
                'reply': 'reply-77', 'desk': 'resume', 'reviewer': reviewer, 'report': self.report},
                f'sign-resume-{reviewer}')[0]
        self.assertEqual(view['status'], 'closed')
        self.assertEqual(view['conclusion'], 'resume')
        self.assertEqual(view['completed_group'], sorted(group))
        # A slip arriving after closure is retained but cannot reopen or change the case.
        late = self.app.dispatch('record-countersign-signature', {
            'reply': 'reply-77', 'desk': 'resume', 'reviewer': group[0], 'report': self.report})[0]
        self.assertFalse(late['signature_recorded'])
        self.assertEqual(late['status'], 'closed')
        self.assertEqual(late['conclusion'], 'resume')

    def test_archive_group_closes_with_archive_conclusion(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-80', 'report': self.report, 'edition': 'intake-two'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        group = auth['archive_groups'][0]
        for reviewer in group:
            self.app.dispatch('record-countersign-signature', {
                'reply': 'reply-80', 'desk': 'archive', 'reviewer': reviewer, 'report': self.report})
        view = self.app.dispatch('read-countersign-case', {'reply': 'reply-80'})[0]
        self.assertEqual((view['status'], view['conclusion']), ('closed', 'archive'))
        self.assertEqual(len(view['signatures']['archive']), len(group))
        self.assertEqual(view['signatures']['resume'], [])

    def test_partial_signatures_leave_the_case_in_the_open_worklist(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-81', 'report': self.report, 'edition': 'intake-two'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        self.app.dispatch('record-countersign-signature', {
            'reply': 'reply-81', 'desk': 'resume', 'reviewer': auth['resume_groups'][0][0],
            'report': self.report})
        view = self.app.dispatch('read-countersign-case', {'reply': 'reply-81'})[0]
        self.assertEqual(view['status'], 'open')
        open_list = self.app.dispatch('list-countersign-cases', {'status': 'open'})[0]
        self.assertIn('reply-81', [case['reply'] for case in open_list['cases']])

    def test_repeated_request_number_keeps_one_review_per_reviewer_per_desk(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-82', 'report': self.report, 'edition': 'intake-two'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        reviewer = auth['resume_groups'][0][0]
        payload = {'reply': 'reply-82', 'desk': 'resume', 'reviewer': reviewer, 'report': self.report}
        first, replayed = self.app.dispatch('record-countersign-signature', payload, 'paper-slip-1')
        self.assertFalse(replayed)
        again, replayed = self.app.dispatch('record-countersign-signature', payload, 'paper-slip-1')
        self.assertTrue(replayed)
        self.assertEqual(first, again)
        # Same slip content under a new request number still collapses to one distinct reviewer.
        third = self.app.dispatch('record-countersign-signature', payload, 'paper-slip-1b')[0]
        self.assertFalse(third['signature_recorded'])
        with self.app.storage.connection() as db:
            count = db.execute(
                "SELECT count(*) FROM countersign_review WHERE reply='reply-82' AND desk='resume'").fetchone()[0]
        self.assertEqual(count, 1)

    def test_unauthorized_reviewer_cannot_sign_that_desk(self):
        # A roster whose registered groups never include rita keeps her off both desks.
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = Application(Path(folder.name) / 'outsider.db', workflow.configure,
                          workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        play(app, load_steps('fixtures/demo.json'))
        groups = [['mia', 'noah', 'olga'], ['noah', 'olga', 'pim'], ['olga', 'pim', 'quinn'],
                  ['mia', 'noah', 'pim', 'quinn']]
        app.dispatch('register-countersign-authorization', authorization_input(groups=groups))
        report = app.dispatch('check-amendment-watermarks', {'scope': 'tern-mills'})[0]['report']
        app.dispatch('open-countersign-case', {
            'reply': 'reply-83', 'report': report, 'edition': 'intake-two'})
        with self.assertRaises(ServiceError) as caught:
            app.dispatch('record-countersign-signature', {
                'reply': 'reply-83', 'desk': 'resume', 'reviewer': 'rita', 'report': report})
        self.assertEqual(caught.exception.code, 'reviewer_not_authorized')

    def test_one_double_signing_reviewer_cannot_complete_two_opposite_opinions(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-84', 'report': self.report, 'edition': 'intake-two'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        shared = set(auth['resume_groups'][0]) & set(auth['archive_groups'][0])
        self.assertGreaterEqual(len(shared), 2)
        double_signer = sorted(shared)[0]
        for desk in ('resume', 'archive'):
            self.app.dispatch('record-countersign-signature', {
                'reply': 'reply-84', 'desk': desk, 'reviewer': double_signer, 'report': self.report})
        # Complete the resume group; the archive desk must still be short despite the shared slip.
        for reviewer in auth['resume_groups'][0]:
            self.app.dispatch('record-countersign-signature', {
                'reply': 'reply-84', 'desk': 'resume', 'reviewer': reviewer, 'report': self.report})
        view = self.app.dispatch('read-countersign-case', {'reply': 'reply-84'})[0]
        self.assertEqual(view['conclusion'], 'resume')
        archive_signers = {item['reviewer'] for item in view['signatures']['archive']}
        self.assertTrue(all(not set(group) <= archive_signers for group in auth['archive_groups']))

    def test_case_history_survives_restart_and_late_slips_after_publication_change(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-85', 'report': self.report, 'edition': 'intake-two'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        reviewer = auth['resume_groups'][0][0]
        self.app.dispatch('record-countersign-signature', {
            'reply': 'reply-85', 'desk': 'resume', 'reviewer': reviewer, 'report': self.report})
        # A new publication generation produces a fresh report number after the case opened.
        self.app.dispatch('restore-publication', {
            'expected_generation': 2, 'generation': 1, 'reason': 'bulletin edition changed'})
        later = self.app.dispatch('check-amendment-watermarks', {'scope': 'tern-mills'})[0]['report']
        self.assertNotEqual(later, self.report)
        restarted = self.reopen()
        view = restarted.dispatch('read-countersign-case', {'reply': 'reply-85'})[0]
        self.assertEqual(view['report'], self.report)
        self.assertEqual(view['signatures']['resume'][0]['reviewer'], reviewer)
        self.assertEqual(view['signatures']['resume'][0]['report'], self.report)
        # The late slip carries the new report but still completes the original countersign.
        follow = restarted.dispatch('record-countersign-signature', {
            'reply': 'reply-85', 'desk': 'resume',
            'reviewer': auth['resume_groups'][0][1], 'report': later})[0]
        self.assertEqual({item['report'] for item in follow['signatures']['resume']},
                         {self.report, later})


class RestorationGate(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'gate.db'
        self.app = Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        play(self.app, load_steps('fixtures/demo.json'))
        self.app.dispatch('register-countersign-authorization', authorization_input())
        self.report_one = self.app.dispatch(
            'check-amendment-watermarks', {'scope': 'tern-mills', 'generation': 1})[0]['report']

    def restore_intake_one(self):
        return self.app.dispatch('restore-publication', {
            'expected_generation': 2, 'generation': 1, 'reason': 'operator retries old edition'})

    def head(self):
        with self.app.storage.connection() as db:
            return projection.head(db)

    def test_edition_without_countersigns_restores_as_before(self):
        result = self.restore_intake_one()[0]
        self.assertEqual(result['generation'], 3)
        self.assertEqual(result['countersign_cases_checked'], 0)

    def test_open_case_blocks_edition_restoration(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-90', 'report': self.report_one, 'edition': 'intake-one'})
        with self.assertRaises(ServiceError) as caught:
            self.restore_intake_one()
        self.assertEqual(caught.exception.code, 'countersigns_unresolved')
        self.assertEqual(self.head(), 2)

    def test_archived_case_keeps_the_edition_historical_only(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-91', 'report': self.report_one, 'edition': 'intake-one'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        for reviewer in auth['archive_groups'][0]:
            self.app.dispatch('record-countersign-signature', {
                'reply': 'reply-91', 'desk': 'archive', 'reviewer': reviewer,
                'report': self.report_one})
        with self.assertRaises(ServiceError) as caught:
            self.restore_intake_one()
        self.assertEqual(caught.exception.code, 'countersigns_unresolved')

    def test_all_resume_conclusions_release_the_edition(self):
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-92', 'report': self.report_one, 'edition': 'intake-one'})
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-93', 'report': self.report_one, 'edition': 'intake-one'})
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        for reply in ('reply-92', 'reply-93'):
            for reviewer in auth['resume_groups'][0]:
                self.app.dispatch('record-countersign-signature', {
                    'reply': reply, 'desk': 'resume', 'reviewer': reviewer,
                    'report': self.report_one})
        result = self.restore_intake_one()[0]
        self.assertEqual(result['countersign_cases_checked'], 2)
        self.assertEqual(self.head(), 3)

    def test_other_editions_are_not_gated_by_these_cases(self):
        report_two = self.app.dispatch('check-amendment-watermarks', {'scope': 'tern-mills'})[0]['report']
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-94', 'report': report_two, 'edition': 'intake-two'})
        # intake-one has no cases of its own, so restoring it stays available.
        self.assertEqual(self.restore_intake_one()[0]['countersign_cases_checked'], 0)

    def test_cases_from_several_sites_block_the_whole_edition_together(self):
        first = self.app.dispatch('open-countersign-case', {
            'reply': 'reply-95', 'report': self.report_one, 'edition': 'intake-one',
            'scope': 'tern-mills'})[0]
        self.assertEqual(first['scope'], 'tern-mills')
        auth = self.app.dispatch('read-countersign-authorization', {})[0]
        # Close one site as resumed; the edition must stay blocked while another case is open.
        for reviewer in auth['resume_groups'][0]:
            self.app.dispatch('record-countersign-signature', {
                'reply': 'reply-95', 'desk': 'resume', 'reviewer': reviewer,
                'report': self.report_one})
        self.app.dispatch('open-countersign-case', {
            'reply': 'reply-96', 'report': self.report_one, 'edition': 'intake-one'})
        with self.assertRaises(ServiceError) as caught:
            self.restore_intake_one()
        self.assertEqual(caught.exception.code, 'countersigns_unresolved')
        with self.app.storage.connection() as db:
            blockers, all_cases = countersign.restoration_blockers(db, 'intake-one')
        self.assertEqual([case['reply'] for case in all_cases], ['reply-95', 'reply-96'])
        self.assertEqual([case['reply'] for case in blockers], ['reply-96'])

    def test_missing_report_and_case_return_structured_404(self):
        with self.assertRaises(ServiceError) as report_error:
            self.app.dispatch('open-countersign-case', {
                'reply': 'reply-97', 'report': 9999, 'edition': 'intake-one'})
        self.assertEqual(report_error.exception.status, 404)
        with self.assertRaises(ServiceError) as case_error:
            self.app.dispatch('read-countersign-case', {'reply': 'never-opened'})
        self.assertEqual(case_error.exception.code, 'countersign_case_missing')


class WorkflowRegistration(unittest.TestCase):
    def test_new_actions_are_discoverable_and_cli_registered(self):
        names = set(workflow.ACTIONS)
        for action in ('register-countersign-authorization', 'read-countersign-authorization',
                       'open-countersign-case', 'record-countersign-signature',
                       'read-countersign-case', 'list-countersign-cases'):
            self.assertIn(action, names)
        for action in ('register-countersign-authorization', 'open-countersign-case',
                       'record-countersign-signature'):
            self.assertIn(action, workflow.REPLAY_ACTIONS)
        for action in ('read-countersign-authorization', 'read-countersign-case',
                       'list-countersign-cases'):
            self.assertNotIn(action, workflow.REPLAY_ACTIONS)
