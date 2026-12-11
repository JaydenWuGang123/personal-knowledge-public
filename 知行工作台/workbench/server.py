#!/usr/bin/env python3
"""Private macOS workbench for inspecting a trial or practising review in an isolated vault."""

import argparse
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import quote, urlencode, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agent import APPROVAL_STAGES, Inbox, LOCAL_VAULT, SOURCES, TZ, approved_excerpts, atomic, decision_revision, locked, plain, read, safe_path, selection, source_matches, source_text

from source_coverage import capture_coverage

ASSETS = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'application/javascript')}
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
DECISIONS = {'card': ('采纳', '跳过'), 'skill': ('启用技能', '拒绝技能')}
PENDING = {'待复核', '待审批'}
LOCKED_FOR_TRIAL = '真实试用库由 Obsidian 执行复核。'
DEMO = (
    ('批量重命名先做三个副本', '原照片已完成独立备份。', '复制三张样本，按拍摄日期试改名。', '实测结果：三张副本均可打开，原照片数量一致。'),
    ('先核对校验值，再恢复备份', '有一份可以读取的历史快照。', '先检查校验值，再把备份恢复到隔离目录。', '实测结果：恢复后的附件可以打开，校验值一致。'),
    ('换个设备，重新打开缓存原文', '手机已经下载本文和它引用的笔记。', '断网重开阅读页，点一次原文链接。', '实测结果：断网后仍能打开已下载的原文。'),
)


def seed(root, state):
    relative, headings = next(iter(SOURCES.items()))
    paragraphs = [''.join(row[1:3]) + '\n\n' + row[3] for row in DEMO]
    atomic(root / relative, '## ' + headings[0] + '\n\n' + '\n\n'.join(paragraphs) + '\n')
    now = datetime.now(TZ)
    with locked(state):
        inbox = Inbox(root, state)
        rows = list(approved_excerpts(root))
        for row, example in zip(rows, DEMO):
            inbox.state['cards'][row['id']] = dict(zip(('title', 'condition', 'method', 'evidence'), example),
                                                   excerpt=row, status='准备写入', slot=now.date().isoformat())
        inbox.state['last_slot'] = now.date().isoformat()
        inbox.write_pending()
        second = rows[1]['id']
        path = inbox.inbox_file(f'经验-{second[:12]}.md')
        atomic(path, read(path).replace('- [ ] 采纳', '- [x] 采纳'))
        inbox.propose_skill(second, inbox.state['cards'][second], '恢复备份前先保留校验步骤，再描述恢复操作。')
        inbox.run(now, None, decisions_only=True)


