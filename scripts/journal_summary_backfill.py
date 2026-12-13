#!/usr/bin/env python3
"""Resume a finite journal-summary backfill and publish each bounded wave.

Run through run_journal_summary_backfill.ps1 on Desktop01 so the existing daily
reviewer and this process share the same outer runner lock. Sources and progress
stay in ignored diagnostics; only validated static summaries are committed.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time

import prepare_journal_sources as preparation
import publication_gate
import review_journals as reviews
import summarize_articles as summaries


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_FILE = 'data/paper_summaries.json'
REMOTE = 'https://github.com/sungsikeom/jacs-journal-alert.git'


class Publisher:
    def __init__(self, root, run=subprocess.run):
        self.root = Path(root)
        self.run = run

    def git(self, *args, allowed=(0,)):
        result = self.run(['git', *args], cwd=self.root, text=True, encoding='utf-8',
                          errors='replace', capture_output=True, timeout=120)
        if result.returncode not in allowed:
            raise RuntimeError('Git ' + args[0] + ' failed: ' + (result.stderr or result.stdout)[-2000:])
        return result

    def check_checkout(self):
        remote = self.git('remote', 'get-url', 'origin').stdout.strip().removesuffix('.git')
        if remote != REMOTE.removesuffix('.git'):
            raise ValueError('Backfill requires the configured Journal Pulse HTTPS origin')
        if self.git('branch', '--show-current').stdout.strip() != 'main':
            raise ValueError('Backfill requires its dedicated main-branch checkout')
        # Use NUL-delimited paths: whitespace/quoting must not conceal a change.
        dirty = self.git('status', '--porcelain=v1', '-z', '--untracked-files=all').stdout
        for record in dirty.split('\0'):
            if record and (len(record) < 4 or record[:2] not in (' M', 'M ', 'MM', '??', 'A ', 'AM')
                           or record[3:] != PUBLIC_FILE):
                raise ValueError('Unrelated working-tree change preserved; use a clean isolated checkout')

    def checkpoint(self, journal):
        self.check_checkout()
        if (self.root / PUBLIC_FILE).exists():
            self.git('add', '--', PUBLIC_FILE)
        difference = self.git('diff', '--cached', '--quiet', allowed=(0, 1))
        if difference.returncode == 1:
            self.git('commit', '-m', f'Add verified {journal} article summaries [skip journal notification]')

    def synchronize(self):
        self.git('fetch', 'origin', 'main')
        result = self.git('rebase', 'origin/main', allowed=(0, 1, 128))
        if result.returncode:
            self.git('rebase', '--abort', allowed=(0, 1, 128))
            raise RuntimeError('Concurrent update conflicts with the local summary checkpoint; commit preserved')

    def publish(self, journal):
        self.checkpoint(journal)
        # A collector or metadata workflow may advance main between fetch/push.
        # Ordinary fast-forward pushes are safe to recheck after an ambiguous
        # network response. Never force, reset, or discard a local checkpoint.
        for attempt in range(3):
            self.synchronize()
            result = self.git('-c', 'credential.interactive=never', 'push', 'origin', 'HEAD:main',
                              allowed=(0, 1, 128))
            if result.returncode == 0:
                return self.git('rev-parse', 'HEAD').stdout.strip()
        raise RuntimeError('Summary publication failed after three checked fast-forward attempts; commit preserved')


def backfill(root=ROOT, *, journal='JCIM', checkpoint_dir=None, batch_size=50,
             workers=2, max_waves=40, prepare_sources=False, cache_import=None,
             import_results=None, retry_now=False, publisher=None,
             summarize=summaries.run, prepare=preparation.run,
             publication_check=publication_gate.check, pause=time.sleep):
    if not 1 <= max_waves <= 100:
        raise ValueError('max-waves must be between 1 and 100')
    summaries.check_bounds(50, batch_size, all_existing=True)
    root = Path(root)
    data = root / 'data'
    directory = summaries.private_directory(data, checkpoint_dir or root / 'diagnostics' / (journal.lower() + '-backfill'))
    status_path = directory / 'runner-status.json'
    previous = reviews.read(status_path, {})
    status = {'version': 1, 'journal': journal, 'started_at': reviews.now(),
              'previous_started_at': previous.get('started_at'), 'state': 'starting',
              'waves': 0, 'generated_this_run': 0, 'workers': workers, 'batch_size': batch_size}
    publisher = publisher or Publisher(root)

    def record(state, **fields):
        status.update(state=state, updated_at=reviews.now(), **fields)
        reviews.write(status_path, status)
        print(json.dumps(status, ensure_ascii=True), flush=True)

    options = dict(journal=journal, all_existing=True, limit=batch_size,
                   checkpoint_dir=directory, cached_only=True, workers=workers)

    def plan():
        return summarize(data, **options, plan_only=True)

    def counts(report):
        return {key: report[key] for key in ('total', 'eligible', 'already_available', 'remaining',
                                            'deferred', 'uncached', 'actionable', 'batch_size')}

    try:
        # Recover any completed DOI written before a prior power loss first.
        record('synchronizing')
        status['commit'] = publisher.publish(journal)
        record('checking_publication')
        for attempt in range(12):
            try:
                published = publication_check(data)
            except Exception:
                published = False
            if published:
                break
            if attempt == 11:
                raise RuntimeError('The current article inventory is not yet verified on the public site')
            pause(10)
        if prepare_sources:
            record('preparing_sources')
            prepared = prepare(root, journal=journal, directory=directory, cache_import=cache_import)
            record('sources_prepared', sources_prepared=prepared['prepared'],
                   sources_unavailable=prepared.get('unavailable', 0))
        if import_results:
            record('importing_verified_results')
            with reviews.exclusive_lock(directory / '.lock'):
                imported = summarize(data, **{**options, 'workers': 1}, import_results=import_results,
                                     retry_now=retry_now)
            if imported['failed']:
                raise RuntimeError('Imported results failed validation; checkpoint retained')
            status['generated_this_run'] += imported['summarized']
            status['commit'] = publisher.publish(journal)

        # retry-now deliberately permits one bounded recovery wave, not an
        # unbounded immediate loop of the same failed model calls.
        allow_retry = retry_now
        for wave in range(1, max_waves + 1):
            before = plan()
            use_retry = before['actionable'] == 0 and before['deferred'] > 0 and allow_retry
            if before['actionable'] == 0 and not use_retry:
                break
            record('generating', wave=wave, **counts(before))
            with reviews.exclusive_lock(directory / '.lock'):
                report = summarize(data, **options, retry_now=use_retry)
            if use_retry:
                allow_retry = False
            status['waves'] += 1
            status['generated_this_run'] += report['summarized']
            record('publishing', last_wave_summarized=report['summarized'],
                   last_wave_failed=len(report['failed']))
            status['commit'] = publisher.publish(journal)
            after = plan()
            record('wave_published', **counts(after))
            if report['summarized'] == 0 and len(report['failed']) >= report['attempted']:
                # A whole failed wave often indicates authentication, quota, or
                # transport trouble. Preserve results and stop before sending
                # hundreds more model requests to a broken service.
                record('paused_generation_failure', **counts(after), failures=report['failed'])
                return 2, status
        final = plan()
        if final['actionable'] or final['deferred']:
            record('paused_pending', **counts(final))
            return 2, status
        record('completed' if final['remaining'] == 0 else 'completed_with_source_gaps', **counts(final))
        return 0, status
    except Exception as exc:
        record('error', error=str(exc)[:2000])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', default='JCIM')
    parser.add_argument('--checkpoint-dir', type=Path)
    parser.add_argument('--batch-size', type=int, default=50)
    parser.add_argument('--workers', type=int, choices=(1, 2), default=2)
    parser.add_argument('--max-waves', type=int, default=40)
    parser.add_argument('--prepare-sources', action='store_true')
    parser.add_argument('--cache-import', type=Path)
    parser.add_argument('--import-results', type=Path)
    parser.add_argument('--retry-now', action='store_true', help='Allow one bounded immediate retry wave after ordinary work')
    args = parser.parse_args()
    code, _ = backfill(**vars(args))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
