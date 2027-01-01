"""Unit tests for skills/ship-plugin/scripts/ship.py.

Every gh, git, and claude call goes through ship.run, which the tests replace with a scripted fake, and
the plugin cache is a throwaway temp directory, so nothing touches the network, the repo, or the real
cache.
Run directly: python plugins/ship-plugin/tests/test_ship.py
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SHIP = os.path.join(HERE, '..', 'skills', 'ship-plugin', 'scripts', 'ship.py')

sys.path.insert(0, os.path.dirname(SHIP))
_spec = importlib.util.spec_from_file_location('ship', SHIP)
ship = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ship)

ORIGIN = 'https://github.com/rrrutledge/rrrutledge-claude-code-plugins.git'
COMPARE = f'repos/{ship.GH_REPO}/compare/main...headsha'


def done(stdout='', returncode=0, stderr=''):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def checkout(slug, **urls):
    """Script lines for a main checkout at /r whose remotes have these URLs and for which gh picks
    `slug`."""
    return [(['gh', 'repo', 'view', '--json', 'nameWithOwner'], done(json.dumps({'nameWithOwner': slug}))),
            (['git', 'remote', 'get-url'], lambda cmd: done(urls[cmd[-1]])),
            (['git', 'remote'], done('\n'.join(urls)))]


def pr_data(state='OPEN', draft=False, merge_sha=None):
    return {'number': 7, 'url': 'https://github.com/o/r/pull/7', 'title': 'fix a thing', 'state': state, 'isDraft': draft,
            'headRefName': 'feature', 'headRefOid': 'headsha', 'baseRefName': 'main',
            'mergeCommit': {'oid': merge_sha} if merge_sha else None,
            'files': [{'path': 'plugins/drainer/x.md'}]}


SYNC_HERE = [sys.executable, os.path.abspath(ship.__file__), '--sync-only']


class FakeRun:
    """Answers each call with the first scripted (prefix, result) whose prefix starts the command. A
    result may be a callable taking the command, or a list consumed one answer per call."""

    def __init__(self, script):
        self.script = script
        self.calls = []
        self.envs = []
        self.stdins = []

    def __call__(self, cmd, cwd=None, timeout=None, env=None, stdin=None):
        self.stdins.append(stdin)
        self.calls.append((cmd, cwd))
        self.envs.append((cmd, env))
        for prefix, result in self.script:
            if cmd[:len(prefix)] == prefix:
                if isinstance(result, list):
                    return result.pop(0) if len(result) > 1 else result[0]
                return result(cmd) if callable(result) else result
        return done()

    def ran(self, prefix):
        return [c for c, _ in self.calls if c[:len(prefix)] == prefix]


class Base(unittest.TestCase):
    def setUp(self):
        self._saved = {k: getattr(ship, k) for k in ('run', 'CACHE', 'INSTALLED', 'HOME', 'PLUGINS_HOME', 'POLL_SECONDS', 'GH_REPO', 'account_dirs', 'npm_install', 'SYNC_TIMEOUT', 'CONFIG_CHECKOUT')}
        ship.account_dirs = lambda: [None]
        self.tmp = Path(tempfile.mkdtemp())
        ship.PLUGINS_HOME = self.tmp / 'plugins_home'
        ship.PLUGINS_HOME.mkdir()
        (ship.PLUGINS_HOME / 'known_marketplaces.json').write_text(json.dumps({ship.MARKETPLACE: {}}))
        ship.CACHE = self.tmp / 'cache' / ship.MARKETPLACE
        ship.INSTALLED = self.tmp / 'installed_plugins.json'
        ship.HOME = self.tmp / 'home'
        ship.CONFIG_CHECKOUT = self.tmp / 'live-checkout'
        ship.POLL_SECONDS = 0

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(ship, k, v)

    def fake(self, script):
        ship.run = FakeRun(script)
        return ship.run


class VersionOrdering(Base):
    def test_numeric_components_beat_lexical(self):
        for v in ('1.9.0', '1.10.1', '1.2.3'):
            (ship.CACHE / 'p' / v).mkdir(parents=True)
        self.assertEqual(ship.newest_version_dir(ship.CACHE / 'p').name, '1.10.1')

    def test_non_numeric_component_does_not_crash(self):
        max(['1.0.0-beta', '1.0.1', 'abc'], key=ship.version_key)

    def test_newest_cached_file_skips_versions_without_it(self):
        rel = 'skills/x/setup.js'
        for v in ('1.2.0', '1.10.0'):
            (ship.CACHE / 'p' / v).mkdir(parents=True)
        f = ship.CACHE / 'p' / '1.2.0' / rel
        f.parent.mkdir(parents=True)
        f.write_text('')
        self.assertEqual(ship.newest_cached_file('p', rel), f)


class WhereTheSessionIs(Base):
    def test_url_forms(self):
        for url in (ORIGIN + '\n', 'git@github.com:rrrutledge/rrrutledge-claude-code-plugins.git',
                    'https://github.com/RRRutledge/rrrutledge-claude-code-plugins'):
            self.assertEqual(ship.url_slug(url), ship.PLUGINS_REPO, url)
        for url in ('git@github-alias:someone/fork.git', 'https://user@github.com/someone/fork/',
                    'ssh://git@ssh.github.com:443/someone/fork'):
            self.assertEqual(ship.url_slug(url), 'someone/fork', url)
        for url in ('C:\\remotes\\app', ''):
            self.assertIsNone(ship.url_slug(url), url)

    def test_worktree_entries(self):
        porcelain = ('worktree C:/repo\nHEAD abc\nbranch refs/heads/main\n\n'
                     'worktree C:/repo/.claude/worktrees/x\nHEAD def\nbranch refs/heads/feature\n\n'
                     'worktree C:/detached\nHEAD 123\ndetached\n')
        self.assertEqual(ship.worktree_entries(porcelain),
                         [{'path': 'C:/repo', 'branch': 'main'},
                          {'path': 'C:/repo/.claude/worktrees/x', 'branch': 'feature'},
                          {'path': 'C:/detached', 'branch': None}])

    def test_resolves_main_checkout_from_a_worktree(self):
        fake = self.fake([(['git', 'worktree'], done('worktree /r\n\nworktree /r/.claude/worktrees/w\n'))]
                         + checkout('RRRutledge/rrrutledge-claude-code-plugins', origin=ORIGIN))
        self.assertEqual(ship.resolve_repo(None), (Path('/r'), ship.PLUGINS_REPO, 'origin'))
        self.assertEqual(fake.calls[1][1], '/r')

    def test_explicit_repo_resolves(self):
        fake = self.fake([(['git', '-C', '/x', 'worktree'], done('worktree /r\n'))]
                         + checkout('someone/else', origin='https://github.com/someone/else.git'))
        self.assertEqual(ship.resolve_repo('/x'), (Path('/r'), 'someone/else', 'origin'))
        self.assertTrue(fake.ran(['git', '-C', '/x', 'worktree', 'list']))

    def test_the_remote_is_the_one_naming_ghs_repo(self):
        self.fake([(['git', 'worktree'], done('worktree /r\n'))]
                  + checkout('org/app', origin='git@github.com:me/app.git', upstream='https://github.com/org/app'))
        self.assertEqual(ship.resolve_repo(None), (Path('/r'), 'org/app', 'upstream'))

    def test_gh_failing_to_pick_a_repo_stops(self):
        self.fake([(['git', 'worktree'], done('worktree /r\n')),
                   (['gh', 'repo', 'view'], done(returncode=1, stderr='no git remotes found'))])
        with self.assertRaises(ship.ShipError) as e:
            ship.resolve_repo(None)
        self.assertIn('no git remotes found', str(e.exception))

    def test_no_remote_naming_ghs_repo_stops(self):
        self.fake([(['git', 'worktree'], done('worktree /r\n'))]
                  + checkout('org/app', origin='https://github.com/me/app'))
        with self.assertRaises(ship.ShipError):
            ship.resolve_repo(None)

    def worktree_of(self, *commons):
        """`commons` answers `--git-common-dir` in call order: the session's directory, then the repo."""
        self.fake([(['git', 'rev-parse', '--path-format=absolute', '--git-dir'], done(commons[0] + '/worktrees/w')),
                   (['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], [done(c) for c in commons]),
                   (['git', 'rev-parse', '--abbrev-ref'], done('feature'))])

    def test_linked_worktree_branch(self):
        self.worktree_of('/r/.git')
        self.assertEqual(ship.linked_worktree_branch('/r'), 'feature')

    def test_worktree_of_another_repo_does_not_count(self):
        self.worktree_of('/other/.git', '/r/.git')
        self.assertIsNone(ship.linked_worktree_branch('/r'))

    def test_main_checkout_is_not_a_linked_worktree(self):
        self.fake([(['git', 'rev-parse', '--path-format=absolute'], done('/r/.git'))])
        self.assertIsNone(ship.linked_worktree_branch('/r'))

    def test_require_pushed(self):
        self.fake([(['git', 'status'], done(' M x.py'))])
        with self.assertRaises(ship.ShipError):
            ship.require_pushed(pr_data())
        self.fake([(['git', 'rev-parse', 'HEAD'], done('localsha'))])
        with self.assertRaises(ship.ShipError):
            ship.require_pushed(pr_data())
        self.fake([(['git', 'rev-parse', 'HEAD'], done('headsha'))])
        ship.require_pushed(pr_data())


class BeforeTheMerge(Base):
    def test_no_checks_reported_counts_as_green(self):
        self.fake([(['gh', 'pr', 'checks'], done(returncode=1, stderr="no checks reported on the 'feature' branch"))])
        self.assertEqual(ship.checks_settled(pr_data(), set()), [])

    def test_required_check_that_has_not_reported_is_waited_for(self):
        other, tests = {'name': 'other', 'bucket': 'pass'}, {'name': 'tests', 'bucket': 'pass'}
        self.fake([(['gh', 'pr', 'checks'], [done(returncode=1, stderr='no checks reported'),
                                             done(json.dumps([other])), done(json.dumps([other, tests]))])])
        self.assertEqual([ship.checks_settled(pr_data(), {'tests'}) for _ in range(3)], [None, None, []])

    def test_failed_check_is_named_before_a_required_one_reports(self):
        self.fake([(['gh', 'pr', 'checks'], done(json.dumps([{'name': 'lint', 'bucket': 'fail'}])))])
        self.assertEqual(ship.checks_settled(pr_data(), {'tests'}), ['lint'])

    def test_required_checks_come_from_the_base_branch_rules(self):
        rules = [{'type': 'deletion'},
                 {'type': 'required_status_checks', 'parameters': {'required_status_checks': [{'context': 'tests'}]}}]
        self.fake([(['gh', 'api', f'repos/{ship.GH_REPO}/rules/branches/main'], done(json.dumps(rules)))])
        self.assertEqual(ship.required_checks('main'), {'tests'})

    def test_only_a_plan_without_rulesets_reads_as_requiring_nothing(self):
        self.fake([(['gh', 'api'], [done('{"message": "Upgrade to GitHub Pro"}', returncode=1),
                                    done(returncode=1, stderr='gh: Bad Gateway (HTTP 502)')])])
        self.assertEqual(ship.required_checks('main'), set())
        with self.assertRaises(ship.ShipError):
            ship.required_checks('main')

    def test_admin_skips_the_wait_for_a_required_check(self):
        fake = self.fake([(['gh', 'api', COMPARE], done(json.dumps({'behind_by': 0}))),
                          (['gh', 'pr', 'checks'], done(returncode=1, stderr='no checks reported'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.make_mergeable(pr_data(), admin=True)
        self.assertFalse(fake.ran(['gh', 'api', f'repos/{ship.GH_REPO}/rules/branches/main']))

    def test_pending_then_failed_checks(self):
        self.fake([(['gh', 'pr', 'checks'], [done(json.dumps([{'name': 'a', 'bucket': 'pending'}])),
                                              done(json.dumps([{'name': 'a', 'bucket': 'fail'},
                                                               {'name': 'b', 'bucket': 'pass'}]))])])
        self.assertEqual(ship.wait_for(lambda: ship.checks_settled(pr_data(), set()), 60, 'checks'), ['a'])

    def test_draft_and_behind_branch_are_fixed_up(self):
        fake = self.fake([(['gh', 'api', COMPARE], done(json.dumps({'behind_by': 3}))),
                          (['gh', 'pr', 'checks'], done('[]'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.make_mergeable(pr_data(draft=True), admin=False)
        self.assertTrue(fake.ran(['gh', 'pr', 'ready', '7']))
        self.assertTrue(fake.ran(['gh', 'pr', 'update-branch', '7']))

    def test_up_to_date_branch_is_left_alone(self):
        fake = self.fake([(['gh', 'api', COMPARE], done(json.dumps({'behind_by': 0}))),
                          (['gh', 'pr', 'checks'], done('[]'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.make_mergeable(pr_data(), admin=False)
        self.assertFalse(fake.ran(['gh', 'pr', 'update-branch']))
        self.assertFalse(fake.ran(['gh', 'pr', 'ready']))

    def test_behind_check_compares_the_head_commit_so_a_fork_branch_resolves(self):
        fake = self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 0})))])
        ship.behind_by(dict(pr_data(), isCrossRepository=True))
        self.assertEqual(fake.ran(['gh', 'api'])[0][2], f'repos/{ship.GH_REPO}/compare/main...headsha')

    def test_workflows_awaiting_approval_stop_the_ship(self):
        fake = self.fake([(['gh', 'run', 'list'], done(json.dumps([{'workflowName': 'ci'}])))])
        with self.assertRaises(ship.ShipError) as e:
            ship.make_mergeable(pr_data(), admin=False)
        self.assertIn('approval', str(e.exception))
        self.assertIn('headsha', fake.ran(['gh', 'run', 'list'])[0])
        self.assertFalse(fake.ran(['gh', 'pr', 'update-branch']))

    def test_conflicting_update_stops(self):
        self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 1}))),
                   (['gh', 'pr', 'update-branch'], done(returncode=1, stderr='merge conflict'))])
        with self.assertRaises(ship.ShipError) as e:
            ship.make_mergeable(pr_data(), admin=False)
        self.assertIn('conflicts', str(e.exception))

    def test_merge_falls_back_to_auto(self):
        fake = self.fake([(['gh', 'pr', 'merge'], lambda cmd: done() if '--auto' in cmd
                           else done(returncode=1, stderr='base branch policy prohibits the merge'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.merge(pr_data(), admin=False)
        self.assertEqual(fake.ran(['gh', 'pr', 'merge'])[-1][-1], '--auto')

    def test_merge_uses_a_method_the_repo_allows(self):
        fake = self.fake([(['gh', 'repo', 'view'], done(json.dumps({'squashMergeAllowed': False,
                                                                     'mergeCommitAllowed': True})))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.merge(pr_data(), admin=False)
        self.assertEqual(fake.ran(['gh', 'pr', 'merge'])[0][-1], '--merge')

    def test_merge_prefers_the_viewer_default_method(self):
        fake = self.fake([(['gh', 'repo', 'view'], done(json.dumps({'viewerDefaultMergeMethod': 'REBASE',
                                                                     'squashMergeAllowed': True})))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.merge(pr_data(), admin=False)
        self.assertEqual(fake.ran(['gh', 'pr', 'merge'])[0][-1], '--rebase')

    def test_merge_refused_entirely(self):
        self.fake([(['gh', 'pr', 'merge'], done(returncode=1, stderr='not mergeable'))])
        with self.assertRaises(ship.ShipError):
            ship.merge(pr_data(), admin=False)

    def test_closed_unmerged_raises(self):
        self.fake([(['gh', 'pr', 'view'], done(json.dumps(pr_data(state='CLOSED'))))])
        with self.assertRaises(ship.ShipError):
            ship.merged_pr(7)


class AfterTheMerge(Base):
    def test_timeout(self):
        with self.assertRaises(ship.ShipError):
            ship.wait_for(lambda: None, 0, 'nothing')

    def test_plugins_touched(self):
        files = ['plugins/a/x.md', 'plugins/b/c/d.py', 'plugins/a/y.md', 'README.md', 'plugins/top.md']
        self.assertEqual(ship.plugins_touched(files), ['a', 'b'])

    def test_sync_pulls_in_the_checkout_that_holds_the_base(self):
        porcelain = 'worktree /r\nbranch refs/heads/wip\n\nworktree /r/m\nbranch refs/heads/main\n'
        fake = self.fake([(['git', 'worktree', 'list'], done(porcelain))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.sync_base(Path('/r'), 'main', 'origin', 'feature')
        self.assertEqual([c for c in fake.calls if c[0][1] == 'pull'],
                         [(['git', 'pull', '--ff-only', 'origin', 'main'], '/r/m')])
        self.assertFalse(fake.ran(['git', 'checkout']))

    def test_sync_with_no_checkout_on_base_moves_the_ref_alone(self):
        fake = self.fake([(['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/wip\n'))])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ship.sync_base(Path('/r'), 'main', 'origin', 'feature')
        self.assertTrue(fake.ran(['git', 'fetch', 'origin', 'main:main']))
        self.assertFalse(fake.ran(['git', 'pull']))
        self.assertIn('only the branch moved', out.getvalue())

    def test_sync_moves_a_clean_main_checkout_off_the_merged_branch(self):
        fake = self.fake([(['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/feature\n'))])
        with contextlib.redirect_stdout(io.StringIO()):
            holder = ship.sync_base(Path('/r'), 'main', 'origin', 'feature')
        self.assertEqual(holder, '/r')
        self.assertTrue(fake.ran(['git', 'checkout', 'main']))
        self.assertTrue(fake.ran(['git', 'pull', '--ff-only', 'origin', 'main']))

    def test_sync_leaves_a_dirty_main_checkout_on_the_merged_branch(self):
        fake = self.fake([(['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/feature\n')),
                          (['git', 'status'], done(' M wip.py'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.sync_base(Path('/r'), 'main', 'origin', 'feature')
        self.assertFalse(fake.ran(['git', 'checkout']))
        self.assertTrue(fake.ran(['git', 'fetch', 'origin', 'main:main']))

    def test_sync_refused_by_local_changes_stops(self):
        self.fake([(['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/main\n')),
                   (['git', 'pull'], done(returncode=1, stderr='error: Your local changes would be overwritten'))])
        with self.assertRaises(ship.ShipError) as e:
            ship.sync_base(Path('/r'), 'main', 'origin', 'feature')
        self.assertIn('local changes', str(e.exception))

    def test_clean_up_keeps_a_dirty_worktree_and_removes_a_clean_one(self):
        porcelain = ('worktree /r\nbranch refs/heads/main\n\nworktree /r/w1\nbranch refs/heads/feature\n\n'
                     'worktree /r/w2\nbranch refs/heads/feature\n\nworktree /r/w3\nbranch refs/heads/other\n')
        fake = self.fake([(['git', 'worktree', 'list'], done(porcelain)),
                          (['git', '-C', '/r/w1', 'status'], done(' M dirty')),
                          (['git', 'rev-parse', '--verify'], done('sha'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.clean_up_local(Path('/r'), 'origin', 'feature', 7, 'headsha', 'main')
        self.assertEqual(fake.ran(['git', 'worktree', 'remove']), [['git', 'worktree', 'remove', '/r/w2']])
        self.assertFalse(fake.ran(['git', 'branch', '-D', 'feature']))

    def test_clean_up_deletes_the_branch_once_its_worktrees_are_gone(self):
        porcelain = 'worktree /r\nbranch refs/heads/main\n\nworktree /r/w1\nbranch refs/heads/feature\n'
        fake = self.fake([(['git', 'worktree', 'list'], done(porcelain)),
                          (['git', '-C', '/r/w1', 'status'], done('')),
                          (['git', 'rev-parse', '--verify'], done('sha')),
                          (['git', 'rev-list'], done('0'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.clean_up_local(Path('/r'), 'origin', 'feature', 7, 'headsha', 'main')
        self.assertTrue(fake.ran(['git', 'branch', '-D', 'feature']))

    def test_clean_up_keeps_a_branch_holding_a_commit_the_pr_did_not_merge(self):
        fake = self.fake([(['git', 'rev-parse', '--verify'], done('sha')),
                          (['git', 'cat-file'], done(returncode=1)),
                          (['git', 'rev-list'], done('1'))])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ship.clean_up_local(Path('/r'), 'origin', 'feature', 7, 'headsha', 'main')
        self.assertTrue(fake.ran(['git', 'fetch', 'origin', 'pull/7/head']))
        self.assertFalse(fake.ran(['git', 'branch', '-D']))
        self.assertIn('did not merge', out.getvalue())


class HeldCommit(Base):
    def test_a_commit_held_back_from_the_pr_stops_the_merge(self):
        porcelain = 'worktree /r\nbranch refs/heads/main\n'
        fake = self.fake([(['git', 'worktree', 'list'], done(porcelain)),
                          (['git', 'rev-list'], done('1')),
                          (['gh', 'pr', 'view'], done(json.dumps(pr_data())))]
                         + checkout('o/r', origin='https://github.com/o/r.git'))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ship.main(['--pr', '7'])
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn('not on the PR', out.getvalue())
        self.assertFalse(fake.ran(['gh', 'pr', 'merge']))


class WholeChain(Base):
    def chain(self, view_answers, in_worktree, origin=ORIGIN):
        rev_parse = (['git', 'rev-parse', '--path-format=absolute'],
                     (lambda cmd: done('/r/.git/worktrees/w' if '--git-dir' in cmd else '/r/.git'))
                     if in_worktree else done('/r/.git'))
        slug = ship.url_slug(origin)
        return self.fake([
            (['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/main\n')),
            *checkout(slug, origin=origin),
            rev_parse,
            (['git', 'rev-parse', '--abbrev-ref'], done('feature')),
            (['git', 'rev-parse', 'HEAD'], done('headsha')),
            (SYNC_HERE, done('ok: gmail [user]\n')),
            (['gh', 'pr', 'view'], view_answers),
            (['gh', 'api', f'repos/{slug}/compare/main...headsha'], done('{"behind_by": 0}')),
            (['gh', 'pr', 'checks'], done('[]')),
            (['gh', 'run', 'list', '--commit'], done('[]')),
            (['gh', 'run', 'list', '--repo'], done(json.dumps([{'status': 'completed', 'conclusion': 'success'}]))),
        ])

    def run_ship(self, argv=('--pr', '7')):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ship.main(list(argv))
        return code, out.getvalue()

    def test_repo_without_pr_stops_before_any_lookup(self):
        fake = self.chain([done(json.dumps(pr_data()))], in_worktree=False)
        code, out = self.run_ship(['--repo', '/r'])
        self.assertEqual(code, 1, out)
        self.assertIn('--repo needs --pr', out)
        self.assertFalse(fake.ran(['gh']))

    def test_fork_pr_leaves_same_named_branches_alone(self):
        merged = dict(pr_data('MERGED', merge_sha='m1'), isCrossRepository=True)
        fake = self.chain([done(json.dumps(merged))], in_worktree=False, origin='https://github.com/someone/app')
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertFalse(fake.ran(['gh', 'api', '-X', 'DELETE']))
        self.assertFalse(fake.ran(['git', 'branch', '-D']))

    def test_plugins_pr_into_another_base_promises_no_update(self):
        merged = dict(pr_data('MERGED', merge_sha='m1'), baseRefName='stack')
        fake = self.chain([done(json.dumps(merged))], in_worktree=False)
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertNotIn('live:', out)
        self.assertTrue(fake.ran(['git', 'fetch', 'origin', 'stack:stack']))

    def test_from_a_worktree_it_merges_then_stops_for_exit_worktree(self):
        fake = self.chain([done(json.dumps(pr_data())), done(json.dumps(pr_data('MERGED', merge_sha='m1')))],
                          in_worktree=True)
        code, out = self.run_ship()
        self.assertEqual(code, ship.EXIT_WORKTREE, out)
        self.assertIn('EXIT_WORKTREE keep', out)
        self.assertIn(f'then rerun: python "{ship.MARKETPLACE_SHIP}" --pr 7', out)
        self.assertTrue(fake.ran(['gh', 'pr', 'merge', '7']))
        self.assertFalse(fake.ran(['git', 'pull']))

    def test_bump_run_waits_for_the_run_to_appear_and_complete(self):
        self.fake([(['gh', 'run', 'list'], [done('[]'),
                                             done(json.dumps([{'status': 'in_progress', 'conclusion': ''}])),
                                             done(json.dumps([{'status': 'completed', 'conclusion': 'success'}]))])])
        self.assertEqual(ship.wait_for(lambda: ship.bump_run('abc'), 60, 'bump'), 'success')

    def test_a_failed_version_bump_is_a_note_and_the_update_still_runs(self):
        ship.INSTALLED.write_text(json.dumps({'plugins': {}}), encoding='utf-8')
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        fake.script.insert(0, (['gh', 'run', 'list'], done(json.dumps([{'status': 'completed', 'conclusion': 'failure'}]))))
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertIn('note: the version-bump run ended as failure', out)
        self.assertTrue(fake.ran(SYNC_HERE))

    def test_rerun_from_main_checkout_skips_the_merge_and_updates_the_plugins(self):
        ship.INSTALLED.write_text(json.dumps({'plugins': {}}), encoding='utf-8')
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertFalse(fake.ran(['gh', 'pr', 'merge']))
        self.assertTrue(fake.ran(['git', 'pull', '--ff-only', 'origin', 'main']))
        self.assertEqual(fake.ran(['gh', 'run', 'list'])[0][7:9], ['--commit', 'm1'])
        self.assertTrue(fake.ran(SYNC_HERE))
        self.assertIn('live: on each computer', out)
        self.assertIn('note: only this computer is updated now', out)

    def cached_outcome_script(self):
        ship.INSTALLED.write_text(json.dumps({'plugins': {}}), encoding='utf-8')
        script = ship.CACHE / 'document-authoring' / '1.0.0' / 'send-confidence' / 'code_confidence.py'
        script.parent.mkdir(parents=True)
        script.write_text('')
        return script

    def test_merged_pr_records_its_outcome_once_it_merges(self):
        script = self.cached_outcome_script()
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        fake.script.insert(0, ([sys.executable, str(script)], done('outcome: changed (judge)\n', stderr='a warning')))
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.ran([sys.executable])[0][2:], ['outcome', '--url', pr_data()['url']])
        self.assertIn('outcome: changed (judge)', out)

    def test_outcome_failure_is_a_note_and_the_ship_goes_on(self):
        script = self.cached_outcome_script()
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        fake.script.insert(0, ([sys.executable, str(script)], done(stderr='Traceback\nImportError: x', returncode=1)))
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertIn('note: outcome not recorded (ImportError: x)', out)
        self.assertIn('live: on each computer', out)

    def test_a_hung_outcome_times_out_into_a_note(self):
        script = self.cached_outcome_script()
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)

        def hang(cmd):
            raise subprocess.TimeoutExpired(cmd, ship.OUTCOME_TIMEOUT)

        fake.script.insert(0, ([sys.executable, str(script)], hang))
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertIn('note: outcome not recorded (timed out', out)

    def test_other_repo_merges_and_syncs_main(self):
        fake = self.chain([done(json.dumps(pr_data())), done(json.dumps(pr_data('MERGED', merge_sha='m1')))],
                          in_worktree=False, origin='git@github.com:someone/app.git')
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertTrue(fake.ran(['gh', 'pr', 'merge', '7', '--repo', 'someone/app']))
        self.assertTrue(fake.ran(['git', 'pull', '--ff-only', 'origin', 'main']))
        self.assertNotIn('plugins:', out)
        self.assertNotIn('live:', out)

    def test_worktree_rerun_line_names_the_repo(self):
        self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=True,
                   origin='https://github.com/someone/app')
        code, out = self.run_ship()
        self.assertEqual(code, ship.EXIT_WORKTREE, out)
        self.assertIn('--pr 7 --repo', out)


class Sync(Base):
    def write_installed(self, plugins):
        ship.INSTALLED.write_text(json.dumps({'plugins': plugins}), encoding='utf-8')

    def test_outdated_lists_each_install_here_that_differs_from_the_marketplace(self):
        m, here, gone, worktree = ship.MARKETPLACE, str(self.tmp), str(self.tmp / 'gone'), self.tmp / 'worktree'
        worktree.mkdir()
        self.fake([(['git', 'worktree', 'list'], done(f'worktree {self.tmp.as_posix()}\n'))])
        manifest = ship.PLUGINS_HOME / 'marketplaces' / m / 'plugins' / 'a' / '.claude-plugin' / 'plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({'version': '2.0.0'}))
        data = {'plugins': {f'a@{m}': [{'scope': 'user', 'version': '2.0.0'},
                                       {'scope': 'local', 'version': '1.0.0', 'projectPath': here},
                                       {'scope': 'local', 'version': '1.0.0', 'projectPath': gone},
                                       {'scope': 'local', 'version': '1.0.0', 'projectPath': str(worktree)}],
                            f'unread@{m}': [{}],
                            'c@other': [{'scope': 'user'}]}}
        self.assertEqual(ship.outdated(data, ship.PLUGINS_HOME),
                         [(f'a@{m}', 'a', 'local', here), (f'unread@{m}', 'unread', 'user', '')])

    def test_a_projects_install_is_updated_from_its_folder(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'local', 'projectPath': str(self.tmp)}]})
        fake = self.fake([])
        self.assertEqual(ship.sync(), [('a', 'local', 'ok')])
        self.assertIn((['claude', 'plugin', 'update', f'a@{m}', '--scope', 'local'], str(self.tmp)), fake.calls)

    def test_sync_updates_each_scope_and_skips_removed_plugins(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'local'}], f'gone@{m}': [{'scope': 'user'}]})
        fake = self.fake([(['claude', 'plugin', 'update', f'gone@{m}'],
                           done(returncode=1, stderr='Plugin "gone" not found in marketplace'))])
        rows = ship.sync()
        self.assertEqual(rows, [('a', 'local', 'ok'), ('gone', 'user', 'skipped (not in marketplace)')])
        self.assertTrue(fake.ran(['claude', 'plugin', 'update', f'a@{m}', '--scope', 'local']))

    def test_sync_skips_scopes_already_at_the_marketplace_version(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'user', 'version': '1.0.0'}],
                              f'b@{m}': [{'scope': 'user', 'version': '1.0.0'}]})
        for name, version in (('a', '1.0.0'), ('b', '1.1.0')):
            manifest = ship.PLUGINS_HOME / 'marketplaces' / m / 'plugins' / name / '.claude-plugin' / 'plugin.json'
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({'version': version}))
        fake = self.fake([])
        rows = ship.sync()
        self.assertEqual(rows, [('b', 'user', 'ok')])
        self.assertFalse(fake.ran(['claude', 'plugin', 'update', f'a@{m}']))

    def test_each_marketplace_an_account_uses_is_refreshed_and_updated(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'user'}], 'pod@personal-ai-pod': [{'scope': 'user', 'version': 'old'}],
                              'c@other': [{'scope': 'user'}]})
        fake = self.fake([])
        self.assertEqual(ship.sync(), [('a', 'user', 'ok'), ('pod', 'user', 'ok')])
        self.assertEqual([c[4] for c in fake.ran(['claude', 'plugin', 'marketplace', 'update'])], [m, 'personal-ai-pod'])

    def test_a_plugin_with_no_version_is_current_at_its_marketplaces_commit(self):
        manifest = ship.PLUGINS_HOME / 'marketplaces' / 'personal-ai-pod' / 'plugins' / 'pod' / '.claude-plugin' / 'plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name": "pod"}')
        self.fake([(['git', 'rev-parse', 'HEAD'], done('160fc49b2be8' + '0' * 28))])
        for version, names in (('160fc49b2be8', []), ('f9c41f7b28ab', ['pod'])):
            data = {'plugins': {'pod@personal-ai-pod': [{'scope': 'user', 'version': version}]}}
            self.assertEqual([name for _, name, _, _ in ship.outdated(data, ship.PLUGINS_HOME)], names)

    def test_the_drainer_updates_last(self):
        m = ship.MARKETPLACE
        data = {'plugins': {f'{name}@{m}': [{}] for name in ('drainer', 'a', 'z')}}
        self.assertEqual([name for _, name, _, _ in ship.outdated(data, ship.PLUGINS_HOME)], ['a', 'z', 'drainer'])

    def test_sync_runs_post_step_only_for_updated_plugin(self):
        m = ship.MARKETPLACE
        self.write_installed({f'drainer@{m}': [{'scope': 'user'}]})
        launcher = ship.CACHE / 'drainer' / '2.0.0' / 'skills' / 'drainer' / 'scripts' / 'launch-drainer.py'
        launcher.parent.mkdir(parents=True)
        launcher.write_text('new')
        (ship.HOME / '.claude' / 'drainer').mkdir(parents=True)
        self.fake([])
        rows = ship.sync()
        self.assertIn(('drainer', 'launcher', 'ok'), rows)
        self.assertEqual((ship.HOME / '.claude' / 'drainer' / 'launch-drainer.py').read_text(), 'new')

    def test_sync_updates_each_account_from_its_own_install_list(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'user'}]})
        backup = self.tmp / '.claude-backup'
        (backup / 'plugins').mkdir(parents=True)
        (backup / 'plugins' / 'installed_plugins.json').write_text(
            json.dumps({'plugins': {f'b@{m}': [{'scope': 'user'}]}}), encoding='utf-8')
        ship.account_dirs = lambda: [None, str(backup)]
        fake = self.fake([])
        self.assertEqual(ship.sync(), [('a', 'user', 'ok'), ('b', 'user in .claude-backup', 'ok')])
        accounts = [(c[3], env.get('CLAUDE_CONFIG_DIR')) for c, env in fake.envs if c[:3] == ['claude', 'plugin', 'update']]
        self.assertEqual(accounts, [(f'a@{m}', None), (f'b@{m}', str(backup))])

    def test_post_step_reads_the_cache_of_the_account_that_updated(self):
        m = ship.MARKETPLACE
        backup = self.tmp / '.claude-backup'
        cached = backup / 'plugins' / 'cache' / m / 'drainer' / '2.0.0' / 'skills' / 'drainer' / 'scripts'
        cached.mkdir(parents=True)
        (cached / 'launch-drainer.py').write_text('backup')
        (backup / 'plugins' / 'installed_plugins.json').write_text(
            json.dumps({'plugins': {f'drainer@{m}': [{'scope': 'user'}]}}), encoding='utf-8')
        self.write_installed({})
        (ship.HOME / '.claude' / 'drainer').mkdir(parents=True)
        ship.account_dirs = lambda: [None, str(backup)]
        self.fake([])
        self.assertIn(('drainer', 'launcher', 'ok'), ship.sync())

    def test_an_account_with_the_marketplace_and_nothing_installed_is_refreshed(self):
        self.write_installed({})
        backup = self.tmp / '.claude-backup'
        (backup / 'plugins').mkdir(parents=True)
        (backup / 'plugins' / 'installed_plugins.json').write_text('{}', encoding='utf-8')
        (backup / 'plugins' / 'known_marketplaces.json').write_text(
            json.dumps({ship.MARKETPLACE: {}}), encoding='utf-8')
        ship.account_dirs = lambda: [None, str(backup)]
        fake = self.fake([])
        ship.sync()
        self.assertEqual(len(fake.ran(['claude', 'plugin', 'marketplace', 'update'])), 2)

    def test_one_accounts_broken_install_list_leaves_the_others_synced(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'user'}]})
        backup = self.tmp / '.claude-backup'
        (backup / 'plugins').mkdir(parents=True)
        (backup / 'plugins' / 'installed_plugins.json').write_text('{', encoding='utf-8')
        ship.account_dirs = lambda: [None, str(backup)]
        self.fake([])
        rows = ship.sync()
        self.assertEqual(rows[0], ('a', 'user', 'ok'))
        self.assertTrue(rows[1][2].startswith('ERR'))

    def test_sync_only_exits_1_on_an_err_row(self):
        self.fake([(['git'], done(returncode=1))])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ship.main(['--sync-only']), 1)

    def sync_host(self, result):
        fake, out = self.fake([(['ssh'], result)]), io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ship.main(['--sync-only', '--host', 'box'])
        return fake, code, out.getvalue()

    def test_host_runs_this_script_there(self):
        fake, code, out = self.sync_host(done('ok: gmail [user]\n'))
        self.assertEqual((code, out), (0, 'ok: gmail [user]\n'))
        self.assertEqual([c[0] for c, _ in fake.calls], ['ssh'])
        self.assertEqual(fake.calls[0][0][-3:-1], ['--', 'box'])
        self.assertTrue(fake.calls[0][0][-1].endswith(' - --sync-only'))
        self.assertEqual(fake.stdins[0], Path(SHIP).read_text(encoding='utf-8'))

    def test_sync_takes_the_clones_copy_once_the_running_file_is_gone(self):
        clone = self.tmp / 'clone_ship.py'
        clone.write_text('# the clone', encoding='utf-8')
        fake = self.fake([(['ssh'], done('ok\n')), ([sys.executable], done('ok\n'))])
        with mock.patch.object(ship, '__file__', str(self.tmp / 'removed' / 'ship.py')), \
                mock.patch.object(ship, 'MARKETPLACE_SHIP', clone):
            ship.sync_computer()
            ship.sync_computer('box')
        self.assertEqual(fake.calls[0][0][1], str(clone))
        self.assertEqual(fake.stdins[1], '# the clone')

    def test_host_passes_on_a_failed_sync(self):
        _, code, out = self.sync_host(done('ERR: x: gmail [user]\n', returncode=1))
        self.assertEqual((code, out), (1, 'ERR: x: gmail [user]\n'))

    def test_host_that_gives_no_result_is_an_err(self):
        for result in (done(returncode=255, stderr='timed out'), done(returncode=127, stderr='not found'),
                       done(returncode=1, stderr='SyntaxError')):
            _, code, out = self.sync_host(result)
            self.assertEqual(code, 1)
            self.assertTrue(out.startswith('ERR: no result from the sync on box, which may have run in part: '), out)

    def test_host_goes_with_sync_only_alone(self):
        for argv in (['--host', 'box'], ['--sync-only', '--host', ''],
                     ['--sync-only', '--host', 'box', '--repo', '/r']):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                ship.main(argv)

    def test_missing_installed_file_is_an_error_row(self):
        self.assertTrue(ship.sync()[0][2].startswith('ERR'))

    def test_pkg_dirs_skip_node_modules_and_dep_free_manifests(self):
        root = self.tmp / 'plugin'
        for rel, deps in (('a', {'x': '1'}), ('b', {}), ('a/node_modules/x', {'y': '1'})):
            (root / rel).mkdir(parents=True)
            (root / rel / 'package.json').write_text(json.dumps({'dependencies': deps}))
        self.assertEqual(ship.pkg_dirs_with_deps(root), [root / 'a'])

    def test_checkout_deps_install_only_where_no_setup_js(self):
        repo = self.tmp / 'clone'
        for name, setup in (('rooted', False), ('stored', True)):
            plugin = repo / 'plugins' / name
            plugin.mkdir(parents=True)
            (plugin / 'package.json').write_text(json.dumps({'dependencies': {'x': '1'}}))
            if setup:
                (plugin / 'setup.js').write_text('')
        installed = []
        ship.npm_install = lambda cwd: (installed.append(cwd) or (True, ''))
        rows = ship.ensure_checkout_node_deps(repo)
        self.assertEqual(rows, [('rooted', 'checkout-deps', 'ok')])
        self.assertEqual(installed, [repo / 'plugins' / 'rooted'])
        self.assertEqual(ship.ensure_checkout_node_deps(repo), [])
        (repo / 'plugins' / 'rooted' / 'package.json').write_text(json.dumps({'dependencies': {'x': '2'}}))
        self.assertEqual(ship.ensure_checkout_node_deps(repo), rows)

    def test_a_failed_node_install_is_retried_when_the_plugin_is_already_current(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'user', 'version': '1.0.0'}]})
        manifest = ship.PLUGINS_HOME / 'marketplaces' / m / 'plugins' / 'a' / '.claude-plugin' / 'plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({'version': '1.0.0'}))
        cached = ship.CACHE / 'a' / '1.0.0'
        cached.mkdir(parents=True)
        (cached / 'package.json').write_text(json.dumps({'dependencies': {'x': '1'}}))
        self.fake([])
        answers = [(False, 'offline'), (True, '')]
        ship.npm_install = lambda cwd: answers.pop(0)
        self.assertEqual(ship.sync(), [('a', 'node-deps', 'ERR (npm install: offline)')])
        self.assertEqual(ship.sync(), [('a', 'node-deps', 'ok')])
        self.assertEqual(ship.sync(), [])

    def clone(self, main_checkout):
        """A clone the cached drainer's finder names, whose main checkout `git worktree list` shows as
        `main_checkout`. The finder imports a module beside it, as the drainer's does."""
        scripts = ship.CACHE / 'drainer' / '1.0.0' / 'skills' / 'drainer' / 'scripts'
        scripts.mkdir(parents=True)
        repo = self.tmp / 'clone'
        (repo / 'plugins').mkdir(parents=True)
        (scripts / 'ship_test_sibling.py').write_text(f'PLUGINS = {str(repo / "plugins")!r}')
        (scripts / 'provider_base.py').write_text(
            'import ship_test_sibling\n\n\ndef find_plugins_checkout():\n    return ship_test_sibling.PLUGINS\n')
        self.addCleanup(sys.modules.pop, 'ship_test_sibling', None)
        return self.fake([(['git', 'worktree', 'list'], done(f'worktree {repo.as_posix()}\n{main_checkout}\n'))])

    def sync_only(self):
        self.write_installed({})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return ship.main(['--sync-only']), out.getvalue()

    def test_sync_only_pulls_this_computers_clone(self):
        fake = self.clone('branch refs/heads/main')
        code, out = self.sync_only()
        self.assertEqual(code, 0, out)
        self.assertTrue(fake.ran(['git', 'pull', '--ff-only', 'origin', 'main']))

    def test_sync_only_reports_a_clone_off_main_and_leaves_its_checkout(self):
        for checked_out in ('branch refs/heads/feature', 'detached'):
            with self.subTest(checked_out):
                self.tearDown()
                self.setUp()
                fake = self.clone(checked_out)
                code, out = self.sync_only()
                self.assertEqual(code, 1, out)
                self.assertIn('is not on main', out)
                self.assertIn('is not on main', (ship.HOME / '.claude' / 'plugin-update-errors.log').read_text())
                self.assertFalse(fake.ran(['git', 'checkout']))

    def test_sync_only_leaves_an_unexpected_failure_in_the_errors_file(self):
        self.fake([])
        ship.account_dirs = lambda: 1 / 0
        code, _ = self.sync_only()
        self.assertEqual(code, 1)
        self.assertIn('ZeroDivisionError', (ship.HOME / '.claude' / 'plugin-update-errors.log').read_text())

    def test_a_hung_update_ends_with_everything_it_started(self):
        (self.tmp / '.claude').mkdir(exist_ok=True)
        hung = ('import importlib.util, pathlib, sys\n'
                f'spec = importlib.util.spec_from_file_location("ship", {SHIP!r})\n'
                'ship = importlib.util.module_from_spec(spec)\n'
                'spec.loader.exec_module(ship)\n'
                f'ship.HOME, ship.SYNC_TIMEOUT = pathlib.Path({str(self.tmp)!r}), 2\n'
                'ship.CONFIG_CHECKOUT = ship.HOME / "live-checkout"\n'
                'ship.CACHE = ship.HOME / "cache"\n'
                'sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]\n'
                # The sleeper is killed first, and the update would go on to its next step.
                'ship.sync = lambda: [ship.subprocess.run(sleeper), ship.time.sleep(20)]\n'
                'ship.main(["--sync-only"])\n')
        # The sleeper inherits these pipes, so this returns early only once the sleeper is gone as well.
        r = subprocess.run([sys.executable, '-c', hung], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('stopped after', (self.tmp / '.claude' / 'plugin-update-errors.log').read_text())

    def test_a_second_sync_waits_for_the_first(self):
        ship.SYNC_TIMEOUT = 0
        with ship.one_sync_at_a_time():
            with self.assertRaises(ship.ShipError):
                with ship.one_sync_at_a_time():
                    pass
        with ship.one_sync_at_a_time():
            pass


class ConfigCheckout(Base):
    CONFIG_REPO = 'https://github.com/o/config.git'

    def setUp(self):
        super().setUp()
        ship.CONFIG_CHECKOUT.mkdir()
        ship.INSTALLED.write_text(json.dumps({'plugins': {}}), encoding='utf-8')

    def errors_log(self):
        log = ship.HOME / '.claude' / 'plugin-update-errors.log'
        return log.read_text(encoding='utf-8') if log.exists() else None

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return ship.main(list(argv)), out.getvalue()

    def cached(self, plugin, relative, text):
        script = ship.CACHE / plugin / '1.0.0' / relative
        script.parent.mkdir(parents=True)
        script.write_text(text)

    def desktop(self, outside, code, output):
        """A cached desktop launcher that answers a submit with `code` and `output`."""
        self.cached('session-mgr', 'skills/resume-sessions/scripts/desktop_launch.py',
                    f'NOTHING_LAUNCHED = 1\n_outside_desktop = lambda pid: {outside}\n'
                    f'def submit(args, script):\n    print("submitted", *args, script)\n    return {code}, {output!r}\n')

    def test_a_failed_config_sync_is_logged_and_the_plugins_still_update(self):
        ship.INSTALLED.write_text(json.dumps({'plugins': {f'a@{ship.MARKETPLACE}': [{'scope': 'user'}]}}))
        self.fake([])
        code, out = self.run_main('--sync-only')
        self.assertEqual(code, 1)
        self.assertIn('ok: a [user]', out)
        self.assertIn('ERR: git --literal-pathspecs for-each-ref', self.errors_log())

    @unittest.skipUnless(os.name == 'nt', 'the desktop hand-off is for Windows')
    def test_outside_the_desktop_the_whole_run_goes_there(self):
        self.desktop(outside=True, code=1, output='ERR: x: gmail [user]')
        fake = self.fake([])
        code, out = self.run_main('--sync-only')
        self.assertEqual((code, fake.calls, self.errors_log()), (1, [], None))
        self.assertEqual(out, f'submitted --sync-only {ship.MARKETPLACE_SHIP}\nERR: x: gmail [user]\n')

    @unittest.skipUnless(os.name == 'nt', 'the desktop hand-off is for Windows')
    def test_a_computer_with_no_config_checkout_hands_over_too(self):
        ship.CONFIG_CHECKOUT.rmdir()
        self.desktop(outside=True, code=0, output='ok: pod [user]')
        self.fake([])
        self.assertIn('submitted --sync-only', self.run_main('--sync-only')[1])

    @unittest.skipUnless(os.name == 'nt', 'the desktop hand-off is for Windows')
    def test_when_the_desktop_takes_nothing_the_run_goes_on_here(self):
        self.desktop(outside=True, code=1, output='desktop_launch: nothing was launched.')
        self.fake([])
        _, out = self.run_main('--sync-only')
        self.assertIn('note: desktop_launch: nothing was launched.', out)
        self.assertIsNotNone(self.errors_log())

    def test_in_the_desktop_nothing_is_handed_over(self):
        self.desktop(outside=False, code=0, output='')
        self.fake([])
        self.assertNotIn('submitted', self.run_main('--sync-only')[1])

    def ship_pr(self, *files, base='main', ssh=done('ok: gmail [user]\n'), slug='o/config',
                here=done('ok: gmail [user]\n')):
        """Ship an already merged PR, by default in the config repo, whose block names one other computer."""
        self.cached('drainer', 'skills/drainer/scripts/drainer_config.py',
                    'parse_computers = lambda text: {"BOX": {"host": text.strip()}, "HALF_SET_UP": {"host": ""}}\n')
        config = ship.CONFIG_CHECKOUT / 'drainer-local' / 'config.md'
        config.parent.mkdir()
        config.write_text('box\n')
        merged = dict(pr_data('MERGED', merge_sha='m1'), files=[{'path': f} for f in files], baseRefName=base)
        fake = self.fake([(['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/main\n')),
                          *checkout(slug, origin=f'https://github.com/{slug}.git'),
                          (['git', 'rev-parse', '--path-format=absolute'], done('/r/.git')),
                          (['gh', 'pr', 'view'], done(json.dumps(merged))),
                          (['gh', 'run', 'list'], done(json.dumps([{'status': 'completed', 'conclusion': 'success'}]))),
                          (['ssh'], ssh), (SYNC_HERE, here)])
        code, out = self.run_main('--pr', '7')
        return code, out, len(fake.ran(SYNC_HERE)), [cmd[-2] for cmd in fake.ran(['ssh'])]

    def test_a_config_pr_updates_every_computer(self):
        code, out, here, there = self.ship_pr('README.md', 'global/CLAUDE.md')
        self.assertEqual((code, here, there), (0, 1, ['box']), out)

    def test_a_plugin_pr_updates_every_computer(self):
        code, out, here, there = self.ship_pr('plugins/gmail/x.js', slug=ship.PLUGINS_REPO)
        self.assertEqual((code, here, there), (0, 1, ['box']), out)

    def test_a_plugin_pr_in_another_own_marketplace_updates_every_computer(self):
        code, out, here, there = self.ship_pr('plugins/pod/x.md', slug='rrrutledge/personal-ai-pod')
        self.assertEqual((code, here, there), (0, 1, ['box']), out)
        self.assertFalse(ship.run.ran(['gh', 'run', 'list']))

    def test_the_computers_update_at_once(self):
        there_started, here_started = threading.Event(), threading.Event()

        def ssh(cmd):
            there_started.set()
            return done('ok: there\n' if here_started.wait(10) else 'ERR: it ran alone\n')

        def sync_here(cmd):
            here_started.set()
            return done('ok: here\n' if there_started.wait(10) else 'ERR: it ran alone\n')

        code, out, _, _ = self.ship_pr('global/CLAUDE.md', ssh=ssh, here=sync_here)
        self.assertEqual(code, 0, out)
        self.assertIn('on this computer:\nok: here\non BOX:\nok: there\n', out)

    def test_an_update_here_with_no_result_fails_the_ship(self):
        code, out, _, _ = self.ship_pr('global/CLAUDE.md', here=done(returncode=4))
        self.assertEqual(code, 1, out)
        self.assertIn('ERR: no result from the sync on this computer', out)

    def test_a_hung_update_here_leaves_the_other_computers_result(self):
        code, out, _, _ = self.ship_pr('global/CLAUDE.md', here=done('ERR: stopped after 15 min\n', returncode=1))
        self.assertEqual(code, 1, out)
        self.assertIn('on this computer:\nERR: stopped after 15 min\non BOX:\nok: gmail [user]\n', out)

    def test_other_prs_update_none(self):
        for files, base in ((['README.md', 'docs/global/x.md'], 'main'), (['global/CLAUDE.md'], 'stack')):
            with self.subTest(files):
                self.tearDown()
                self.setUp()
                code, out, here, there = self.ship_pr(*files, base=base)
                self.assertEqual((code, here, there), (0, 0, []), out)

    def test_a_pr_of_another_repo_updates_none(self):
        self.fake([(['git', 'remote', 'get-url'], done(self.CONFIG_REPO))])
        pr = dict(pr_data(), files=[{'path': 'global/x.md'}])
        self.assertTrue(ship.changes_config(pr, 'o/config'))
        self.assertFalse(ship.changes_config(pr, 'o/other'))

    def test_shipping_from_the_live_checkout_leaves_its_main_and_edit_branch_to_the_sync(self):
        listed = (['git', 'worktree', 'list'], done(f'worktree {ship.CONFIG_CHECKOUT.as_posix()}\nbranch refs/heads/main\n'))
        for files, here, config in ((['global/CLAUDE.md'], 1, 0), (['README.md'], 0, 1)):
            with self.subTest(files):
                merged = dict(pr_data('MERGED', merge_sha='m1'), files=[{'path': f} for f in files],
                              headRefName='live-edit/abc')
                synced = self.config_syncs()
                fake = self.fake([listed, *checkout('o/config', origin=self.CONFIG_REPO),
                                  (['git', 'rev-parse', '--path-format=absolute'], done('/r/.git')),
                                  (['git', 'rev-parse', '--verify'], done('sha')),
                                  (['git', 'symbolic-ref'], done('main')),
                                  (SYNC_HERE, done('ok: config [-]\n')),
                                  (['gh', 'pr', 'view'], done(json.dumps(merged)))])
                code, out = self.run_main('--pr', '7')
                self.assertEqual((code, len(fake.ran(SYNC_HERE)), len(synced)), (0, here, config), out)
                self.assertFalse(fake.ran(['claude']) or fake.ran(['ssh']))
                for touched in (['git', 'pull'], ['git', 'fetch'], ['git', 'branch', '-D'], ['gh', 'api', '-X', 'DELETE']):
                    self.assertFalse(fake.ran(touched))

    def test_a_live_checkout_on_the_merged_branch_goes_back_to_main(self):
        self.config_syncs()
        merged = dict(pr_data('MERGED', merge_sha='m1'), files=[{'path': 'README.md'}])
        fake = self.fake([(['git', 'worktree', 'list'],
                           done(f'worktree {ship.CONFIG_CHECKOUT.as_posix()}\nbranch refs/heads/feature\n')),
                          *checkout('o/config', origin=self.CONFIG_REPO),
                          (['git', 'rev-parse', '--path-format=absolute'], done('/r/.git')),
                          (['git', 'symbolic-ref'], done('feature')),
                          (['gh', 'pr', 'view'], done(json.dumps(merged)))])
        code, out = self.run_main('--pr', '7')
        self.assertEqual(code, 0, out)
        self.assertTrue(fake.ran(['git', 'checkout', 'main']))

    def config_syncs(self, status='at m1'):
        """Replace the config checkout's sync with one answering `status`. Returns a list that grows per call."""
        calls = []
        self.addCleanup(setattr, ship, 'sync_config', ship.sync_config)
        ship.sync_config = lambda: calls.append(True) or [('config', '-', status)]
        return calls

    def ship_readme_from_live_checkout(self):
        merged = dict(pr_data('MERGED', merge_sha='m1'), files=[{'path': 'README.md'}])
        self.fake([(['git', 'worktree', 'list'],
                    done(f'worktree {ship.CONFIG_CHECKOUT.as_posix()}\nbranch refs/heads/main\n')),
                   *checkout('o/config', origin=self.CONFIG_REPO),
                   (['git', 'rev-parse', '--path-format=absolute'], done('/r/.git')),
                   (['git', 'symbolic-ref'], done('main')),
                   (['gh', 'pr', 'view'], done(json.dumps(merged)))])
        return self.run_main('--pr', '7')

    def test_a_failed_config_update_alone_fails_the_ship(self):
        self.config_syncs('ERR: the checkout is not on main')
        code, out = self.ship_readme_from_live_checkout()
        self.assertEqual(code, 1, out)
        self.assertIn('ERR: the checkout is not on main: config [-]', out)

    def test_a_config_update_alone_gives_up_on_a_held_lock(self):
        calls = self.config_syncs()
        self.addCleanup(setattr, ship, 'lock_file', ship.lock_file)
        ship.lock_file, ship.SYNC_TIMEOUT = lambda fh: None, 0
        code, out = self.ship_readme_from_live_checkout()
        self.assertEqual((code, calls), (1, []), out)
        self.assertIn('another plugin update on this computer', out)

    def test_a_broken_desktop_launcher_never_stops_the_plugins(self):
        self.cached('session-mgr', 'skills/resume-sessions/scripts/desktop_launch.py', '')
        ship.INSTALLED.write_text(json.dumps({'plugins': {f'a@{ship.MARKETPLACE}': [{'scope': 'user'}]}}))
        self.fake([])
        self.assertIn('ok: a [user]', self.run_main('--sync-only')[1])

    def test_a_computer_out_of_reach_is_a_note(self):
        code, out, _, _ = self.ship_pr('global/CLAUDE.md', ssh=done(returncode=255, stderr='timed out'))
        self.assertEqual(code, 0, out)
        self.assertIn('note: no result from the sync on box', out)

    def test_an_error_on_another_computer_fails_the_ship(self):
        code, out, _, _ = self.ship_pr('global/CLAUDE.md', ssh=done('ERR: x: config [-]\n', returncode=1))
        self.assertEqual(code, 1, out)


class NonAsciiOutput(Base):
    def test_emoji_title_prints_under_a_cp1252_stdout(self):
        title = 'drainer: \U0001f4b0 Money label'
        data = dict(pr_data(state='CLOSED'), title=title)
        self.fake([(['git', '-C', 'unused', 'worktree'], done('worktree /r\n')),
                   *checkout(ship.PLUGINS_REPO, origin=ORIGIN),
                   (['gh', 'pr', 'view'], done(json.dumps(data)))])
        raw = io.BytesIO()
        saved = ship.sys.stdout, ship.sys.stderr
        ship.sys.stdout = io.TextIOWrapper(raw, encoding='cp1252', errors='strict')
        ship.sys.stderr = io.TextIOWrapper(io.BytesIO(), encoding='cp1252', errors='strict')
        try:
            code = ship.main(['--pr', '7', '--repo', 'unused'])
            ship.sys.stdout.flush()
            printed = raw.getvalue().decode('utf-8')
        finally:
            ship.sys.stdout, ship.sys.stderr = saved
        self.assertEqual(code, 1)
        self.assertIn(title, printed)


if __name__ == '__main__':
    unittest.main()
