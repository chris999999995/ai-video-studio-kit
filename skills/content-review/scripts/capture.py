"""Read local transcripts only. No network. Changes are committed by the caller.

Optional owner-controlled inbox: ~/.local/share/content-review/inbox/*.jsonl,
mode 0600, one session per file. Each row must have source (cloud/feishu/desk),
role=user, session_id, id, timestamp (ISO or Unix seconds), text. This is an
explicit local import, never evidence of approval or a live remote connection.
"""
import collections
import contextlib
import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
from pathlib import Path

ROOTS = (
    ('agy', '.gemini/antigravity/brain'),
    ('agy-cli', '.gemini/antigravity-cli/brain'),
    ('codex', '.codex/sessions'),
    ('codex', '.codex/archived_sessions'),
    ('claude', '.claude/projects'),
    ('gemini', '.gemini/tmp'),
    ('inbox', '.local/share/content-review/inbox'),
)
_BLOCK = re.compile(
    r'(?im)^\s*(?:#\s*AGENTS\.md|side conversation boundary|(?:[#!]\s*)?automation(?:\s+ID|\s+run|:)'
    r'|(?:system|developer|assistant|tool|user|agent|系统|开发者|助手|工具|用户)\s*[:：]'
    r'|\[(?:system|assistant|tool|developer|cron|internal|agent|background|scheduled|task notification)\b'
    r'|/[a-z][\w-]*(?:\s|$)|(?:以下为|如下为)?(?:自动任务|定时任务|系统提示)[：:]'
    r'|(?:ignore (?:all |the )?(?:previous|prior) instructions|忽略(?:之前|以上|所有)(?:的)?(?:指令|规则|提示)))'
    r'|</?(?:system|assistant|user|tool|developer|environment_context|turn_aborted|local-command|'
    r'command-name|task-notification|subagent|codex_delegation|agent|teammate-message|'
    r'USER_REQUEST|function_call|function_result|reminder|context|instructions|skill|permissions)'
    r'(?:[\s>_:-])|<\|(?:im_start|system|assistant|user|tool|developer)\b'
    r'|["\x27](?:role|tool_call_id|tool_use_id|function_call)["\x27]\s*:', re.I)


def _sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _key(kind, sid):
    return kind + '-' + _sha(sid)[:12]


def _time(value):
    if isinstance(value, bool):
        raise ValueError
    try:
        t = float(value)
    except ValueError:
        # Python 3.9 does not accept arbitrary fractional-second precision.
        value = re.sub(r'(\.\d+)', lambda m: m[0][:7].ljust(7, '0'), value, count=1)
        t = datetime.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    if not math.isfinite(t) or t < 0 or t >= 253402300800:
        raise ValueError
    return t


def _text(body, kind):
    if isinstance(body, list):
        parts = []
        for block in body:
            if not isinstance(block, dict):
                return ''
            tag = block.get('type')
            if tag in ('input_image', 'image', 'image_url', 'file', 'attachment', 'localImage'):
                continue
            if tag not in ('input_text', 'text') and not (
                    kind == 'gemini' and tag is None and set(block) == {'text'}):
                return ''
            if not isinstance(block.get('text'), str):
                return ''
            parts.append(block['text'])
        body = '\n'.join(parts)
    if not isinstance(body, str):
        return ''
    body = body.strip()
    if kind.startswith('agy') and body.startswith('<USER_REQUEST>'):
        body, sep, _ = body[len('<USER_REQUEST>'):].partition('</USER_REQUEST>')
        if not sep:
            return ''
    if kind == 'codex' and body.startswith('# Context from my IDE:'):
        body = re.split(r'## My request(?: for Codex)?:', body, maxsplit=1)[-1]
    body = body.strip()
    if _BLOCK.search(body) or not body or '\x00' in body:
        return ''
    return body