class Store:
    def __init__(self, root, state, demo, *, sources=SOURCES, runtime_label=''):
        self.root, self.state, self.demo = root, state, demo
        self.sources, self.runtime_label = sources, runtime_label
        self.trial_path = state / 'trial.json'
        self.events_path = state / 'workbench-events.json'

    def item(self, inbox, kind, key):
        record = inbox.state['cards' if kind == 'card' else 'skills'].get(key)
        if record is None:
            raise LookupError('这条记录已不可用，请刷新。')
        prefix = '经验' if kind == 'card' else '技能'
        note = inbox.inbox_file(f'{prefix}-{key[:12]}.md')
        content = read(note) if note.is_file() else ''
        tag = sha256((record['status'] + '\0' + content).encode()).hexdigest()
        return record, note, content, tag

    def snapshot(self, *, resolve_originals=True):
        inbox = Inbox(self.root, self.state)
        live = {}
        try:
            live = {piece['id']: piece for piece in approved_excerpts(self.root, self.sources)}
        except (OSError, ValueError):
            pass  # The journal and last saved evidence remain available.
        originals = {}
        if not self.demo and resolve_originals and self.sources is SOURCES:
            try:
                originals = {piece['id']: piece for piece in approved_excerpts(LOCAL_VAULT.resolve())}
            except (OSError, ValueError):
                pass  # The trial copy remains available when the original vault cannot be read.
        rows = {'cards': [], 'skills': []}
        for collection, kind in [('cards', 'card'), ('skills', 'skill')]:
            for key in reversed(inbox.state[collection]):
                item, _, content, revision = self.item(inbox, kind, key)
                if item['status'] == '准备写入':
                    continue
                record = {'id': key, 'kind': kind, 'title': item['title'], 'status': item['status'], 'revision': revision}
                if kind == 'card':
                    record['review_issue'] = item.get('review_issue', '')
                    if item.get('approval_stage') in APPROVAL_STAGES:
                        record['approval_stage'] = item['approval_stage']
                    if content and not record['review_issue'] and item['status'] == '待复核':
                        if selection(content, DECISIONS['card']) == '':
                            record['decision_revision'] = decision_revision(content)
                    proof = item['excerpt']
                    current = live.get(proof['id'])
                    original = originals.get(proof['id'])
                    opens_original = source_matches(proof, original)
                    record.update({k: item[k] for k in ('condition', 'method', 'evidence')})
                    record.update(section=proof['heading'], source=Path(proof['source']).name, source_line=proof['line'],
                                  context_line=proof.get('context_line'), excerpt=source_text(proof),
                                  checked=source_matches(proof, current))
                    visible = current if record['checked'] else proof
                    if opens_original:
                        visible = original
                    record['source_line'] = visible['line']
                    if 'context' in proof:
                        record['context_line'] = visible['context_line']
                    if not self.demo and (opens_original or current):
                        vault = LOCAL_VAULT.name if opens_original else self.root.name
                        record['source_url'] = 'obsidian://open?' + urlencode({
                            'vault': vault, 'file': visible['source'] + '#' + visible['heading'], 'paneType': 'tab',
                        }, quote_via=quote)
                else:
                    record['rule'] = item['rule']
                rows[collection].append(record)
        trial = json.loads(read(self.trial_path)) if self.trial_path.is_file() else {}
        rows.update(demo=self.demo, slot=inbox.state['last_slot'], active=inbox.state['active'][:12],
                    runs=inbox.state.get('runs', []),
                    coverage=[] if self.demo else capture_coverage(self.root),
                    active_rules=inbox.active_rules(), until=trial.get('until', ''),
                    events=self.events(),
                    runtime=self.runtime_label or ('样例工作区' if self.demo else {'cpu': 'CPU 容器推理', 'metal': 'Mac Metal 推理'}.get(
                        inbox.state.get('model_backend'), 'Mac 定时执行')))
        return rows

    def events(self):
        return json.loads(read(self.events_path)) if self.demo and self.events_path.exists() else []

    def write(self, body):
        if not self.demo:
            raise PermissionError(LOCKED_FOR_TRIAL)
        if not isinstance(body, dict) or set(body) != {'id', 'kind', 'revision', 'decision'}:
            raise ValueError('操作格式无效。')
        key, kind, rev, decision = (body[k] for k in ('id', 'kind', 'revision', 'decision'))
        if not all(isinstance(value, str) for value in (key, kind, rev, decision)) or kind not in DECISIONS:
            raise ValueError('操作不受支持。')
        if not all(re.fullmatch(r'[0-9a-f]{64}', value) for value in (key, rev)):
            raise ValueError('记录标识无效。')
        feedback = kind == 'card' and decision.startswith('修正：')
        if not feedback and decision not in DECISIONS[kind]:
            raise ValueError('操作不受支持。')
        with locked(self.state):
            inbox = Inbox(self.root, self.state)
            record, path, content, revision = self.item(inbox, kind, key)
            if revision != rev:
                raise BlockingIOError('这条记录已有变化，请重新查看。')
            if feedback:
                rule = decision.removeprefix('修正：').strip()
                if not plain(rule, 180) or not re.search(r'^修正：\s*$', content, re.M):
                    raise ValueError('请填写一条审批规则，或先处理当前提案。')
                content = re.sub(r'^修正：[ \t]*$', lambda _: '修正：'+rule, content, count=1, flags=re.M)
            else:
                if record['status'] not in PENDING or selection(content, DECISIONS[kind]) != '':
                    raise BlockingIOError('这条记录已有决定，请刷新查看。')
                content, hits = re.subn(r'^- \[ \] '+re.escape(decision)+r'$', '- [x] '+decision, content, flags=re.M)
                if hits != 1:
                    raise ValueError('审批控件已变化，请从原笔记查看。')
            now = datetime.now(TZ)
            atomic(path, content)
            inbox.run(now, None, decisions_only=True)
            history = self.events()
            history.append({'date': now.isoformat(timespec='seconds'), 'title': record['title'],
                            'decision': '提出修正' if feedback else record['status']})
            atomic(self.events_path, json.dumps(history[-40:], ensure_ascii=False))
            return self.snapshot()


