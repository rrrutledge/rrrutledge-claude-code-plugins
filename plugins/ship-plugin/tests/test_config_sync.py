"""Tests for skills/ship-plugin/scripts/config_sync.py, on real git: a bare origin, a clone where changes merge, and the
live checkout, all in a temp folder. Only `gh` is faked, by FakeGitHub.

Run: python -m pytest plugins/ship-plugin
"""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / 'skills' / 'ship-plugin' / 'scripts' / 'config_sync.py'
_spec = importlib.util.spec_from_file_location('config_sync', SCRIPT)
config_sync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config_sync)

RULES = ''.join(f'rule {n}\n' for n in range(1, 21))
HOOK = ''.join(f'step_{n}()\n' for n in range(1, 21))
SETTINGS = json.dumps({f'key{n}': n for n in range(1, 21)}, indent=2) + '\n'
MINE, THEIRS = ('rule 15\n', 'rule 15 mine\n'), ('rule 3\n', 'rule 3 theirs\n')


def tip(repo, branch):
    """The commit a branch is at, read from its file, since starting git takes most of a test's time."""
    return (repo / 'refs' / 'heads' / branch).read_text().strip()


class FakeGitHub:
    """The PRs of the bare origin. `calls` holds each gh subcommand."""

    def __init__(self, origin):
        self.origin, self.prs, self.calls, self.down = origin, [], [], False
        self.meanwhile = lambda: None  # runs just before a listing is answered

    def head(self, branch):
        return tip(self.origin, branch)

    def __call__(self, cmd):
        self.calls.append(cmd[2])
        if self.down:
            raise config_sync.SyncError('gh is down')
        option = {a: b for a, b in zip(cmd, cmd[1:]) if a.startswith('--')}
        if cmd[2] == 'list':
            self.meanwhile()
            found = [pr for pr in reversed(self.prs) if pr['branch'] == option['--head']][:1]
            for pr in found:
                if pr['state'] == 'OPEN':
                    pr['headRefOid'] = self.head(pr['branch'])
                ref = self.origin / 'refs' / 'pull' / str(pr['number']) / 'head'
                ref.parent.mkdir(parents=True, exist_ok=True)
                ref.write_text(pr['headRefOid'] + '\n')
            return json.dumps(found)
        if cmd[2] == 'create':
            branch = option['--head']
            self.prs.append({'number': len(self.prs) + 1, 'branch': branch, 'state': 'OPEN', 'url': f'https://pr/{len(self.prs) + 1}',
                             'headRefOid': self.head(branch), 'title': option['--title'], 'body': option['--body']})
            return self.prs[-1]['url'] + '\n'
        assert cmd[2] == 'close', cmd
        next(pr for pr in self.prs if pr['branch'] == cmd[3])['state'] = 'CLOSED'
        return ''