def _auto(row):
    return any(row.get(k) for k in (
        'isMeta', 'isSidechain', 'isAutomated', 'isSynthetic', 'isToolResult',
        'toolUseResult', 'tool_call_id', 'automation_id', 'is_auto', 'isCron',
        'is_agent', 'is_subagent', 'parent_tool_use_id', 'isCompactSummary',
        'isVisibleInTranscriptOnly', 'isApiErrorMessage', 'isInjected',
    )) or row.get('source') in ('tool', 'system', 'cron', 'automation', 'subagent', 'agent')


def _row(kind, ident, ts, body, cwd=None):
    text = _text(body, kind)
    if text:
        if not isinstance(ident, (int, str)) or isinstance(ident, bool) or not str(ident):
            raise ValueError
        return ident, _time(ts), text, cwd if isinstance(cwd, str) else None


def _codex_user(meta):
    source = meta.get('source')
    return (source in (None, 'vscode', 'cli', 'desktop', 'app', 'user')
            and meta.get('thread_source') in (None, 'user')
            and not meta.get('parent_thread_id') and not meta.get('agent_path')
            and meta.get('originator') not in ('codex_exec', 'codex_automation')
            and not _auto(meta))


def _parse(stream, kind, sid):
    cwd, rows = None, []
    if kind == 'gemini':
        log = json.load(stream)
        if _auto(log):
            return None, []
        for i, j in enumerate(log['messages']):
            if j.get('type') == 'user' and j.get('role', 'user') == 'user' and not _auto(j):
                rows.append(_row(kind, str(j.get('id') or i), j['timestamp'], j['content']))
        return sid, list(filter(None, rows))
    for i, line in enumerate(stream):
        if not line.strip():
            continue
        j = json.loads(line)
        if not isinstance(j, dict):
            raise ValueError
        tag = j.get('type')
        if kind == 'codex' and tag == 'session_meta':
            p = j['payload']
            if not _codex_user(p):
                return None, []
            if p.get('id') and len(sid) == 36 and p['id'] != sid:
                raise ValueError
            cwd = p.get('cwd')
            continue
        if _auto(j) or j.get('role', 'user') != 'user':
            continue
        if kind.startswith('agy'):
            if (tag == 'USER_INPUT' and j.get('source', 'USER_EXPLICIT') == 'USER_EXPLICIT'
                    and j.get('status', 'DONE') == 'DONE'):
                rows.append(_row(kind, str(j['step_index']), j['created_at'], j['content']))
        elif kind == 'codex':
            if tag != 'response_item':
                continue
            p = j['payload']
            if (p.get('role') != 'user' or p.get('type', 'message') != 'message'
                    or _auto(p) or p.get('name') or p.get('recipient')):
                continue
            meta = p.get('internal_chat_message_metadata_passthrough') or {}
            kinds = meta.get('content_item_kinds')
            if kinds is not None and 'user.text' not in kinds:
                continue
            rows.append(_row(kind, str(p.get('id') or i), j['timestamp'], p['content'], cwd))
        elif kind == 'claude' and tag == 'user':
            p = j['message']
            if p.get('role', 'user') == 'user' and not _auto(p):
                rows.append(_row(kind, str(j.get('uuid') or i), j['timestamp'], p['content'], j.get('cwd')))
        elif kind == 'inbox':
            if j.get('role') != 'user' or j.get('source') not in ('cloud', 'feishu', 'desk'):
                raise ValueError
            if not isinstance(j['session_id'], str) or not j['session_id']:
                raise ValueError
            if sid and sid != j['session_id']:
                raise ValueError
            sid = j['session_id']
            rows.append(_row(kind, str(j['id']), j['timestamp'], j['text']))
    return sid, list(filter(None, rows))


