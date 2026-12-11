#!/usr/bin/env python3
"""Prepare and schedule an isolated, seven-day Mac trial."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys

from agent import APPROVAL_CHOICES, FINISHED_CARDS, INBOX, LOCAL_VAULT, SOURCES, TZ, Inbox, atomic, approved_excerpts, current_slot, locked, safe_path, source_text
from runtime import LocalHermes


LABEL = 'local.personal-agent-trial'
MARKER = '.personal-agent-trial.json'


def refresh_sources(root):
    by_source = {relative: {} for relative in SOURCES}
    for excerpt in approved_excerpts(LOCAL_VAULT.resolve()):
        sections = by_source[excerpt['source']]
        sections.setdefault(excerpt['heading'], []).append(source_text(excerpt).replace('\n', '\n\n'))
    for relative, sections in by_source.items():
        text = '\n\n'.join('## ' + title + '\n\n' + '\n\n'.join(paragraphs) for title, paragraphs in sections.items())
        path = safe_path(root, relative)
        if not path.is_file() or path.read_text() != text + '\n':
            atomic(path, text + '\n')


def prepare(root):
    if root.exists():
        raise ValueError('请选择尚未创建的独立试用库目录')
    root.mkdir(parents=True, mode=0o700)
    refresh_sources(root)
    til = LOCAL_VAULT / '笔记/TIL'
    existing = til / '用睡眠窗口验证手机能独立打开原文.md'
    if existing.is_file() and not existing.is_symlink():
        atomic(safe_path(root, '笔记/TIL/' + existing.name), '# 已有合盖验收经验\n\nMac 睡眠时，iPhone 可打开原文。\n', exclusive=True)
    board = LOCAL_VAULT / '笔记/TIL选题看板.base'
    atomic(safe_path(root, '笔记/TIL选题看板.base'), board.read_text(), exclusive=True)
    atomic(safe_path(root, f'{INBOX}/收件箱.md'), '# 经验收件箱\n\n等候首轮试用。\n', exclusive=True)
    atomic(safe_path(root, '首页.md'), '# 个人 Agent 试用\n\n[打开经验收件箱](_同步/经验收件箱/收件箱.md)\n\n[打开 TIL 看板](笔记/TIL选题看板.base)\n', exclusive=True)
    atomic(safe_path(root, MARKER), json.dumps({'vault': str(root)}, ensure_ascii=False) + '\n', exclusive=True)


def on_tick(root, state, model):
    from release import publish

    meta = json.loads(safe_path(state, 'trial.json').read_text())
    if (meta['vault'] != str(root) or not trial_vault(root)
            or root == LOCAL_VAULT.resolve() or state.is_relative_to(root)):
        raise ValueError('试用任务与隔离库不匹配')
    now = datetime.now(TZ)
    if now >= datetime.fromisoformat(meta['until']):
        return
    try:
        execute_tick(root, state, now, lambda: LocalHermes(model),
                     durable=meta.get('approval_engine') == 'langgraph')
    except Exception:
        try:
            publish(root, state)
        except (OSError, ValueError) as error:
            print(f'同步快照生成失败：{type(error).__name__}', file=sys.stderr)
        raise
    publish(root, state)


def execute_tick(root, state, now, model_factory, *, durable=False, refresh_copies=True, backend=None):
    with locked(state):
        inbox = Inbox(root, state)
        history = inbox.state.get('runs', [])[-19:]
        if history and history[-1]['status'] == 'running':
            history[-1]['status'] = 'interrupted'
            history[-1]['finished'] = now.isoformat()
        run = dict(started=now.isoformat(), finished='', slot=current_slot(now), status='running',
                   phase='sources', candidates=None, accepted=None)
        history.append(run)
        inbox.state['runs'] = history
        if backend is not None:
            inbox.state['model_backend'] = backend
        inbox.save()
        before = set(inbox.state['cards'])
        accepted = {key for key, card in inbox.state['cards'].items() if card['status'] == '已入库'}
        try:
            if refresh_copies:
                refresh_sources(root)
            excerpts = list(approved_excerpts(root))
            run['phase'] = 'review'
            inbox.save()
            if durable:
                inbox.review(now, excerpts, card_reviewer=lambda rows, day: durable_cards(inbox, rows, day))
            else:
                inbox.review(now, excerpts)
            run['phase'] = 'review' if inbox.state['last_slot'] == run['slot'] else 'generation'
            inbox.save()
            inbox.generate_due(now, excerpts, model_factory)
            run['status'] = 'succeeded'
        except Exception:
            run['status'] = 'failed'
            raise
        finally:
            run['finished'] = datetime.now(TZ).isoformat()
            run['candidates'] = len(set(inbox.state['cards']) - before)
            run['accepted'] = sum(card['status'] == '已入库' and key not in accepted
                                  for key, card in inbox.state['cards'].items())
            inbox.save()


def durable_cards(inbox, excerpts, today):
    import re
    import sqlite3

    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt
    from langsmith import tracing_context

    cards = inbox.state['cards']
    decisions = {}
    inbox.decide_cards(excerpts, today, defer=decisions.__setitem__)

    def wait(state):
        result = interrupt({'card': state['card']})
        revision, choice = result
        if not re.fullmatch(r'[0-9a-f]{64}', revision) or choice not in APPROVAL_CHOICES:
            raise ValueError('审批决定无效')
        return {'card': state['card'], 'revision': revision, 'choice': choice}

    def apply(state):
        key = state['card']
        item = cards[key]
        resumed = item.get('approval_stage') in ('applying', 'finished', 'recovered')
        item['approval_stage'] = 'applying'
        inbox.save()
        inbox.decide_cards(excerpts, today, card_key=key, expected=(state['revision'], state['choice']))
        finished = item['status'] in FINISHED_CARDS
        item['approval_stage'] = ('recovered' if resumed else 'finished') if finished else 'waiting'
        inbox.save()
        return {'card': key, 'finished': finished}

    graph = StateGraph(dict)
    graph.add_node('wait', wait)
    graph.add_node('apply', apply)
    graph.add_edge(START, 'wait')
    graph.add_edge('wait', 'apply')
    graph.add_conditional_edges('apply', lambda state: END if state['finished'] else 'wait', [END, 'wait'])
    directory = inbox.state_path.parent
    database = safe_path(directory, 'approvals.sqlite')
    for suffix in ('-wal', '-shm', '-journal'):
        safe_path(directory, database.name + suffix)
    serde = JsonPlusSerializer(allowed_msgpack_modules=None)
    with tracing_context(enabled=False), closing(sqlite3.connect(database, check_same_thread=False)) as connection:
        app = graph.compile(checkpointer=SqliteSaver(connection, serde=serde))
        for key, item in cards.items():
            if item['status'] in FINISHED_CARDS and item.get('approval_stage') not in ('applying', 'finished', 'recovered'):
                item.pop('approval_stage', None)
                continue
            config = {'configurable': {'thread_id': key}}
            checkpoint = app.get_state(config)
            if checkpoint.next == ('apply',):
                item['approval_stage'] = 'applying'
                app.invoke(None, config, durability='sync')
            elif item['status'] not in FINISHED_CARDS:
                if not checkpoint.values:
                    app.invoke({'card': key}, config, durability='sync')
                item['approval_stage'] = 'waiting'
                if key in decisions:
                    app.invoke(Command(resume=decisions[key]), config, durability='sync')


def trial_vault(root):
    path = safe_path(root, MARKER)
    return path.is_file() and json.loads(path.read_text()).get('vault') == str(root)


def start(root, state, model, report):
    if not trial_vault(root):
        raise ValueError('只允许启动由本工具准备的隔离试用库')
    evidence = json.loads(report.read_text())
    if not evidence.get('batch_pass') or not evidence.get('skill_improved_holdout'):
        raise ValueError('须先通过真实模型和技能对照')
    agents = Path.home() / 'Library/LaunchAgents'
    plist = safe_path(agents.resolve(), LABEL + '.plist')
    domain = f'gui/{os.getuid()}'
    if subprocess.run(['launchctl', 'print', domain + '/' + LABEL], capture_output=True).returncode == 0:
        raise RuntimeError('隔离试用已经运行')
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    if state.stat().st_mode & 0o077:
        raise ValueError('试用状态目录必须仅当前用户可读写')
    log = safe_path(state, 'trial.log')
    now = datetime.now(TZ)
    trial_path = safe_path(state, 'trial.json')
    if trial_path.exists():
        if json.loads(trial_path.read_text()).get('vault') != str(root):
            raise ValueError('已有试用记录属于另一知识库')
    else:
        atomic(trial_path, json.dumps({'vault': str(root), 'started': now.isoformat(),
               'until': (now + timedelta(days=7)).isoformat()}, ensure_ascii=False) + '\n', exclusive=True)
    config = {'Label': LABEL, 'StartInterval': 1800, 'RunAtLoad': True,
              'ProgramArguments': [sys.executable, str(Path(__file__).resolve()), 'tick', '--vault', str(root),
                                   '--state-dir', str(state), '--model', str(model)],
              'StandardOutPath': str(log), 'StandardErrorPath': str(log),
              'EnvironmentVariables': {'PATH': '/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin'}}
    data = plistlib.dumps(config)
    if plist.exists():
        if plist.read_bytes() != data:
            raise ValueError('已有同名任务使用不同设置')
    else:
        atomic(plist, data.decode(), exclusive=True)
    subprocess.run(['launchctl', 'bootstrap', domain, str(plist)], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('prepare', 'tick', 'start'))
    parser.add_argument('--vault', type=Path, required=True)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--model', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    root = args.vault.resolve()
    if root == LOCAL_VAULT.resolve():
        parser.error('试用库与正式库必须分开')
    if args.command == 'prepare':
        prepare(root)
    else:
        if args.state_dir is None or args.model is None or (args.command == 'start' and args.report is None):
            parser.error('缺少状态目录、模型或验收报告')
        state, model = args.state_dir.resolve(), args.model.resolve(strict=True)
        if state.is_relative_to(root):
            parser.error('状态目录必须独立于知识库')
        if args.command == 'tick':
            on_tick(root, state, model)
        else:
            start(root, state, model, args.report)