class Base(unittest.TestCase):
    autocrlf = 'false'

    @classmethod
    def setUpClass(cls):
        """Make the repos once, for each test to copy, since starting git is slow."""
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.start = Path(folder.name) / 'start'
        cls.start.mkdir()
        settings = Path(folder.name) / 'gitconfig'
        settings.write_text(f'[user]\nname = t\nemail = t@example.com\n[core]\nautocrlf = {cls.autocrlf}\n[maintenance]\nauto = false\n')
        saved = {k: os.environ.get(k) for k in ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM')}
        os.environ.update(GIT_CONFIG_GLOBAL=str(settings), GIT_CONFIG_NOSYSTEM='1')
        cls.addClassCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.update({k: v}) for k, v in saved.items()])
        cls.run_git(cls.start, 'init', '-q', '--bare', '-b', 'main', 'origin.git')
        cls.run_git(cls.start, 'init', '-q', '-b', 'main', 'work')
        for path, text in {'global/CLAUDE.md': RULES, 'global/hook.py': HOOK, 'global/settings.json': SETTINGS,
                           'global/other.md': 'other\n', 'README.md': 'readme\n'}.items():
            (cls.start / 'work' / path).parent.mkdir(exist_ok=True)
            (cls.start / 'work' / path).write_bytes(text.encode())
        cls.run_git(cls.start / 'work', 'remote', 'add', 'origin', '../origin.git')
        cls.run_git(cls.start / 'work', 'add', '-A')
        cls.run_git(cls.start / 'work', 'commit', '-q', '-m', 'start')
        cls.run_git(cls.start / 'work', 'push', '-q', 'origin', 'main')
        cls.run_git(cls.start, 'clone', '-q', 'origin.git', 'live')
        cls.run_git(cls.start / 'live', 'remote', 'set-url', 'origin', '../origin.git')

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'repos'
        shutil.copytree(self.start, self.root)
        self.origin, self.work, self.live = (self.root / d for d in ('origin.git', 'work', 'live'))
        self.github = FakeGitHub(self.origin)
        real = config_sync._run

        def run(repo, cmd, **kw):
            return subprocess.CompletedProcess(cmd, 0, self.github(cmd), '') if cmd[0] == 'gh' else real(repo, cmd, **kw)
        config_sync._run = run
        self.addCleanup(setattr, config_sync, '_run', real)

    @staticmethod
    def run_git(cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def merge(self, files):
        """Merge a change to origin's main: {path: text, None to delete, or an (old, new) replacement}. Only `merge`
        and `squash_pr` move main, both from `work`, so `work` always has it."""
        for path, text in files.items():
            file = self.work / path
            file.parent.mkdir(exist_ok=True)
            if text is None:
                file.unlink()
            else:
                file.write_bytes((file.read_bytes().decode().replace(*text, 1) if isinstance(text, tuple) else text).encode())
        self.run_git(self.work, 'add', '-A')
        self.run_git(self.work, 'commit', '-q', '-m', 'merge')
        self.run_git(self.work, 'push', '-q', 'origin', 'main')

    def squash_pr(self):
        """Merge the open PR into main as GitHub's squash merge does, and delete its branch."""
        pr = self.github.prs[-1]
        pr['headRefOid'] = self.github.head(pr['branch'])
        self.run_git(self.work, 'fetch', '-q', 'origin')
        self.run_git(self.work, 'merge', '-q', '--squash', f'origin/{pr["branch"]}')
        self.run_git(self.work, 'commit', '-q', '-m', 'squash')
        self.run_git(self.work, 'push', '-q', 'origin', 'main', f':{pr["branch"]}')
        pr['state'] = 'MERGED'

    def close_pr(self):
        pr = self.github.prs[-1]
        pr.update(headRefOid=self.github.head(pr['branch']), state='CLOSED')

    def read(self, name='CLAUDE.md'):
        return (self.live / 'global' / name).read_bytes().decode().replace('\r\n', '\n')

    def edit(self, old, new, name='CLAUDE.md'):
        (self.live / 'global' / name).write_bytes(self.read(name).replace(old, new, 1).encode())

    def sync(self):
        """The rows' statuses, less the `at <commit>` one, once main is checked to have moved."""
        rows = config_sync.sync(self.live)
        self.assertEqual(tip(self.live / '.git', 'main'), tip(self.origin, 'main'))
        self.assertTrue(rows[0][2].startswith('at '))
        self.assertEqual(self.run_git(self.live, 'diff', '--cached', '--name-only'), '')
        return [status for _, _, status in rows[1:]]

    def pr_changes(self):
        """What the newest PR shows on GitHub: its added and removed lines."""
        diff = self.run_git(self.origin, 'diff', f'main...{self.github.prs[-1]["branch"]}')
        return [line for line in diff.splitlines() if line[:1] in '+-' and line[:3] not in ('+++', '---')]

    def edit_branches(self):
        return [[f.name for f in (repo / 'refs' / 'heads' / config_sync.BRANCHES).glob('*')]
                for repo in (self.live / '.git', self.origin)]


class NoEdit(Base):
    def test_a_merge_goes_live(self):
        self.merge({'global/CLAUDE.md': THEIRS, 'global/other.md': None, 'global/new.md': 'new\n', 'README.md': 'more\n'})
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace(*THEIRS))
        self.assertEqual(self.read('new.md'), 'new\n')
        self.assertFalse((self.live / 'global' / 'other.md').exists())
        self.assertEqual((self.live / 'README.md').read_text(), 'more\n')
        self.assertEqual(self.github.calls, [])

    def test_nothing_new_leaves_the_files_alone(self):
        before = (self.live / 'global' / 'CLAUDE.md').stat().st_mtime_ns
        self.assertEqual(self.sync(), [])
        self.assertEqual((self.live / 'global' / 'CLAUDE.md').stat().st_mtime_ns, before)

    def test_a_failed_fetch_changes_nothing(self):
        self.edit(*MINE)
        self.run_git(self.live, 'remote', 'set-url', 'origin', str(self.root / 'gone'))
        with self.assertRaises(config_sync.SyncError):
            config_sync.sync(self.live)
        self.assertEqual(self.read(), RULES.replace(*MINE))

    def test_off_main_or_with_its_own_commits_it_stops(self):
        self.run_git(self.live, 'checkout', '-q', '-b', 'other')
        with self.assertRaisesRegex(config_sync.SyncError, 'not on main'):
            config_sync.sync(self.live)
        self.run_git(self.live, 'checkout', '-q', 'main')
        self.run_git(self.live, 'commit', '-q', '--allow-empty', '-m', 'mine')
        with self.assertRaisesRegex(config_sync.SyncError, "GitHub's lacks"):
            config_sync.sync(self.live)

    def test_a_stray_file_outside_the_live_folder_stays_and_is_never_committed(self):
        (self.live / 'stray.txt').write_text('stray')
        self.merge({'global/CLAUDE.md': THEIRS})
        self.assertEqual(self.sync(), [])
        self.assertEqual((self.live / 'stray.txt').read_text(), 'stray')
        self.merge({'stray.txt': 'merged'})
        with self.assertRaisesRegex(config_sync.SyncError, 'stray.txt'):
            config_sync.sync(self.live)
        self.assertEqual((self.live / 'stray.txt').read_text(), 'stray')