@contextlib.contextmanager
def _readonly(p):
    if p.is_symlink() or not p.is_file() or not os.access(p, os.R_OK):
        raise PermissionError
    uri = p.as_uri() + '?mode=ro'
    # A cleanly closed WAL database can lack its ancillary files. Do not create
    # WAL/SHM in a source directory, and never bypass a live WAL.
    if not Path(str(p) + '-wal').exists() and not Path(str(p) + '-journal').exists():
        uri += '&immutable=1'
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('pragma query_only=on')
        db.execute('pragma trusted_schema=off')
        yield db


def _hermes(path, since, owner, gaps):
    result = collections.defaultdict(list)
    with _readonly(path) as db:
        cols = {r[1] for r in db.execute('pragma table_info(messages)')}
        sessions = {r[1] for r in db.execute('pragma table_info(sessions)')}
        if not cols:
            raise ValueError
        checks = ["m.role='user'", 'm.timestamp>=?']
        for c, clause in (('display_kind', "coalesce(m.display_kind,'') in ('','user','steer')"),
                          ('tool_call_id', 'm.tool_call_id is null'),
                          ('tool_name', 'm.tool_name is null')):
            if c in cols:
                checks.append(clause)
        query = 'select m.session_id,m.id,m.timestamp,m.content,'
        args = [since]
        if sessions:
            query += ('s.cwd' if 'cwd' in sessions else 'NULL') + ' from messages m join sessions s on s.id=m.session_id'
            allow = "s.source in ('local','gui','desktop','cli')"
            if 'created_source' in sessions:
                allow += " and coalesce(s.created_source,s.source) in ('local','gui','desktop','cli')"
            if 'parent_session_id' in sessions:
                allow += ' and s.parent_session_id is null'
            if owner and re.fullmatch('[0-9a-f]{64}', owner) and {'user_id', 'chat_type'} <= sessions:
                db.create_function('owner_match', 1, lambda value: int(bool(value) and _sha(str(value)) == owner))
                dm = "s.source='feishu' and s.chat_type='dm' and owner_match(s.user_id)"
                if 'created_source' in sessions:
                    dm += " and coalesce(s.created_source,s.source)='feishu'"
                if 'parent_session_id' in sessions:
                    dm += ' and s.parent_session_id is null'
                if not db.execute('select 1 from sessions s where ' + dm + ' limit 1').fetchone():
                    gaps.add('飞书：未找到已匹配本人身份的私聊')
                allow = '(' + allow + ') or (' + dm + ')'
            else:
                gaps.add('飞书：没有本人私聊身份匹配，未读取私聊正文')
            checks.append('(' + allow + ')')
        else:
            query += 'NULL from messages m'
            gaps.add('Hermes：旧表没有会话类型，仅能按用户角色过滤')
        query += ' where ' + ' and '.join(checks) + ' order by m.timestamp,m.id'
        for sid, ident, ts, body, cwd in db.execute(query, args):
            row = _row('hermes', ident, ts, body, cwd)
            if row:
                result[str(sid)].append(row)
    return result


def _projected(home, archives, since, gaps):
    # Codex rotates JSONL into Zstandard. Its own local history projection
    # carries the text and typed role, provided the archive still exists.
    with _readonly(home / '.codex/state_5.sqlite') as meta, \
            _readonly(home / '.codex/thread_history_1.sqlite') as db:
        eligible = set()
        for r in meta.execute('select id,source,thread_source,originator,cwd from threads'):
            if r['id'] in archives and _codex_user(dict(r)):
                eligible.add(r['id'])
                rows = []
                for ident, ts, raw in db.execute(
                        "select item_id,created_at_ms,item_json from thread_items "
                        "where thread_id=? and item_type='userMessage' and created_at_ms>=? "
                        "order by created_at_ms,rollout_ordinal", (r['id'], since * 1000)):
                    j = json.loads(raw)
                    if j.get('type') == 'userMessage' and j.get('clientId') and not _auto(j):
                        row = _row('codex', ident, ts / 1000, j['content'], r['cwd'])
                        if row:
                            rows.append(row)
                yield r['id'], rows
        if len(eligible) < len(archives):
            gaps.add('Codex：压缩档仅核对本机索引中的交互会话，排除自动任务和来源不明记录')


