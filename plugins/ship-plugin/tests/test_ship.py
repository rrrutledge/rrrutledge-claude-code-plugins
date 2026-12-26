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
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SHIP = os.path.join(HERE, '..', 'skills', 'ship-plugin', 'scripts', 'ship.py')

_spec = importlib.util.spec_from_file_location('ship', SHIP)
ship = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ship)

ORIGIN = 'https://github.com/rrrutledge/rrrutledge-claude-code-plugins.git'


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


class FakeRun:
    """Answers each call with the first scripted (prefix, result) whose prefix starts the command. A
    result may be a callable taking the command, or a list consumed one answer per call."""

    def __init__(self, script):
        self.script = script
        self.calls = []
        self.envs = []

    def __call__(self, cmd, cwd=None, timeout=None, env=None):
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
        self._saved = {k: getattr(ship, k) for k in ('run', 'CACHE', 'INSTALLED', 'HOME', 'PLUGINS_HOME', 'POLL_SECONDS', 'SCORE_TIMEOUT', 'GH_REPO', 'account_dirs')}
        ship.account_dirs = lambda: [None]
        self.tmp = Path(tempfile.mkdtemp())
        ship.PLUGINS_HOME = self.tmp / 'plugins_home'
        ship.CACHE = self.tmp / 'cache'
        ship.INSTALLED = self.tmp / 'installed_plugins.json'
        ship.HOME = self.tmp / 'home'
        ship.POLL_SECONDS = ship.SCORE_TIMEOUT = 0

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
        self.assertEqual(ship.checks_settled(pr_data()), [])

    def test_checks_that_cannot_be_read_are_not_green(self):
        self.fake([(['gh', 'pr', 'checks'], done(returncode=1, stderr='HTTP 502'))])
        self.assertIsNone(ship.checks_settled(pr_data()))

    def test_pending_then_failed_checks(self):
        self.fake([(['gh', 'pr', 'checks'], [done(json.dumps([{'name': 'a', 'bucket': 'pending'}])),
                                              done(json.dumps([{'name': 'a', 'bucket': 'fail'},
                                                               {'name': 'b', 'bucket': 'pass'}]))])])
        self.assertEqual(ship.wait_for(lambda: ship.checks_settled(pr_data()), 60, 'checks'), ['a'])

    def test_draft_and_behind_branch_are_fixed_up(self):
        fake = self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 3}))),
                          (['gh', 'pr', 'checks'], done('[]'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.mark_ready(pr_data(draft=True))
            ship.make_mergeable(pr_data(draft=True))
        self.assertTrue(fake.ran(['gh', 'pr', 'ready', '7']))
        self.assertTrue(fake.ran(['gh', 'pr', 'update-branch', '7']))

    def test_checks_a_branch_had_are_waited_for_after_the_base_is_merged_in(self):
        none = done(returncode=1, stderr="no checks reported on the 'feature' branch")
        green = done(json.dumps([{'name': 'a', 'bucket': 'pass'}]))
        pending = done(json.dumps([{'name': 'a', 'bucket': 'pending'}]))
        for answers, polls in (([green, none, green], 3), ([pending, none, pending, green], 4), ([none, none], 2)):
            fake = self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 1}))), (['gh', 'pr', 'checks'], answers)])
            with contextlib.redirect_stdout(io.StringIO()):
                ship.make_mergeable(pr_data())
            self.assertEqual(len(fake.ran(['gh', 'pr', 'checks'])), polls)

    def test_up_to_date_branch_is_left_alone(self):
        fake = self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 0}))),
                          (['gh', 'pr', 'checks'], done('[]'))])
        with contextlib.redirect_stdout(io.StringIO()):
            ship.make_mergeable(pr_data())
        self.assertFalse(fake.ran(['gh', 'pr', 'update-branch']))
        self.assertFalse(fake.ran(['gh', 'pr', 'ready']))

    def test_behind_check_compares_the_head_commit_so_a_fork_branch_resolves(self):
        fake = self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 0})))])
        ship.behind_by(dict(pr_data(), isCrossRepository=True))
        self.assertEqual(fake.ran(['gh', 'api'])[0][2], f'repos/{ship.GH_REPO}/compare/main...headsha')

    def test_workflows_awaiting_approval_stop_the_ship(self):
        fake = self.fake([(['gh', 'run', 'list'], done(json.dumps([{'workflowName': 'ci'}])))])
        with self.assertRaises(ship.ShipError) as e:
            ship.make_mergeable(pr_data())
        self.assertIn('approval', str(e.exception))
        self.assertIn('headsha', fake.ran(['gh', 'run', 'list'])[0])
        self.assertFalse(fake.ran(['gh', 'pr', 'update-branch']))

    def test_conflicting_update_stops(self):
        self.fake([(['gh', 'api'], done(json.dumps({'behind_by': 1}))),
                   (['gh', 'pr', 'update-branch'], done(returncode=1, stderr='merge conflict'))])
        with self.assertRaises(ship.ShipError) as e:
            ship.make_mergeable(pr_data())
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
    def test_bump_run_waits_for_run_to_appear_and_complete(self):
        self.fake([(['gh', 'run', 'list'], [done('[]'),
                                             done(json.dumps([{'status': 'in_progress', 'conclusion': ''}])),
                                             done(json.dumps([{'status': 'completed', 'conclusion': 'success'}]))])])
        self.assertEqual(ship.wait_for(lambda: ship.bump_run('abc'), 60, 'bump'), 'success')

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
            (['gh', 'pr', 'view'], view_answers),
            (['gh', 'api', f'repos/{slug}/compare/main...headsha'], done('{"behind_by": 0}')),
            (['gh', 'pr', 'checks'], done('[]')),
            (['gh', 'run', 'list', '--commit'], done('[]')),
            (['gh', 'run', 'list'],done(json.dumps([{'status': 'completed', 'conclusion': 'success'}]))),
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

    def test_plugins_pr_into_another_base_skips_the_rollout(self):
        merged = dict(pr_data('MERGED', merge_sha='m1'), baseRefName='stack')
        fake = self.chain([done(json.dumps(merged))], in_worktree=False)
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertFalse(fake.ran(['gh', 'run', 'list']))
        self.assertFalse(fake.ran(['claude']))
        self.assertTrue(fake.ran(['git', 'fetch', 'origin', 'stack:stack']))

    def test_plugins_main_checkout_off_main_is_an_error(self):
        ship.INSTALLED.write_text(json.dumps({'plugins': {}}), encoding='utf-8')
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        fake.script.insert(0, (['git', 'worktree', 'list'], done('worktree /r\nbranch refs/heads/wip\n')))
        code, out = self.run_ship()
        self.assertEqual(code, 1, out)
        self.assertIn('is not on main', out)

    def test_from_a_worktree_it_merges_then_stops_for_exit_worktree(self):
        fake = self.chain([done(json.dumps(pr_data())), done(json.dumps(pr_data('MERGED', merge_sha='m1')))],
                          in_worktree=True)
        code, out = self.run_ship()
        self.assertEqual(code, ship.EXIT_WORKTREE, out)
        self.assertIn('EXIT_WORKTREE keep', out)
        self.assertTrue(fake.ran(['gh', 'pr', 'merge', '7']))
        self.assertFalse(fake.ran(['git', 'pull']))

    def test_rerun_from_main_checkout_skips_the_merge_and_rolls_out(self):
        ship.INSTALLED.write_text(json.dumps({'plugins': {}}), encoding='utf-8')
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertFalse(fake.ran(['gh', 'pr', 'merge']))
        self.assertTrue(fake.ran(['git', 'pull', '--ff-only', 'origin', 'main']))
        self.assertIn('live: after a restart', out)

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

    def unattended(self, scored="{'draft_id': 'c-1'}", why_not=None, changed=None):
        """An unattended run against a stand-in for document-authoring's scorer."""
        self.cached_outcome_script().write_text(
            'class PullRequest:\n'
            '    def __init__(self, merge): self.merge = merge\n'
            'class sc:\n'
            f'    why_not = staticmethod(lambda scored: {why_not!r})\n'
            f'    release = staticmethod(lambda draft_id, pr: {changed!r} or pr.merge())\n'
            f'def scored_or_failed(url): return {scored}\n')
        moved = dict(pr_data(draft=True), headRefOid='newhead')
        fake = self.chain([done(json.dumps(pr_data(draft=True))), done(json.dumps(moved)),
                           done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        fake.script.insert(0, ([sys.executable], done('outcome: auto-sent\n')))
        code, out = self.run_ship(['--pr', '7', '--unattended'])
        names = [c[2] for c, _ in fake.calls if c[0] == sys.executable
                 or c[:3] in (['gh', 'pr', 'checks'], ['gh', 'pr', 'ready'], ['gh', 'pr', 'merge'])]
        return fake, code, out, names

    def test_a_pr_whose_score_does_not_pass_waits_untouched(self):
        for case, said in (({'why_not': 'it matches no record'}, 'it matches no record'), ({'scored': None}, 'waiting for its score'),
                           ({'scored': '1 / 0'}, 'could not be read (ZeroDivisionError')):
            with self.subTest(said):
                self.setUp()
                _, code, out, names = self.unattended(**case)
                self.assertEqual((code, names), (ship.WAITS, []), out)
                self.assertIn('WAITS: ', out)
                self.assertIn(said, out)

    def test_a_pr_that_changed_since_its_score_stays_a_draft(self):
        _, code, out, names = self.unattended(changed='he has spoken')
        self.assertEqual((code, names), (ship.WAITS, ['checks']), out)
        self.assertIn('WAITS: he has spoken', out)

    def test_a_pr_that_passes_is_marked_ready_and_merged_at_the_commit_that_was_checked(self):
        fake, code, out, names = self.unattended()
        self.assertEqual(code, 0, out)
        self.assertEqual(names, ['checks', 'ready', 'merge', 'outcome'])
        self.assertEqual(fake.ran(['gh', 'pr', 'merge'])[0][-2:], ['--match-head-commit', 'newhead'])

    def test_an_unattended_run_cannot_override_branch_protection(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            ship.main(['--pr', '7', '--unattended', '--admin'])

    def test_an_unattended_merge_is_never_queued(self):
        ship.run = FakeRun([(['gh', 'pr', 'merge'], done(returncode=1, stderr='head moved'))])
        with self.assertRaises(ship.ShipError):
            ship.merge(pr_data(), False, unattended=True)
        self.assertEqual(len(ship.run.ran(['gh', 'pr', 'merge'])), 1)

    def test_without_the_scorer_in_the_cache_the_pr_waits(self):
        self.assertIn('not in the plugin cache', ship.scored_pr('u')[2])

    def test_outcome_failure_is_a_note_and_the_ship_goes_on(self):
        self.cached_outcome_script()
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        fake.script.insert(0, ([sys.executable], done(stderr='Traceback\nImportError: x', returncode=1)))
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertIn('note: outcome not recorded (ImportError: x)', out)
        self.assertIn('live: after a restart', out)

    def test_a_hung_outcome_times_out_into_a_note(self):
        self.cached_outcome_script()
        fake = self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)

        def hang(cmd):
            raise subprocess.TimeoutExpired(cmd, ship.OUTCOME_TIMEOUT)

        fake.script.insert(0, ([sys.executable], hang))
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertIn('note: outcome not recorded (timed out', out)

    def rollout_output(self, *scopes):
        records = [{'scope': s} for s in scopes]
        ship.INSTALLED.write_text(json.dumps({'plugins': {f'drainer@{ship.MARKETPLACE}': records}}), encoding='utf-8')
        self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=False)
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        return out

    def test_plugin_updated_only_for_projects_gets_one_note(self):
        self.assertEqual(self.rollout_output('local', 'project').count('note: drainer'), 1)

    def test_plugin_with_a_user_install_gets_no_project_note(self):
        self.assertNotIn('note: drainer', self.rollout_output('project', 'user'))

    def test_other_repo_merges_and_syncs_main_without_the_plugin_rollout(self):
        fake = self.chain([done(json.dumps(pr_data())), done(json.dumps(pr_data('MERGED', merge_sha='m1')))],
                          in_worktree=False, origin='git@github.com:someone/app.git')
        code, out = self.run_ship()
        self.assertEqual(code, 0, out)
        self.assertTrue(fake.ran(['gh', 'pr', 'merge', '7', '--repo', 'someone/app']))
        self.assertTrue(fake.ran(['git', 'pull', '--ff-only', 'origin', 'main']))
        self.assertFalse(fake.ran(['gh', 'run', 'list', '--repo']))
        self.assertFalse(fake.ran(['claude']))
        self.assertNotIn('plugins:', out)

    def test_worktree_rerun_line_names_the_repo(self):
        self.chain([done(json.dumps(pr_data('MERGED', merge_sha='m1')))], in_worktree=True,
                   origin='https://github.com/someone/app')
        code, out = self.run_ship()
        self.assertEqual(code, ship.EXIT_WORKTREE, out)
        self.assertIn('--pr 7 --repo', out)


class Sync(Base):
    def write_installed(self, plugins):
        ship.INSTALLED.write_text(json.dumps({'plugins': plugins}), encoding='utf-8')

    def test_installed_targets_filters_marketplace_and_dedupes_scopes(self):
        m = ship.MARKETPLACE
        data = {'plugins': {f'a@{m}': [{'scope': 'user'}, {'scope': 'local'}, {'scope': 'local'}],
                            f'b@{m}': [{}],
                            'c@other': [{'scope': 'user'}]}}
        self.assertEqual(ship.installed_targets(data),
                         [(f'a@{m}', 'a', 'local'), (f'a@{m}', 'a', 'user'), (f'b@{m}', 'b', 'user')])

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

    def test_sync_skips_an_install_record_for_another_directory(self):
        m = ship.MARKETPLACE
        self.write_installed({f'a@{m}': [{'scope': 'project'}]})
        self.fake([(['claude', 'plugin', 'update', f'a@{m}'],
                    done(returncode=1, stderr='Plugin "a" is not installed at scope project (C:\\x)'))])
        self.assertEqual(ship.sync(), [('a', 'project', 'skipped (no install record for this directory)')])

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