class OpenEdit(Base):
    def test_an_edit_opens_one_pr_and_stays_live(self):
        self.edit(*MINE)
        self.assertEqual(self.sync(), ['opened https://pr/1'])
        self.assertEqual(self.pr_changes(), ['-rule 15', '+rule 15 mine'])
        self.assertIn('CLAUDE.md', self.github.prs[0]['title'])
        self.assertEqual(self.sync(), [])
        self.assertEqual(len(self.github.prs), 1)
        self.assertEqual(self.read(), RULES.replace(*MINE))

    def test_new_and_deleted_files_are_edits(self):
        (self.live / 'global' / 'agents').mkdir()
        (self.live / 'global' / 'agents' / 'a.md').write_text('agent\n')
        (self.live / 'global' / 'other.md').unlink()
        self.sync()
        self.assertEqual(sorted(self.pr_changes()), ['+agent', '-other'])
        self.close_pr()
        self.sync()
        self.assertEqual(self.read('other.md'), 'other\n')
        self.assertFalse((self.live / 'global' / 'agents').exists())

    def test_a_staged_edit_counts(self):
        self.edit(*MINE)
        self.run_git(self.live, 'add', '-A')
        self.assertEqual(self.sync(), ['opened https://pr/1'])

    def test_merges_beside_an_edit_go_live_and_stay_out_of_its_pr(self):
        self.edit(*MINE)
        self.sync()
        tip = self.github.head(self.github.prs[0]['branch'])
        self.merge({'global/CLAUDE.md': THEIRS, 'global/other.md': 'changed\n'})
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace(*MINE).replace(*THEIRS))
        self.assertEqual(self.read('other.md'), 'changed\n')
        self.sync()
        self.assertEqual(self.github.head(self.github.prs[0]['branch']), tip)
        self.edit('rule 9\n', 'rule 9 mine\n')
        self.sync()
        self.assertEqual(self.pr_changes(), ['-rule 9', '+rule 9 mine', '-rule 15', '+rule 15 mine'])

    def test_a_merge_taken_back_leaves_the_live_file_too(self):
        self.edit(*MINE)
        self.sync()
        self.merge({'global/CLAUDE.md': THEIRS})
        self.sync()
        self.edit('rule 9\n', 'rule 9 mine\n')
        self.sync()
        self.merge({'global/CLAUDE.md': THEIRS[::-1]})
        self.sync()
        self.assertNotIn('theirs', self.read())
        self.squash_pr()
        self.sync()
        self.assertEqual(self.read(), RULES.replace(*MINE).replace('rule 9\n', 'rule 9 mine\n'))

    def test_a_conflict_waits_while_other_files_update(self):
        self.edit(*MINE)
        self.sync()
        self.merge({'global/CLAUDE.md': ('rule 15\n', 'rule 15 theirs\n'), 'global/other.md': 'changed\n'})
        for _ in range(2):
            self.assertEqual([s.split(':')[0] for s in self.sync()], ['waiting'])
            self.assertEqual(self.read(), RULES.replace(*MINE))
            self.assertEqual(self.read('other.md'), 'changed\n')
        self.edit('rule 9\n', 'rule 9 mine\n')
        self.sync()
        self.assertIn('+rule 9 mine', self.pr_changes())
        self.assertEqual(self.read('other.md'), 'changed\n')
        self.close_pr()
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace('rule 15\n', 'rule 15 theirs\n'))

    def test_an_edit_and_a_conflicting_merge_in_one_sync(self):
        self.edit(*MINE)
        self.merge({'global/CLAUDE.md': ('rule 15\n', 'rule 15 theirs\n')})
        self.assertEqual([s.split(' ')[0] for s in self.sync()], ['opened', 'waiting:'])
        self.assertEqual(self.read(), RULES.replace(*MINE))
        self.assertEqual(self.sync()[0].split(' ')[0], 'waiting:')

    def test_any_merge_to_an_edited_script_waits(self):
        self.edit('step_15()', 'step_15(1)', 'hook.py')
        self.sync()
        self.merge({'global/hook.py': ('step_3()', 'step_3(2)')})
        self.assertEqual([s.split(':')[0] for s in self.sync()], ['waiting'])
        self.assertEqual(self.read('hook.py'), HOOK.replace('step_15()', 'step_15(1)'))
        self.squash_pr()
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read('hook.py'), HOOK.replace('step_15()', 'step_15(1)').replace('step_3()', 'step_3(2)'))

    def test_settings_combine_only_while_they_parse(self):
        self.edit('"key15": 15', '"key15": "mine"', 'settings.json')
        self.sync()
        self.merge({'global/settings.json': ('"key3": 3', '"key3": "theirs"')})
        self.assertEqual(self.sync(), [])
        combined = json.loads(self.read('settings.json'))
        self.assertEqual((combined['key3'], combined['key15']), ('theirs', 'mine'))
        self.merge({'global/settings.json': ('"key5": 5,', '"key5": 5')})
        self.assertEqual([s.split(':')[0] for s in self.sync()], ['waiting'])
        self.assertEqual(json.loads(self.read('settings.json'))['key15'], 'mine')

    def test_undoing_the_edit_closes_its_pr(self):
        self.edit(*MINE)
        self.sync()
        self.edit(*MINE[::-1])
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.github.prs[0]['state'], 'CLOSED')
        self.assertEqual(self.edit_branches(), [[], []])

    def test_a_pr_that_failed_to_open_opens_next_time(self):
        self.edit(*MINE)
        self.merge({'global/other.md': 'changed\n'})
        self.github.down = True
        with self.assertRaises(config_sync.SyncError):
            config_sync.sync(self.live)
        self.assertEqual((self.read(), self.read('other.md')), (RULES.replace(*MINE), 'changed\n'))
        self.github.down = False
        self.assertEqual(self.sync(), ['opened https://pr/1'])

    def test_a_sync_stopped_part_way_leaves_no_false_edit(self):
        self.edit(*MINE)
        self.sync()
        self.merge({'global/CLAUDE.md': THEIRS, 'global/other.md': 'changed\n'})
        (self.live / 'global' / 'other.md').write_bytes(b'changed\n')
        self.edit(*THEIRS)
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.pr_changes(), ['-rule 15', '+rule 15 mine'])

    def test_a_file_saved_during_the_sync_is_kept(self):
        self.merge({'global/CLAUDE.md': THEIRS})
        real = config_sync.put_live
        self.addCleanup(setattr, config_sync, 'put_live', real)

        def saved_first(*args):
            self.edit(*MINE)
            real(*args)
        config_sync.put_live = saved_first
        with self.assertRaises(config_sync.SyncError):
            config_sync.sync(self.live)
        self.assertEqual(self.read(), RULES.replace(*MINE))
        config_sync.put_live = real
        self.assertEqual(self.sync(), ['opened https://pr/1'])
        self.assertEqual(self.read(), RULES.replace(*MINE).replace(*THEIRS))


