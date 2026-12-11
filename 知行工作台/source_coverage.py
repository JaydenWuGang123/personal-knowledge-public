"""Publish and consume only the archive coverage metadata needed by the workbench."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

from agent import INBOX, atomic, locked, read, safe_path


COVERAGE_PATH = INBOX + '/采集来源汇总.md'
COVERAGE_CACHE = 'capture-overview.md'
COVERAGE_LIMIT = 8192
CAPTURE_REPORT = '_同步/采集状态.md'
CAPTURE_REPORT_LIMIT = 32768
RECEIPT_BLOCK = re.compile(r'^<!-- kb-capture-v1\n([^\n]+)\n-->$', re.M)
COUNTERS = {'seen', 'written', 'rejected', 'deferred'}
HEADER = '# 知行采集来源 v1\n\n' + chr(96) * 3 + 'json\n'
FOOTER = '\n' + chr(96) * 3 + '\n'
SOURCES = (
    ('chatgpt', 'ChatGPT', 'ChatGPT 采集任务'),
    ('codex', 'Codex', '本机自动归档'),
    ('cursor', 'Cursor', '本机自动归档'),
    ('antigravity', 'Antigravity', '本机自动归档'),
    ('claude', 'Claude Code', '本机自动归档'),
    ('gemini', 'Gemini', '本地 CLI · 网页自动备份 · 投递'),
    ('muse', 'Muse', '官方导出后归档 · 投递'),
    ('muse-code', 'Muse Code', '本机会话自动归档 · 投递'),
    ('doubao', '豆包', '网页自动备份 · 投递'),
    ('deepseek', 'DeepSeek', '网页自动备份 · 投递'),
    ('ant-afu', '蚂蚁阿福', '快捷投递'),
)
PROFILES = {key: (title, mode) for key, title, mode in SOURCES}
EXPORTERS = ('codex', 'cursor', 'antigravity', 'claude')
CHANNELS = {
    'gemini': ('gemini', '本地 CLI'),
    'muse-code': ('muse-code', '本机会话'),
    'official-muse': ('muse', '官方导出'),
    'browser-muse': ('muse', 'Meta AI 单聊'),
    **{f'browser-{key}': (key, '网页备份') for key in ('gemini', 'doubao', 'deepseek')},
    **{f'manual-{key}': (key, '主动导入或投递') for key in ('gemini', 'muse', 'muse-code', 'doubao', 'deepseek', 'ant-afu')},
}


def archive_counts(root):
    counts = {}
    for key, title, _ in SOURCES:
        folder = {'claude': 'Claude', 'muse-code': 'MuseCode'}.get(key, title)
        files = {}
        try:
            manifest = safe_path(root, f'_同步/{key}-manifest.json')
            entries = json.loads(read(manifest, 8388608)) if manifest.is_file() else []
            if not isinstance(entries, list):
                raise ValueError('无效的采集清单')
            for row in entries:
                if not isinstance(row, dict) or row.get('source') != key or not isinstance(row.get('path'), str):
                    continue
                relative = Path(row['path'])
                if len(relative.parts) != 3 or relative.parts[:2] != ('对话', folder) or relative.suffix != '.md':
                    continue
                try:
                    archive = safe_path(root, relative)
                    if archive.is_file():
                        value = row.get('updated_at')
                        day = value[:10] if isinstance(value, str) else ''
                        try:
                            day = date.fromisoformat(day).isoformat()
                        except ValueError:
                            day = ''
                        files[archive] = max(files.get(archive, ''), day)
                except (OSError, ValueError):
                    continue
            counts[key] = {'count': len(files), 'latest': max(files.values(), default='')}
        except (OSError, ValueError):
            counts[key] = {'count': None, 'latest': ''}
    return counts


def receipt_time(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00', value, re.ASCII):
        return ''
    try:
        return datetime.fromisoformat(value).isoformat(timespec='seconds')
    except ValueError:
        return ''


def capture_activity(report):
    if not report or len(report) > CAPTURE_REPORT_LIMIT:
        return {}
    blocks = RECEIPT_BLOCK.findall(report)
    if len(blocks) != 1:
        return {}
    try:
        payload = json.loads(blocks[0])
    except (ValueError, RecursionError):
        return {}
    if not isinstance(payload, dict) or payload.get('schema') != 1:
        return {}
    exports, channels = payload.get('exports'), payload.get('channels')
    if not isinstance(exports, dict) or not isinstance(channels, dict):
        return {}
    activity = {}
    for source in EXPORTERS:
        row = exports.get(source)
        if not isinstance(row, dict) or type(row.get('ok')) is not bool:
            continue
        activity[source] = [dict(label='导出任务', status='completed' if row['ok'] else 'failed',
                                 checked=receipt_time(row.get('checked')), latest=receipt_time(row.get('last_success')),
                                 latest_kind='execution', written=None)]
    for key, (source, label) in CHANNELS.items():
        row = channels.get(key)
        if not isinstance(row, dict):
            continue
        counts = row.get('counts')
        written = None
        if counts is None:
            status = 'unavailable'
        elif (isinstance(counts, dict) and counts.keys() == COUNTERS
              and all(type(value) is int and 0 <= value <= 1000000 for value in counts.values())
              and counts['deferred'] <= counts['seen']):
            written = counts['written']
            if counts['rejected']:
                status = 'review'
            elif counts['deferred']:
                status = 'deferred'
            elif not counts['seen']:
                status = 'no_input'
            else:
                status = 'written' if written else 'unchanged'
        else:
            continue
        activity.setdefault(source, []).append(dict(label=label, status=status, written=written,
                                                   checked=receipt_time(row.get('checked')),
                                                   latest=receipt_time(row.get('last_write')), latest_kind='archive'))
    return activity


def source_rows(counts, report=None):
    activity = capture_activity(report)
    return [dict(name=title, mode=mode, **counts[key], **({'activity': activity[key]} if key in activity else {}))
            for key, title, mode in SOURCES]


def capture_coverage(root):
    if not (root / '_同步').is_dir():
        return []
    try:
        report = read(safe_path(root, CAPTURE_REPORT), CAPTURE_REPORT_LIMIT)
    except (OSError, ValueError):
        report = None
    return source_rows(archive_counts(root), report)


def decode_summary(text):
    if not text.startswith(HEADER) or not text.endswith(FOOTER):
        raise ValueError('采集汇总格式无效')
    content = json.loads(text[len(HEADER):-len(FOOTER)])
    if not isinstance(content, dict) or set(content) != {'schema', 'checked', 'sources'} or content['schema'] != 1:
        raise ValueError('采集汇总版本无效')
    checked = content['checked']
    if not isinstance(checked, str):
        raise ValueError('采集时间无效')
    timestamp = datetime.fromisoformat(checked)
    if timestamp.tzinfo is None or timestamp.astimezone(timezone.utc).isoformat(timespec='seconds') != checked:
        raise ValueError('采集时间无效')
    counts = content['sources']
    if not isinstance(counts, dict) or counts.keys() != PROFILES.keys():
        raise ValueError('采集来源清单无效')
    for item in counts.values():
        if not isinstance(item, dict) or set(item) != {'count', 'latest'}:
            raise ValueError('采集汇总字段无效')
        count, latest = item['count'], item['latest']
        if (count is not None and (type(count) is not int or not 0 <= count <= 1000000)
                or not isinstance(latest, str)
                or latest and (not count or date.fromisoformat(latest).isoformat() != latest)):
            raise ValueError('采集汇总条数或日期无效')
    return timestamp, counts


def publish(root, state, now):
    if (not (root / '_同步').is_dir() or not state.is_dir() or root.is_relative_to(state)
            or state.is_relative_to(root) or state.stat().st_mode & 0o077):
        raise ValueError('需要已有采集库和独立的私有状态目录')
    with locked(safe_path(state, 'capture-overview')):
        target = safe_path(root, COVERAGE_PATH)
        checked = now.astimezone(timezone.utc).isoformat(timespec='seconds')
        data = {'schema': 1, 'checked': checked, 'sources': archive_counts(root)}
        text = HEADER + json.dumps(data, ensure_ascii=False, indent=2) + FOOTER
        decode_summary(text)
        if target.is_file():
            try:
                previous, _ = decode_summary(read(target, COVERAGE_LIMIT))
            except ValueError:
                previous = None
            if previous is not None and previous >= now.replace(microsecond=0):
                return False
        atomic(target, text)
        return True


def shared_coverage(state, payload, now, report=None):
    cache = safe_path(state, COVERAGE_CACHE)
    previous = None
    if cache.is_file():
        try:
            previous = decode_summary(read(cache, COVERAGE_LIMIT))
        except ValueError:
            pass  # Wait for a valid summary instead of publishing corrupt fields.
    summary = None
    if payload is not None:
        try:
            candidate = decode_summary(payload.decode('utf-8'))
            same_or_newer = previous is None or candidate[0] > previous[0] or candidate == previous
            if same_or_newer and candidate[0] <= now + timedelta(minutes=5):
                summary = candidate
                if candidate != previous:
                    atomic(cache, payload.decode('utf-8'))
        except (UnicodeError, ValueError):
            pass  # Keep the last verified metadata.
    accepted = summary or previous
    if accepted is None:
        return {'coverage_state': 'missing'}
    timestamp, counts = accepted
    stale = summary is None or now - timestamp > timedelta(hours=2)
    return {'coverage': source_rows(counts, report), 'coverage_state': 'stale' if stale else 'fresh',
            'coverage_checked': timestamp.isoformat(timespec='seconds')}


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vault', type=Path, required=True)
    parser.add_argument('--state-dir', type=Path, required=True)
    args = parser.parse_args()
    try:
        changed = publish(args.vault.resolve(strict=True), args.state_dir.resolve(strict=True), datetime.now(timezone.utc))
        print(json.dumps({'updated': changed}))
    except (OSError, ValueError) as error:
        parser.exit(1, f'采集汇总未生成：{type(error).__name__}\n')
