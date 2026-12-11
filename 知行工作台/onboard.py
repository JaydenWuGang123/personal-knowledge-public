"""Create and run a standalone Obsidian workbench on macOS or Linux."""

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from agent import LOCAL_VAULT, TZ, Inbox, approved_excerpts, atomic, ground, locked, read, safe_path
from release import PLUGIN, _write_snapshot, build
from runtime import LocalHermes


SOURCE = '笔记/实测解法.md'
HEADING = '已经验证的解法'
SOURCES = {SOURCE: (HEADING,)}
STAR_PLUGIN = 'personal-knowledge-stars'
STAR_FILES = ('main.js', 'manifest.json')
STAR_DIR = Path(__file__).resolve().with_name('star-plugin')
EXAMPLE = ('原照片已经备份。先复制三张样本，再按拍摄日期批量重命名。\n\n'
           '实测结果：三张副本均可打开，原照片数量一致。\n')
BOARD = '''filters:
  and:
    - 'file.inFolder("笔记/TIL")'
    - 'type == "til"'
views:
  - type: table
    name: 已采纳经验
    order:
      - file.name
      - note.status
      - note.date
'''
START = '''# 知行 · 个人智能体

在命令面板选择「知行 · 个人智能体：打开个人智能体」。若命令尚未出现，在社区插件中启用这个库自带的工作台。

运行「打开个人知识星图」，可以查看此库的笔记和链接。书写新笔记后，星图会跟着更新。选中笔记后可打开原文。

- [[笔记/实测解法|记录已实测的解法]]
- [[_同步/经验收件箱/收件箱|打开经验收件箱]]
- [[笔记/TIL选题看板.base|查看 TIL 看板]]

采纳后在终端运行上手指南中的 `cycle` 命令。原文和运行状态保存在此工作区。
'''


def locations(home):
    vault = safe_path(home, '知识库')
    state = safe_path(home, 'state')
    personal = LOCAL_VAULT.resolve()
    if home.is_relative_to(personal) or personal.is_relative_to(home):
        raise ValueError('请将工作区建在已有个人知识库之外')
    return vault, state


def star_program():
    checksums = json.loads(read(safe_path(STAR_DIR, 'checksums.json'), 2048))
    if not isinstance(checksums, dict) or checksums.keys() != set(STAR_FILES):
        raise ValueError('星图插件的文件清单无效')
    program = {}
    for name in STAR_FILES:
        path = safe_path(STAR_DIR, name)
        with path.open('rb') as stream:
            body = stream.read(524289)
        if len(body) > 524288 or sha256(body).hexdigest() != checksums[name]:
            raise ValueError('星图程序校验失败，请重新解压完整模板')
        program[name] = body.decode('utf-8')
    manifest = json.loads(program['manifest.json'])
    if not isinstance(manifest, dict) or manifest.get('id') != STAR_PLUGIN or manifest.get('isDesktopOnly') is not False:
        raise ValueError('星图插件标识与模板不匹配')
    return program


def initialize(home, example):
    vault, state = locations(home)
    stars = star_program()
    home.mkdir(mode=0o700)
    atomic(safe_path(vault, '首页.md'), START, exclusive=True)
    note = '# 实测解法\n\n## ' + HEADING + '\n\n'
    note += EXAMPLE if example else '<!-- 写一段适用条件和做法，另起一段记录实测结果。多个解法之间留空行。 -->\n'
    atomic(safe_path(vault, SOURCE), note, exclusive=True)
    atomic(safe_path(vault, '笔记/TIL选题看板.base'), BOARD, exclusive=True)
    plugins = safe_path(vault, '.obsidian/plugins')
    build(plugins, sources=SOURCES)
    for name, contents in stars.items():
        atomic(safe_path(plugins, STAR_PLUGIN + '/' + name), contents, exclusive=True)
    atomic(safe_path(vault, '.obsidian/community-plugins.json'), json.dumps([PLUGIN, STAR_PLUGIN]) + '\n', exclusive=True)
    now = datetime.now(TZ)
    with locked(state):
        inbox = Inbox(vault, state)
        excerpts = list(approved_excerpts(vault, SOURCES))
        if example:
            excerpt, = excerpts
            item = ground({'title': '用三张副本验证批量重命名', 'condition': 1, 'method': 2, 'evidence': 3}, excerpt)
            if item is None:
                raise ValueError('未通过示例证据校验')
            inbox.state['cards'][excerpt['id']] = dict(item, excerpt=excerpt, status='准备写入', slot='example')
        inbox.review(now, excerpts)
        _write_snapshot(vault, state, sources=SOURCES, standalone=True)
        atomic(safe_path(state, 'standalone.json'), json.dumps({'vault': str(vault)}) + '\n', exclusive=True)
    return vault


def cycle(home, model_file=None, backend=None):
    vault, state = locations(home)
    marker = json.loads(read(safe_path(state, 'standalone.json')))
    if marker != {'vault': str(vault)} or not vault.is_dir() or home.stat().st_mode & 0o077:
        raise ValueError('未找到匹配的私有工作区')
    with locked(state):
        inbox = Inbox(vault, state)
        now = datetime.now(TZ)
        excerpts = list(approved_excerpts(vault, SOURCES))
        inbox.review(now, excerpts)
        try:
            if model_file is not None:
                inbox.generate_due(now, excerpts, lambda: LocalHermes(model_file, backend=backend))
        finally:
            _write_snapshot(vault, state, sources=SOURCES, standalone=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=Path('知行工作区'))
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('init')
    create.add_argument('--example', action='store_true')
    run = commands.add_parser('cycle')
    run.add_argument('--model', type=Path)
    run.add_argument('--backend', choices=('metal', 'cpu'))
    args = parser.parse_args()
    if args.command == 'cycle' and args.backend and not args.model:
        parser.error('--backend 需要与 --model 一起使用')
    home = args.workspace.absolute()
    if home.resolve() != home:
        parser.error('工作区请使用实际目录，路径中不要包含符号链接或上级跳转')
    try:
        if args.command == 'init':
            print('在 Obsidian 中打开这个文件夹作为仓库：', initialize(home, args.example))
        else:
            cycle(home, args.model.resolve(strict=True) if args.model else None, args.backend)
            print('已处理审批并核对工作台快照。')
    except FileExistsError as error:
        parser.exit(1, f'无法创建，目标已存在：{error.filename}\n')
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'运行失败：{error}\n')


if __name__ == '__main__':
    main()
