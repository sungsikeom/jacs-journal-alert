"""Driver contracts only: no real Git mutations, network access or model calls."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import journal_summary_backfill as driver


class FakeGit:
    def __init__(self, *, dirty='', remote=driver.REMOTE, branch='main', push_codes=None,
                 rebase_codes=None, difference=0):
        self.dirty = dirty
        self.remote = remote
        self.branch = branch
        self.push_codes = list(push_codes or [0])
        self.rebase_codes = list(rebase_codes or [0])
        self.difference = difference
        self.commands = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.last_cwd = kwargs['cwd']
        args = command[1:]
        stdout = ''
        code = 0
        if args[:2] == ['remote', 'get-url']:
            stdout = self.remote + '\n'
        elif args[:2] == ['branch', '--show-current']:
            stdout = self.branch + '\n'
        elif args and args[0] == 'status':
            stdout = self.dirty
        elif args[:3] == ['diff', '--cached', '--quiet']:
            code = self.difference
        elif args[:2] == ['rebase', 'origin/main']:
            code = self.rebase_codes.pop(0) if self.rebase_codes else 0
        elif 'push' in args:
            code = self.push_codes.pop(0) if self.push_codes else 0
        elif args[:2] == ['rev-parse', 'HEAD']:
            stdout = 'verified-checkpoint-sha\n'
        return subprocess.CompletedProcess(command, code, stdout, 'simulated Git failure' if code else '')


class Queue:
    """A bounded synthetic summary queue, retaining results on disk for recovery."""
    def __init__(self, root, total, *, available=0, deferred=0, uncached=0, outcomes=None, import_count=0):
        self.root = root
        self.total = total
        self.available = available
        self.deferred = deferred
        self.uncached = uncached
        self.outcomes = list(outcomes or [])
        self.import_count = import_count
        self.calls = []
        self.persist()

    def persist(self):
        path = self.root / driver.PUBLIC_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'available': self.available, 'deferred': self.deferred,
                                    'uncached': self.uncached, 'total': self.total}), encoding='utf8')

    def plan(self, limit):
        remaining = self.total - self.available
        actionable = max(0, remaining - self.deferred - self.uncached)
        return {'total': self.total, 'eligible': self.total, 'already_available': self.available,
                'remaining': remaining, 'deferred': self.deferred, 'uncached': self.uncached,
                'actionable': actionable, 'batch_size': min(limit, actionable)}

    def __call__(self, data, **options):
        self.calls.append(dict(options))
        if options.get('plan_only'):
            return self.plan(options['limit'])
        if options.get('import_results'):
            self.available += self.import_count
            self.persist()
            return {**self.plan(options['limit']), 'attempted': self.import_count,
                    'summarized': self.import_count, 'failed': []}
        before = self.plan(options['limit'])
        retry = options.get('retry_now', False)
        eligible = before['actionable'] + (self.deferred if retry else 0)
        attempts = min(options['limit'], eligible)
        successful, failed = self.outcomes.pop(0) if self.outcomes else (attempts, 0)
        if successful + failed != attempts:
            raise AssertionError('Invalid fake outcome for the requested bounded wave')
        if retry:
            retried = max(0, attempts - before['actionable'])
            self.deferred -= retried
        self.available += successful
        self.deferred += failed
        self.persist()
        return {**before, 'attempted': attempts, 'summarized': successful,
                'remaining': self.total - self.available,
                'failed': [{'doi': '10.1021/failure-' + str(i), 'reason': 'simulated model failure'} for i in range(failed)]}

    @property
    def generations(self):
        return [call for call in self.calls if not call.get('plan_only') and not call.get('import_results')]


class FakePublisher:
    def __init__(self, root, fail_at=None):
        self.root = root
        self.fail_at = fail_at
        self.snapshots = []

    def publish(self, journal):
        path = self.root / driver.PUBLIC_FILE
        self.snapshots.append(json.loads(path.read_text()) if path.exists() else None)
        if self.fail_at == len(self.snapshots):
            raise RuntimeError('simulated publication outage')
        return 'published-' + str(len(self.snapshots))


class Backfill(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'repo'
        self.root.mkdir()
        self.private = self.root / 'diagnostics' / 'jcim-backfill'

    def tearDown(self):
        self.temp.cleanup()

    def run_driver(self, queue, publisher=None, **options):
        publisher = publisher or FakePublisher(self.root)
        defaults = {'root': self.root, 'publisher': publisher, 'summarize': queue,
                    'publication_check': lambda _: True,
                    'prepare': lambda *a, **kw: self.fail('unexpected source preparation'),
                    'pause': lambda _: self.fail('unexpected wait')}
        with contextlib.redirect_stdout(io.StringIO()):
            return driver.backfill(**{**defaults, **options})

    def status(self):
        return json.loads((self.private / 'runner-status.json').read_text())

    def test_checkout_rejects_unrelated_whitespace_and_rename_paths(self):
        allowed = [flag + ' ' + driver.PUBLIC_FILE + '\0' for flag in (' M', 'M ', 'MM', '??', 'A ', 'AM')]
        for dirty in ['', *allowed]:
            with self.subTest(allowed=repr(dirty)):
                git = FakeGit(dirty=dirty)
                driver.Publisher(self.root, run=git).check_checkout()
                self.assertIn(['git', 'status', '--porcelain=v1', '-z', '--untracked-files=all'], git.commands)
        for dirty in [' M README.md\0', '?? folder name/private notes.txt\0',
                      ' M ' + driver.PUBLIC_FILE + ' \0',
                      ' M ' + driver.PUBLIC_FILE + '\nREADME.md\0',
                      'R  ' + driver.PUBLIC_FILE + '\0README.md\0',
                      'R  README.md\0' + driver.PUBLIC_FILE + '\0',
                      ' D ' + driver.PUBLIC_FILE + '\0',
                      ' M ' + driver.PUBLIC_FILE + '\0?? unrelated.txt\0']:
            with self.subTest(rejected=repr(dirty)), self.assertRaisesRegex(ValueError, 'Unrelated'):
                driver.Publisher(self.root, run=FakeGit(dirty=dirty)).check_checkout()

    def test_checkout_requires_expected_remote_and_dedicated_main_branch(self):
        for git in (FakeGit(remote='https://github.com/elsewhere/repo.git'), FakeGit(branch='personal-work')):
            with self.assertRaises(ValueError):
                driver.Publisher(self.root, run=git).check_checkout()

    def test_publisher_stages_only_summary_and_recovers_ambiguous_push_without_force(self):
        Queue(self.root, 1, available=1)
        git = FakeGit(dirty=' M ' + driver.PUBLIC_FILE + '\0', difference=1, push_codes=[128, 0])
        commit = driver.Publisher(self.root, run=git).publish('JCIM')
        self.assertEqual(commit, 'verified-checkpoint-sha')
        self.assertIn(['git', 'add', '--', driver.PUBLIC_FILE], git.commands)
        commits = [command for command in git.commands if command[1] == 'commit']
        self.assertEqual(len(commits), 1)
        self.assertIn('[skip journal notification]', commits[0][-1])
        self.assertEqual(git.commands.count(['git', 'fetch', 'origin', 'main']), 2)
        self.assertEqual(sum('push' in command for command in git.commands), 2)
        self.assertFalse(any('--force' in command or 'reset' in command for command in git.commands))

    def test_rebase_conflict_aborts_without_discarding_checkpoint_or_pushing(self):
        Queue(self.root, 1, available=1)
        git = FakeGit(dirty=' M ' + driver.PUBLIC_FILE + '\0', difference=1, rebase_codes=[1])
        with self.assertRaisesRegex(RuntimeError, 'commit preserved'):
            driver.Publisher(self.root, run=git).publish('JCIM')
        self.assertIn(['git', 'rebase', '--abort'], git.commands)
        self.assertFalse(any('push' in command or 'reset' in command for command in git.commands))
        self.assertTrue((self.root / driver.PUBLIC_FILE).exists())

    def test_finite_successful_waves_publish_durable_progress(self):
        queue = Queue(self.root, 5)
        publisher = FakePublisher(self.root)
        code, status = self.run_driver(queue, publisher, batch_size=2)
        self.assertEqual(code, 0)
        self.assertEqual((status['state'], status['waves'], status['generated_this_run']), ('completed', 3, 5))
        self.assertEqual([snapshot['available'] for snapshot in publisher.snapshots], [0, 2, 4, 5])
        self.assertEqual(len(queue.generations), 3)
        self.assertEqual(self.status()['remaining'], 0)

    def test_wave_limit_preserves_progress_and_returns_pending(self):
        queue = Queue(self.root, 20)
        publisher = FakePublisher(self.root)
        code, status = self.run_driver(queue, publisher, batch_size=3, max_waves=2)
        self.assertEqual((code, status['state'], status['waves']), (2, 'paused_pending', 2))
        self.assertEqual(status['remaining'], 14)
        self.assertEqual(status['generated_this_run'], 6)
        self.assertEqual(len(publisher.snapshots), 3)

    def test_partial_model_failure_publishes_successes_and_continues_ordinary_queue(self):
        queue = Queue(self.root, 5, outcomes=[(1, 1), (2, 0), (1, 0)])
        publisher = FakePublisher(self.root)
        code, status = self.run_driver(queue, publisher, batch_size=2)
        self.assertEqual((code, status['state'], status['generated_this_run']), (2, 'paused_pending', 4))
        self.assertEqual((status['remaining'], status['deferred']), (1, 1))
        self.assertEqual([row['available'] for row in publisher.snapshots], [0, 1, 3, 4])
        self.assertTrue(all(call.get('retry_now') is False for call in queue.generations))

    def test_whole_failed_wave_stops_instead_of_hammering_broken_service(self):
        queue = Queue(self.root, 100, outcomes=[(0, 5)])
        publisher = FakePublisher(self.root)
        code, status = self.run_driver(queue, publisher, batch_size=5, max_waves=100, retry_now=True)
        self.assertEqual((code, status['state']), (2, 'paused_generation_failure'))
        self.assertEqual(len(queue.generations), 1)
        self.assertEqual(len(publisher.snapshots), 2)
        self.assertEqual(status['remaining'], 100)
        self.assertEqual(len(status['failures']), 5)

    def test_retry_now_is_one_bounded_wave_after_ordinary_work(self):
        queue = Queue(self.root, 7, deferred=2)
        code, status = self.run_driver(queue, batch_size=2, retry_now=True)
        self.assertEqual((code, status['state']), (0, 'completed'))
        self.assertEqual([call['retry_now'] for call in queue.generations], [False, False, False, True])
        failed_retry = Queue(self.root, 6, deferred=6, outcomes=[(1, 1)])
        code, status = self.run_driver(failed_retry, batch_size=2, retry_now=True)
        self.assertEqual((code, status['state']), (2, 'paused_pending'))
        self.assertEqual([call['retry_now'] for call in failed_retry.generations], [True])
        self.assertEqual(status['remaining'], 5)

    def test_recovered_import_uses_single_writer_and_is_published_before_generation(self):
        queue = Queue(self.root, 4, available=1, import_count=1)
        publisher = FakePublisher(self.root)
        code, status = self.run_driver(queue, publisher, batch_size=2, import_results=self.private / 'recovered.json')
        self.assertEqual((code, status['state'], status['generated_this_run']), (0, 'completed', 3))
        imports = [call for call in queue.calls if call.get('import_results')]
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0]['workers'], 1)
        self.assertTrue(imports[0]['cached_only'])
        self.assertEqual([row['available'] for row in publisher.snapshots], [1, 2, 4])

    def test_complete_source_gaps_and_deferred_work_are_distinct_states(self):
        cases = [(5, 0, 0, 'completed', 0),
                 (3, 0, 2, 'completed_with_source_gaps', 0),
                 (3, 2, 0, 'paused_pending', 2)]
        for available, deferred, uncached, state, expected_code in cases:
            with self.subTest(state=state):
                queue = Queue(self.root, 5, available=available, deferred=deferred, uncached=uncached)
                code, status = self.run_driver(queue)
                self.assertEqual((code, status['state']), (expected_code, state))
                self.assertEqual(len(queue.generations), 0)
                self.assertEqual(status['remaining'], 5 - available)

    def test_publication_failure_keeps_generated_output_for_next_recovery(self):
        queue = Queue(self.root, 4)
        with self.assertRaisesRegex(RuntimeError, 'publication outage'):
            self.run_driver(queue, FakePublisher(self.root, fail_at=2), batch_size=2)
        saved = json.loads((self.root / driver.PUBLIC_FILE).read_text())
        self.assertEqual(saved['available'], 2)
        before = self.status()
        self.assertEqual(before['state'], 'error')
        recovered = Queue(self.root, 4, available=saved['available'])
        publisher = FakePublisher(self.root)
        code, status = self.run_driver(recovered, publisher, batch_size=2)
        self.assertEqual((code, status['generated_this_run']), (0, 2))
        self.assertEqual([row['available'] for row in publisher.snapshots], [2, 4])
        self.assertEqual(status['previous_started_at'], before['started_at'])

    def test_public_inventory_gate_is_finite_and_blocks_source_and_model_calls(self):
        queue = Queue(self.root, 4)
        checks = []
        waits = []
        def unavailable(data):
            checks.append(data)
            return False
        with self.assertRaisesRegex(RuntimeError, 'not yet verified'):
            self.run_driver(queue, publication_check=unavailable, pause=waits.append)
        self.assertEqual(len(checks), 12)
        self.assertEqual(waits, [10] * 11)
        self.assertEqual(queue.calls, [])
        self.assertEqual(self.status()['state'], 'error')

    def test_source_preparation_is_optional_and_does_not_run_between_model_waves(self):
        queue = Queue(self.root, 5, uncached=5)
        preparations = []
        def prepare(root, **options):
            preparations.append((root, options))
            queue.uncached = 0
            return {'prepared': 5, 'unavailable': 0}
        code, status = self.run_driver(queue, batch_size=2, prepare_sources=True, prepare=prepare,
                                      cache_import=self.private / 'private-cache.json')
        self.assertEqual(code, 0)
        self.assertEqual(len(preparations), 1)
        self.assertEqual(preparations[0][1]['directory'], self.private)
        self.assertEqual(status['sources_prepared'], 5)
        self.assertEqual(len(queue.generations), 3)


if __name__ == '__main__':
    unittest.main()
