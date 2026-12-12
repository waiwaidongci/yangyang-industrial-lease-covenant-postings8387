import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from service.application import Application
from service.domain import workflow
from service.scenario import load_steps, play


class ReadingRoomWorkflow(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'archive.db'
        self.app = self.reopen()

    def reopen(self):
        return Application(self.path, workflow.configure, workflow.ACTIONS, workflow.REPLAY_ACTIONS)

    def test_workflow_commits_all_but_the_rejected_repair(self):
        steps = load_steps('fixtures/demo.json')
        play(self.app, steps)
        self.assertEqual(len(self.app.recent_actions()), len(steps) - 1)

    def test_restart_preserves_repaired_state(self):
        play(self.app, load_steps('fixtures/demo.json'))
        new = self.reopen()
        actual = new.dispatch('search-lease-covenants', {'scope': 'tern-mills', 'lease': 'joinery shed 10', 'use': 'assembly', 'day': '2026-11-20'})[0]
        self.assertTrue(new.storage.ready())
        self.assertEqual(actual['generation'], 2)
        self.assertEqual(actual['outcome'], 'covenant_deny')

    def test_fixture_input_is_valid_and_repeatable(self):
        edition = json.loads(Path('fixtures/tern-mills-postings.json').read_text())
        one = self.app.dispatch('stage-covenant-postings', edition)[0]
        two = self.app.dispatch('stage-covenant-postings', edition)[0]
        self.assertEqual(one, two)
        self.assertEqual(one['accepted'], 2)