class SettledEdit(Base):
    def setUp(self):
        super().setUp()
        self.edit(*MINE)
        self.sync()

    def test_a_merged_edit_is_done(self):
        self.squash_pr()
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace(*MINE))
        self.assertEqual(self.edit_branches(), [[], []])
        self.assertEqual(self.sync(), [])

    def test_an_edit_reworded_in_review_goes_live_as_merged(self):
        self.squash_pr()
        self.merge({'global/CLAUDE.md': ('rule 15 mine\n', 'rule 15 reviewed\n')})
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace('rule 15\n', 'rule 15 reviewed\n'))

    def test_a_closed_edit_goes_back_to_main(self):
        self.merge({'global/CLAUDE.md': THEIRS})
        self.sync()
        self.close_pr()
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace(*THEIRS))
        self.assertEqual(self.edit_branches(), [[], []])

    def test_a_closed_edit_goes_back_to_main_once_its_branch_is_pruned_here(self):
        self.close_pr()
        branch = self.github.prs[0]['branch']
        self.run_git(self.live, 'push', '-q', 'origin', '--delete', branch)
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES)

    def test_an_edit_pushed_as_its_pr_merges_gets_its_own_pr(self):
        self.edit('rule 9\n', 'rule 9 later\n')
        real = config_sync.put_live
        self.addCleanup(setattr, config_sync, 'put_live', real)

        def merged_meanwhile(*args):
            real(*args)
            self.squash_pr()
        config_sync.put_live = merged_meanwhile
        config_sync.sync(self.live)
        config_sync.put_live = real
        self.assertEqual(self.sync(), ['opened https://pr/2'])
        self.assertEqual(self.pr_changes(), ['-rule 9', '+rule 9 later'])
        self.assertEqual(self.read(), RULES.replace(*MINE).replace('rule 9\n', 'rule 9 later\n'))

    def test_what_was_typed_after_the_last_push_gets_its_own_pr(self):
        for settle in (self.squash_pr, self.close_pr):
            with self.subTest(settle.__name__):
                self.edit('rule 9\n', 'rule 9 later\n')
                settle()
                self.assertEqual(self.sync(), [f'opened https://pr/{len(self.github.prs)}'])
                self.assertEqual(self.pr_changes(), ['-rule 9', '+rule 9 later'])
                self.assertIn('rule 9 later\n', self.read())
                self.edit('rule 9 later\n', 'rule 9\n')
                self.sync()
                self.edit('rule 12\n', 'rule 12 mine\n')
                self.sync()

    def test_a_later_edit_that_overlaps_the_settled_one_goes_on_as_a_new_pr(self):
        self.edit('rule 15 mine\n', 'rule 15 mine again\n')
        self.close_pr()
        self.assertEqual([s.split(' ')[0] for s in self.sync()], ['opened', 'waiting:'])
        self.assertEqual(self.read(), RULES.replace('rule 15\n', 'rule 15 mine again\n'))
        self.squash_pr()
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace('rule 15\n', 'rule 15 mine again\n'))

    def check_out_pr(self):
        """Put `work` on the PR's branch, for somebody else to push to. Returns the refspec that does."""
        branch = self.github.prs[0]['branch']
        self.run_git(self.work, 'fetch', '-q', 'origin')
        self.run_git(self.work, 'checkout', '-q', '-b', 'theirs', f'origin/{branch}')
        return f'theirs:{branch}'

    def test_an_edit_whose_pr_merges_during_the_sync_stays_live(self):
        self.github.meanwhile = self.squash_pr
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read(), RULES.replace(*MINE))

    def test_a_closed_edit_goes_back_after_its_pr_took_in_main(self):
        self.merge({'global/other.md': 'changed\n'})
        self.sync()
        refspec = self.check_out_pr()
        self.run_git(self.work, 'merge', '-q', 'main')
        self.run_git(self.work, 'push', '-q', 'origin', refspec)
        self.run_git(self.work, 'checkout', '-q', 'main')
        self.edit('rule 9\n', 'rule 9 later\n')
        self.sync()
        self.close_pr()
        self.assertEqual(self.sync(), ['opened https://pr/2'])
        self.assertEqual(self.read(), RULES.replace('rule 9\n', 'rule 9 later\n'))

    def test_a_folder_in_place_of_an_edited_file_stops_until_the_pr_is_closed(self):
        self.edit('other\n', 'other mine\n', 'other.md')
        self.sync()
        (self.work / 'global' / 'other.md').unlink()
        self.merge({'global/other.md/inner.md': 'inner\n'})
        with self.assertRaisesRegex(config_sync.SyncError, 'folder'):
            config_sync.sync(self.live)
        self.assertEqual(self.read('other.md'), 'other mine\n')
        self.close_pr()
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.read('other.md/inner.md'), 'inner\n')

    def test_a_pr_somebody_else_pushed_to_is_left_to_them(self):
        refspec = self.check_out_pr()
        file = self.work / 'global' / 'CLAUDE.md'
        file.write_bytes(file.read_bytes().replace(b'rule 15 mine', b'rule 15 reviewed'))
        self.run_git(self.work, 'commit', '-q', '-am', 'review')
        self.run_git(self.work, 'push', '-q', 'origin', refspec)
        self.run_git(self.work, 'checkout', '-q', 'main')
        self.run_git(self.live, 'fetch', '-q', 'origin')
        self.edit('rule 9\n', 'rule 9 later\n')
        self.assertIn('somebody else', self.sync()[0])
        self.assertEqual(self.pr_changes(), ['-rule 15', '+rule 15 reviewed'])
        self.squash_pr()
        self.assertEqual(self.sync(), ['opened https://pr/2'])
        self.assertEqual(self.read(), RULES.replace('rule 15\n', 'rule 15 reviewed\n').replace('rule 9\n', 'rule 9 later\n'))