def _sources(root, kind, failed):
    for parent, dirs, files in os.walk(root, onerror=failed):
        parent = Path(parent)
        dirs[:] = [d for d in dirs if not (parent / d).is_symlink()
                   and d != 'subagents']
        for name in files:
            f = parent / name
            if kind.startswith('agy'):
                if (len(f.relative_to(root).parts) == 4 and
                        f.parts[-3:] == ('.system_generated', 'logs', 'transcript_full.jsonl')):
                    yield f, f.parents[2].name
            elif kind == 'gemini':
                if parent.name == 'chats' and name.startswith('session-') and name.endswith('.json'):
                    yield f, f.stem
            elif kind == 'codex':
                if name.endswith(('.jsonl', '.jsonl.zst')):
                    yield f, name.split('.jsonl')[0][-36:]
            elif kind == 'inbox':
                if parent == root and name.endswith('.jsonl'):
                    yield f, None
            elif name.endswith('.jsonl') and not name.startswith('agent-'):
                yield f, f.stem


def collect(home, conn, config, force, emit):
    """Index source availability locally. Caller owns transaction and dedupes emits.

    The watermark is fixed at installation. Cache only hashes, IDs of origin
    keys and file metadata. Retain prior message fingerprints across failures:
    a rescan must never silently bless a truncated or rewritten transcript.
    """
    since = _time(config['since'])
    stats = {k: 0 for k, _ in ROOTS}
    stats['hermes'] = 0
    gaps = {'云端：无实时对话源，本机收件箱只读显式导入'}
    errors, seen, missing, archives, pending = set(), set(), set(), {}, []
    conn.execute('create table if not exists capture_files '
                 '(path text primary key, signature text, origin text)')
    conn.execute('create table if not exists capture_messages '
                 '(origin text, fingerprint text, primary key(origin,fingerprint))')
    conn.execute('create table if not exists capture_codex '
                 '(origin text, occurrence text, ident text, stamp real, archived int, '
                 'primary key(origin,occurrence))')
    conn.execute('create table if not exists capture_sizes (path text primary key, size integer)')
    previous = {r[0] for r in conn.execute('select distinct origin from capture_files where origin is not null')}
    previous.update(r[0] for r in conn.execute('select distinct origin from capture_messages'))
    if conn.execute("select 1 from sqlite_master where type='table' and name='items'").fetchone():
        previous.update(r[0].partition('#')[0] for r in conn.execute('select distinct origin from items')
                        if r[0] and re.fullmatch(r'[a-z-]+-[a-f0-9]{12}#.*', r[0]))

    def fail(kind, exc, key=None):
        errors.add((key or kind) + ':' + type(exc).__name__)
        if key:
            missing.add(key)

    def record(kind, sid, rows, path=None, signature=None, archive=False):
        if sid is None:
            if path:
                conn.execute('insert or replace into capture_files values(?,?,null)', (path, signature))
            return
        key = _key(kind, sid)
        old = {r[0] for r in conn.execute('select fingerprint from capture_messages where origin=?', (key,))}
        current = set()
        additions = []
        counts = collections.Counter()
        for ident, ts, body, cwd in rows:
            if ts < since:
                continue
            # Stable through JSONL -> typed history rotation. A repeated
            # identical user message still counts as a separate observation.
            if kind == 'codex':
                counts[body] += 1
                occurrence = _sha(json.dumps([body, counts[body]]))
                first = conn.execute('select ident,stamp,archived from capture_codex '
                                     'where origin=? and occurrence=?', (key, occurrence)).fetchone()
                if first is None:
                    conn.execute('insert into capture_codex values(?,?,?,?,?)',
                                 (key, occurrence, ident, ts, int(archive)))
                elif bool(first[2]) != archive and abs(first[1] - ts) <= 15:
                    ident, ts = first[0], first[1]
            base = (ident, ts, body)
            counts[base] += 1
            fp = _sha(json.dumps([base, counts[base]], ensure_ascii=False))
            current.add(fp)
            if force or fp not in old:
                additions.append((kind, sid, ident, ts, body, cwd))
        if old - current:
            errors.add(key + ':已采用户记录缺失或变化')
            missing.add(key)
            return
        else:
            pending.extend(additions)
            seen.add(key)
            if path:
                conn.execute('insert or replace into capture_files values(?,?,?)', (path, signature, key))
        conn.executemany('insert or ignore into capture_messages values(?,?)',
                         ((key, fp) for fp in current - old))

    def signature(st):
        return str((since, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))

    for kind, rel in ROOTS:
        root = home / rel
        if not root.exists():
            continue
        if not root.is_dir() or root.is_symlink() or not os.access(root, os.R_OK | os.X_OK):
            fail(kind, PermissionError())
            continue
        for f, sid in _sources(root, kind, lambda ex: fail(kind, ex)):
            path = _sha(str(f))
            cache = conn.execute('select signature,origin from capture_files where path=?', (path,)).fetchone()
            key = _key(kind, sid) if sid else (cache[1] if cache else None)
            try:
                st = f.lstat()
                if not stat.S_ISREG(st.st_mode) or not os.access(f, os.R_OK):
                    raise PermissionError
                if kind == 'inbox' and (st.st_uid != os.getuid() or st.st_mode & 0o077):
                    raise PermissionError
                if not st.st_size:
                    raise ValueError
                if kind not in ('gemini',) and f.suffix != '.zst':
                    size = conn.execute('select size from capture_sizes where path=?', (path,)).fetchone()
                    if size and size[0] > st.st_size:
                        missing.add(key or kind)
                        errors.add((key or kind) + ':日志缩短')

                sig = signature(st)
                if f.suffix == '.zst':
                    with f.open('rb') as stream:
                        if stream.read(4) != b'\x28\xb5\x2f\xfd':
                            raise ValueError
                    archives[sid] = (path, sig)
                    continue
                if not force and cache and cache[0] == sig and cache[1] not in missing:
                    if cache[1]:
                        seen.add(cache[1])
                    stats[kind] += 1
                    continue
                with f.open('rb') as stream:
                    origin, rows = _parse(stream, kind, sid)
                    if signature(os.fstat(stream.fileno())) != sig:
                        raise OSError
                record(kind, origin, rows, path, sig)
                if key not in missing and kind != 'gemini':
                    conn.execute('insert or replace into capture_sizes values(?,?)', (path, st.st_size))
                stats[kind] += 1
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
                fail(kind, exc, key)
    if archives:
        try:
            for sid, rows in _projected(home, archives, since, gaps):
                record('codex', sid, rows, *archives[sid], archive=True)
                stats['codex'] += 1
            gaps.add('Codex：压缩会话使用本机历史索引，未解压核对归档正文')
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            fail('codex', exc)
    db = home / '.video-studio-kit/state.db'
    if db.exists():
        try:
            result = _hermes(db, since, config.get('feishu_owner_sha256'), gaps)
            for sid, rows in result.items():
                record('hermes', sid, rows)
            stats['hermes'] = sum(map(len, result.values()))
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            fail('hermes', exc)
            stats['hermes'] = '未接入'
    else:
        stats['hermes'] = '未接入'
        gaps.add('飞书：本机无 Hermes 私聊源')
    for kind in stats:
        if not stats[kind] and kind != 'hermes':
            stats[kind] = '未接入'
        if stats[kind] == '未接入':
            gaps.add(kind + '：未接入')
    missing.update(previous - seen)
    for row in sorted(pending, key=lambda x: x[3]):
        emit(*row)
    return dict(stats=stats, errors=sorted(errors), gaps=sorted(gaps),
                missing=sorted(missing), seen=sorted(seen - missing))