class Workbench(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, port, store):
        super().__init__(('127.0.0.1', port), Handler)
        self.host_value = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host_value
        self.cookie_name = f'agent_review_{self.server_port}'
        self.store = store
        self.launch_key = secrets.token_urlsafe(32)
        self.session = secrets.token_urlsafe(32)
        self.claim = Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, payload, mime='application/json', headers=()):
        data = json.dumps(payload, ensure_ascii=False).encode() if mime == 'application/json' else payload
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', CSP)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def access(self, *, post=False):
        return self.headers.get('Host') == self.server.host_value and (not post or self.headers.get('Origin') == self.server.origin)

    def session_ok(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get('Cookie', ''))
        except CookieError:
            return False
        current = cookies.get(self.server.cookie_name)
        return bool(current and current.value.isascii() and compare_digest(current.value, self.server.session))

    def do_GET(self):
        if not self.access():
            return self.respond(403, {'error': '访问来源无效。'})
        path = urlsplit(self.path).path
        if path in ASSETS:
            file, mime = ASSETS[path]
            return self.respond(200, (HERE / file).read_bytes(), mime)
        if path != '/api/state':
            return self.respond(404, {'error': '入口不存在。'})
        if not self.session_ok():
            return self.respond(401, {'error': '请使用本机启动时打开的链接。'})
        try:
            self.respond(200, self.server.store.snapshot())
        except (OSError, ValueError, KeyError):
            self.respond(503, {'error': '试用资料暂不可读，请稍后重试。'})

    def do_POST(self):
        if not self.access(post=True):
            return self.respond(403, {'error': '访问来源无效。'})
        path = urlsplit(self.path).path
        if path not in ('/api/session', '/api/decision'):
            return self.respond(404, {'error': '入口不存在。'})
        if path == '/api/decision' and not self.session_ok():
            return self.respond(401, {'error': '请重新打开本机链接。'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2048 or self.headers.get_content_type() != 'application/json':
                raise ValueError('请求大小或格式有误。')
            self.connection.settimeout(5)
            body = json.loads(self.rfile.read(length))
            if path == '/api/session':
                token = body.get('token') if isinstance(body, dict) else None
                with self.server.claim:
                    key = self.server.launch_key
                    if not isinstance(token, str) or not token.isascii() or not key or not compare_digest(key, token):
                        return self.respond(401, {'error': '链接已使用或无效，请从本机重新打开。'})
                    self.server.launch_key = ''
                cookie = f'{self.server.cookie_name}={self.server.session}; HttpOnly; SameSite=Strict; Path=/'
                return self.respond(200, {'ok': True}, headers=[('Set-Cookie', cookie)])
            self.respond(200, self.server.store.write(body))
        except (PermissionError, LookupError, BlockingIOError, ValueError) as error:
            status = 403 if isinstance(error, PermissionError) else 404 if isinstance(error, LookupError) else 409 if isinstance(error, BlockingIOError) else 400
            self.respond(status, {'error': str(error) if status != 400 else '请求内容有误，请核对后重试。'})
        except OSError:
            self.respond(503, {'error': '本机操作尚未回读，请刷新后确认结果。'})


def serve(port, store):
    with Workbench(port, store) as server:
        print(server.origin+'/#key='+server.launch_key, flush=True)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--trial', action='store_true')
    args = parser.parse_args()
    if args.trial:
        home = Path.home()
        root = (home/'.local/share/personal-agent/Obsidian试用库').resolve(strict=True)
        state = (home/'.local/state/personal-agent/2026-12-04').resolve(strict=True)
        trial = json.loads(read(state/'trial.json'))
        if trial.get('vault') != str(root):
            raise SystemExit('试用库与状态不匹配。')
        serve(args.port, Store(root, state, False))
    else:
        with TemporaryDirectory(prefix='agent-workbench-') as path:
            root, state = Path(path).resolve()/'vault', Path(path).resolve()/'state'
            seed(root, state)
            serve(args.port, Store(root, state, True))


if __name__ == '__main__':
    main()
