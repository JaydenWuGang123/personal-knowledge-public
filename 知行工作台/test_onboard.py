"""Check the public template through its CLI in a disposable checkout."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import unquote


TEMPLATE = Path(__file__).resolve().parent.parent
PROGRAM = '知行工作台'
WORKSPACE = '知行工作区'
AGENT = 'personal-agent-workbench'
STAR = 'personal-knowledge-stars'
SNAPSHOT = '_同步/个人智能体快照.json'
ORIGINAL = '笔记/实测解法.md'


class OnboardingTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix='zhixing-template-'))).resolve()
        self.repo = root / 'template'
        shutil.copytree(TEMPLATE / PROGRAM, self.repo / PROGRAM, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(TEMPLATE / '.gitignore', self.repo / '.gitignore')
        self.home = root / 'home'
        self.home.mkdir()
        self.vault = self.repo / WORKSPACE / '知识库'

    def run_cli(self, *args, success=True):
        result = subprocess.run([sys.executable, '-B', f'{PROGRAM}/onboard.py', *args],
                                cwd=self.repo, capture_output=True, text=True, timeout=15,
                                env={'HOME': str(self.home), 'PATH': os.defpath, 'PYTHONUTF8': '1'})
        self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
        return result

    def test_example_approval_is_recoverable_and_applied_once(self):
        self.run_cli('init', '--example')
        self.assertEqual((self.repo / WORKSPACE).stat().st_mode & 0o777, 0o700)
        configuration = self.vault / '.obsidian'
        self.assertEqual(json.loads((configuration / 'community-plugins.json').read_bytes()), [AGENT, STAR])
        for plugin in (AGENT, STAR):
            path = configuration / 'plugins' / plugin
            manifest = json.loads((path / 'manifest.json').read_bytes())
            self.assertEqual(manifest['id'], plugin)
            self.assertIs(manifest['isDesktopOnly'], False)
            self.assertGreater((path / 'main.js').stat().st_size, 0)
        main = configuration / 'plugins' / STAR / 'main.js'
        manifest = json.loads((self.repo / PROGRAM / 'star-plugin/checksums.json').read_bytes())
        self.assertEqual(sha256(main.read_bytes()).hexdigest(), manifest['main.js'])

        snapshot = self.vault / SNAPSHOT
        [card] = json.loads(snapshot.read_bytes())['data']['cards']
        self.assertEqual(card['status'], '待复核')
        self.assertEqual(card['source'], Path(ORIGINAL).name)
        self.assertIn('三张副本均可打开', (self.vault / ORIGINAL).read_text(encoding='utf-8'))
        approval = self.vault / '_同步/审批记录' / f"{card['id']}-{card['decision_revision']}-accept.md"
        approval.parent.mkdir(exist_ok=True)
        approval.write_text('# 知行审批记录 v1\n', encoding='utf-8')
        self.run_cli('cycle')
        [til] = (self.vault / '笔记/TIL').glob('*.md')
        contents = til.read_bytes()
        self.assertIn(f'../../{ORIGINAL}#已经验证的解法', unquote(contents.decode()))
        self.run_cli('cycle')
        self.assertEqual(list(til.parent.glob('*.md')), [til])
        self.assertEqual(til.read_bytes(), contents)
        self.assertEqual(json.loads(snapshot.read_bytes())['data']['cards'][0]['status'], '已入库')

        git = ['git', '-c', 'core.excludesFile=' + os.devnull]
        env = {'HOME': str(self.home), 'PATH': os.defpath, 'GIT_CONFIG_NOSYSTEM': '1'}
        subprocess.run([*git, 'init', '-q', str(self.repo)], check=True, timeout=10, env=env)
        subprocess.run([*git, '-C', str(self.repo), 'check-ignore', '-q', str(til)],
                       check=True, timeout=10, env=env)

    def test_empty_initialization_preserves_existing_workspace(self):
        self.run_cli('init')
        snapshot = self.vault / SNAPSHOT
        contents = snapshot.read_bytes()
        self.assertEqual(json.loads(contents)['data']['cards'], [])
        second = self.run_cli('init', '--example', success=False)
        self.assertIn('目标已存在', second.stderr)
        self.assertEqual(snapshot.read_bytes(), contents)

    def test_corrupt_plugin_creates_no_workspace(self):
        (self.repo / PROGRAM / 'star-plugin/main.js').write_text('broken', encoding='utf-8')
        result = self.run_cli('init', '--example', success=False)
        self.assertIn('星图程序校验失败', result.stderr)
        self.assertFalse((self.repo / WORKSPACE).exists())

    def test_refuses_a_path_beneath_the_existing_personal_vault(self):
        personal = self.home / 'personal-kb'
        personal.mkdir()
        result = self.run_cli('--workspace', str(personal / WORKSPACE), 'init', success=False)
        self.assertIn('已有个人知识库之外', result.stderr)
        self.assertEqual(list(personal.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