class ReviewSession(Base):
    """Runs a stand-in for session-mgr's ensure-session.py, which notes each launch and leaves its receipt, or fails
    while the file `down` exists."""

    def setUp(self):
        super().setUp()
        self.launcher = self.root / 'ensure-session.py'
        self.launcher.write_text(
            'import json, os, sys\n'
            'from pathlib import Path\n'
            'here = Path(__file__).parent\n'
            'if (here / "down").exists():\n'
            '    sys.exit("claude is missing")\n'
            'args = dict(zip(sys.argv[1::2], sys.argv[2::2]))\n'
            'args["env"] = dict(os.environ)\n'
            'with open(here / "launches", "a") as f:\n'
            '    f.write(json.dumps(args) + "\\n")\n'
            'Path(args["--prompt-file"] + ".session").write_text("guid")\n')
        self.edit(*MINE)

    def sync(self):
        return [status for _, _, status in config_sync.sync(self.live, self.launcher)[1:]]

    def launches(self):
        file = self.root / 'launches'
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def test_a_new_pr_gets_one_session_and_a_later_edit_to_it_none(self):
        of_the_sync = {'CLAUDE_CODE_SESSION_ID': 'the-shipping-session', 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'}
        with mock.patch.dict(os.environ, of_the_sync):
            self.assertEqual(self.sync(), ['opened https://pr/1', 'opened a session to review https://pr/1'])
        self.edit('rule 9\n', 'rule 9 mine\n')
        self.assertEqual(self.sync(), [])
        launch, = self.launches()
        self.assertEqual((launch['--title'], launch['--cwd']), (self.github.prs[0]['title'], str(self.live)))
        self.assertFalse(of_the_sync.keys() & launch['env'].keys())
        brief = Path(launch['--prompt-file']).read_text(encoding='utf-8')
        self.assertIn('gh pr close https://pr/1`', brief)
        self.assertIn(f'--repo "{self.live.as_posix()}"', brief)
        self.assertEqual(self.run_git(self.live, 'diff', '--cached', '--name-only'), '')

    def test_a_failed_launch_is_an_error_and_the_next_sync_tries_again(self):
        (self.root / 'down').touch()
        opened, error = self.sync()
        self.assertEqual(opened, 'opened https://pr/1')
        self.assertRegex(error, '^ERR: .*claude is missing')
        (self.root / 'down').unlink()
        self.assertEqual(self.sync(), ['opened a session to review https://pr/1'])
        self.assertEqual(self.sync(), [])

    def test_the_next_pr_gets_its_own_session(self):
        self.sync()
        self.close_pr()
        self.sync()
        self.assertEqual(self.read(), RULES)
        self.edit('rule 9\n', 'rule 9 mine\n')
        self.sync()
        self.assertEqual(len({launch['--prompt-file'] for launch in self.launches()}), 2)


class WindowsLineEndings(Base):
    autocrlf = 'true'

    def test_line_endings_alone_are_no_edit(self):
        file = self.live / 'global' / 'CLAUDE.md'
        self.assertIn(b'\r\n', file.read_bytes())
        file.write_bytes(RULES.encode())
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.github.calls, [])
        self.edit(*MINE)
        self.merge({'global/CLAUDE.md': THEIRS})
        self.assertEqual(self.sync(), ['opened https://pr/1'])
        self.assertEqual(self.pr_changes(), ['-rule 15', '+rule 15 mine'])
        self.assertEqual(self.read(), RULES.replace(*MINE).replace(*THEIRS))


if __name__ == '__main__':
    unittest.main()
