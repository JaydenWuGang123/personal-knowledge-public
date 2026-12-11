"""Build the data-free Obsidian plugin and write private workbench snapshots."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from agent import LOCAL_VAULT, SOURCES, atomic, locked, read, safe_path
from workbench.server import Store


HERE = Path(__file__).resolve().parent / 'workbench'
PLUGIN = 'personal-agent-workbench'
CURRENT = '_同步/个人智能体快照.json'
PREVIOUS = '_同步/个人智能体快照.上一版.json'
MAX_SNAPSHOT_BYTES = 2097152
CARD_FIELDS = ('id', 'kind', 'title', 'status', 'condition', 'method', 'evidence', 'section', 'source',
               'source_line', 'context_line', 'excerpt', 'checked', 'review_issue')
SKILL_FIELDS = ('id', 'kind', 'title', 'status', 'rule')
RUN_FIELDS = ('started', 'finished', 'slot', 'status', 'phase', 'candidates', 'accepted')


def build(directory, *, sources=SOURCES):
    target = safe_path(directory, PLUGIN)
    template = read(HERE / 'index.html')
    policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'"
    template = template.replace('<head>', f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">', 1)
    template = template.replace('<link rel="stylesheet" href="/style.css">', '<style>' + read(HERE / 'style.css') + '</style>', 1)
    template = template.replace('<script src="/app.js" defer></script>', '', 1)
    template = template.replace('</body>', '<script id="offline-data" type="application/json">WORKBENCH_DATA</script>'
                                '<script>' + read(HERE / 'app.js') + '</script></body>', 1)
    adapter = read(HERE / 'obsidian.js').replace('WORKBENCH_SOURCES', json.dumps([Path(name).name for name in sources]), 1)
    adapter = adapter.replace('WORKBENCH_TEMPLATE', json.dumps(template, ensure_ascii=False), 1)
    manifest = {'id': PLUGIN, 'name': '知行 · 个人智能体', 'version': '0.3.8', 'minAppVersion': '1.5.0',
                'description': '离线查看个人智能体的经验卡、技能提案和运行状态。',
                'author': '个人知识库', 'isDesktopOnly': False}
    for name, contents in [('main.js', adapter), ('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))]:
        atomic(safe_path(target, name), contents + '\n')
    return target


def publish(root, state):
    from trial import trial_vault

    if root == LOCAL_VAULT.resolve() or not trial_vault(root) or state.is_relative_to(root):
        raise ValueError('快照只能发布到已登记的隔离试用库')
    with locked(state):
        meta = json.loads(read(safe_path(state, 'trial.json')))
        if meta['vault'] != str(root):
            raise ValueError('试用状态与快照目标不匹配')
        return _write_snapshot(root, state)


def _write_snapshot(root, state, *, production=False, shared_sources=None, sources=SOURCES, standalone=False):
    runtime_label = '本地按需运行' if standalone else ''
    snapshot = Store(root, state, False, sources=sources, runtime_label=runtime_label).snapshot(resolve_originals=False)
    records = {kind: [{key: row[key] for key in fields} for row in snapshot[kind]]
               for kind, fields in [('cards', CARD_FIELDS), ('skills', SKILL_FIELDS)]}
    for card, row in zip(records['cards'], snapshot['cards']):
        if row['checked'] and 'decision_revision' in row:
            card['decision_revision'] = row['decision_revision']
        if 'approval_stage' in row:
            card['approval_stage'] = row['approval_stage']
    runs = [{key: row[key] for key in RUN_FIELDS} for row in snapshot['runs']]
    data = dict(records, demo=False, offline=True, slot=snapshot['slot'], active=snapshot['active'], runs=runs,
                until=snapshot['until'], events=[], runtime=snapshot['runtime'])
    if production:
        data.update(production=True, until='')
    if standalone:
        data['standalone'] = True
    if shared_sources is not None:
        data.update(shared_sources)
    elif snapshot['coverage']:
        data['coverage'] = snapshot['coverage']
    target = safe_path(root, CURRENT)
    previous = safe_path(root, PREVIOUS)
    old = ''
    if target.is_file():
        try:
            raw = read(target, MAX_SNAPSHOT_BYTES)
            candidate = json.loads(raw)
            if candidate.get('vault') == root.name and candidate.get('schema') == 1 and candidate.get('published'):
                if candidate.get('data') == data:
                    return False
                if all(isinstance(candidate.get('data', {}).get(name), list) for name in records):
                    old = raw
        except (ValueError, AttributeError):
            pass  # Preserve the previous good snapshot if the current one is damaged.
    result = {'schema': 1, 'vault': root.name, 'published': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), 'data': data}
    body = json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n'
    if len(body.encode()) > MAX_SNAPSHOT_BYTES:
        raise ValueError('快照超过可发布大小，旧版仍可阅读')
    if old:
        atomic(previous, old)
    atomic(target, body)
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    bundle = commands.add_parser('build')
    bundle.add_argument('directory', type=Path)
    snapshot = commands.add_parser('snapshot')
    snapshot.add_argument('--vault', type=Path, required=True)
    snapshot.add_argument('--state-dir', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'build':
        print(build(args.directory.resolve(strict=True)))
    else:
        print('已更新快照' if publish(args.vault.resolve(strict=True), args.state_dir.resolve(strict=True)) else '快照已是最新')
