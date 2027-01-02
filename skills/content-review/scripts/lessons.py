#!/usr/bin/python3 -B
"""Personal lesson registry. Both writers keep raw evidence on their own Mac."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import decisions

ROOT = Path.home() / '.local/share/content-review'
TTL = 86400
LIMIT = 8 * 1024 * 1024
SSH = ['/usr/bin/ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
       os.environ.get('CONTENT_REVIEW_HUB_HOST', 'primary'), 'content-review-lessons exchange']
# No free-form text from a ledger, report or network response becomes a rule.
BOOK = {
    'reaction': ('表演时序', '反应镜头先呈现触发，再让人物察觉，动作后出现笑容，最后落快门。',
                 '人物先笑，观众才看到触发原因。', '按秒核对触发、察觉、动手、笑、快门。'),
    'price': ('商业核对', '改价按批准条件核查全部呈现层和口播。',
              '只改价卡，隐藏字幕仍保留旧价。', '按元对比核准价、价卡、可见字幕、隐藏字幕、口播。'),
    'reveal': ('创意策划', '比较镜头先让观众看到对照，再引入标记和揭晓。',
               '揭晓在先，对照图随后才可辨识。', '按秒核对比较图可见、标记、揭晓。'),
    'continuity': ('质感构图', '局部返工要比对未授权改动的邻镜。',
                   '修一镜时连邻镜也被重排。', '核对同一邻镜的原版与返工版内容摘要。'),
    'speech': ('剪辑声音', '检查口型与字头、字尾的偏移，两端各不超过 100 毫秒。',
               '字头同步，句尾出现拖音。', '按毫秒核对声音起止与口型起止。')
}
TOPICS = {entry[0] for entry in BOOK.values()}
AGENTS = ('agy', 'agy-cli', 'codex', 'claude', 'gemini', 'hermes', 'muse', 'owner')
ACTIONS = ('propose', 'review', 'approve', 'reject', 'revoke', 'rollback')


def require(ok):
    if not ok:
        raise ValueError('invalid lesson state or evidence')


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def hex_id(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def atomic(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def locked(path):
    with path.open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read(path, default=None):
    if default is not None and not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf8'))


def collect(conn):
    # Never use SELECT * here. Rebuild from the ledger so a lost outbox is repairable.
    now = time.time()
    found, seen_assets = {}, {}
    for uid, project, topic, path, checksum, version, expiry, artifact, asset in conn.execute("""
          SELECT i.id,i.project,i.topic,i.evidence,i.checksum,p.version,p.expires,p.artifact,p.asset
          FROM items i JOIN proof p ON i.id=p.id AND i.checksum=p.sha
          WHERE i.status='已验证' AND i.project!='待归属'
          AND p.verified>0 AND p.verified<=? AND p.expires>?""", (now, now)):
        if not project or topic not in TOPICS or not path or not hex_id(checksum):
            continue
        try:
            file = Path(path)
            report = decisions.load(file)
            if decisions.digest(file) != checksum or report['decision'] != '通过':
                continue
            if report['project'] != project or report['version'] != version:
                continue
            if artifact not in seen_assets:
                seen_assets[artifact] = decisions.digest(Path(artifact))
            if report['sha256'] != asset or asset != seen_assets[artifact]:
                continue
            if report['items'][uid]['decision'] not in ('已修复', '已核对'):
                continue
            ref = file.parent / report['measurements']
            measures = decisions.load(ref)
            if decisions.digest(ref) != report['measurements_sha256'] or measures['passed'] is not True:
                continue
            if any(report[k] != measures[k] for k in ['project','version','sha256']):
                continue
            code = measures['observations'][uid]['check']
            if code not in BOOK or BOOK[code][0] != topic:
                continue
            values = measures['checks'][code]
            decisions.regression(code, values)
        except (OSError, TypeError, ValueError, KeyError):
            continue
        found[digest(['feedback', uid])] = {
            'scope': digest(['scope', project]), 'topic': topic,
            'proof': digest(['proof', checksum]), 'expires': int(expiry),
            'metric': digest([digest(['proof', checksum]), values]), 'check': code}
    return found


def validate(batch):
    require(isinstance(batch, dict) and set(batch) == {'schema', 'put', 'drop', 'inventory'})
    require(batch['schema'] == 1 and hex_id(batch['inventory']))
    require(isinstance(batch['drop'], list) and isinstance(batch['put'], dict))
    require(all(hex_id(k) and k not in batch['put'] for k in batch['drop']))
    for k, row in batch['put'].items():
        require(hex_id(k) and set(row) == {'scope', 'topic', 'proof', 'expires', 'check', 'metric'})
        require(row['check'] in BOOK and BOOK[row['check']][0] == row['topic'] and hex_id(row['metric']))
        require(hex_id(row['scope']) and hex_id(row['proof']) and row['topic'] in TOPICS)
        require(type(row['expires']) is int and 0 < row['expires'] < 2**34)
    require(len(encode(batch).encode()) <= LIMIT)


def counterexample(code, d):
    require(isinstance(d, dict))
    if code == 'continuity':
        require(set(d) == {'left', 'right'})
        for pair in d.values():
            require(isinstance(pair, list) and len(pair) == 2 and all(map(hex_id, pair)))
    elif code == 'speech':
        require(set(d) == {'offset_ms', 'intact'} and type(d['intact']) is bool)
        require(isinstance(d['offset_ms'], list) and len(d['offset_ms']) >= 2)
        require(all(type(n) in (int, float) and abs(n) < 10**6 for n in d['offset_ms']))
    else:
        fields = {'reaction': 'trigger notice action smile shutter',
                  'price': 'approved card speech subtitle hidden', 'reveal': 'compare mark reveal'}
        base = set(fields[code].split())
        require(set(d) == base or (code == 'reaction' and set(d) == base | {'word','turn','settle'}))
        require(all(map(decisions.finite, d.values())))
    try:
        decisions.regression(code, d)
    except ValueError:
        return True
    return False


def check_report(code, report, source, second):
    require(set(report) == {'other', 'failed', 'corrected', 'replay'})
    require(hex_id(report['other']) and counterexample(code, report['failed']))
    for field, row in [('corrected', source), ('replay', second)]:
        require(row['check'] == code and digest([row['proof'], report[field]]) == row['metric'])
        decisions.regression(code, report[field])
    if code == 'price':
        require(report['failed']['approved'] == report['corrected']['approved'])
    if code == 'continuity':
        for side in ('left', 'right'):
            require(report['failed'][side][0] == report['corrected'][side][0])


def merge(db):
    available, conflict = {}, set()
    for src in db['sources'].values():
        for uid, row in src.items():
            if row is None or row['expires'] <= time.time():
                conflict.add(uid)
            elif uid not in available:
                available[uid] = row
            else:
                other = available[uid]
                if any(row[k] != other[k] for k in ('scope', 'proof', 'metric', 'topic', 'check')):
                    conflict.add(uid)
                elif row['expires'] < other['expires']:
                    available[uid] = row
    return {k: v for k, v in available.items() if k not in conflict}, conflict & available.keys()


def eligible(uid, entry, available):
    other = entry['report']['other'] if 'report' in entry else None
    return (uid in available and available[uid] == entry['source']
            and (not other or available.get(other) == entry['second']))


def record(db, uid, item):
    history = db['log'].setdefault(uid, [])
    history.append(dict(item, rev=len(history)+1, at=int(time.time())))
    db['version'] += 1


def decide(db, available, args):
    uid, op = args.id, args.cmd
    history = db['log'].get(uid, [])
    last = history[-1] if history else {}
    state = last.get('state')
    if op == 'propose':
        require(state in (None, 'reject', 'revoke', 'invalid'))
        require(uid in available and available[uid]['topic'] == BOOK[args.check][0])
        entry = dict(check=args.check, author=args.author, source=available[uid])
    elif op == 'review':
        require(state == 'propose' and args.reviewer != last['author'])
        report = read(Path(args.report))
        second = available[report['other']]
        check_report(last['check'], report, last['source'], second)
        require(second['scope'] != last['source']['scope'] and second['topic'] == last['source']['topic'])
        require(second['proof'] != last['source']['proof'])
        entry = dict(last, report=dict(other=report['other'], hash=digest(report)),
                     reviewer=args.reviewer, second=second)
    else:
        require(args.rev == len(history) and history)
        entry = last
        if op == 'rollback':
            require(1 <= args.target < args.rev)
            entry = dict(history[args.target-1], target=args.target)
            require(entry['state'] == 'approve' and eligible(uid, entry, available))
        else:
            states = {'approve': ('review',), 'reject': ('propose', 'review'),
                      'revoke': ('approve', 'rollback')}
            require(state in states[op])
    if op in ('approve', 'rollback'):
        require(not any(k != uid and h[-1]['state'] in ('approve', 'rollback')
                        and h[-1]['check'] == entry['check'] for k,h in db['log'].items()))
    record(db, uid, dict(entry, state=op))


def rule(uid, check, version):
    topic, text, counter, exercise = BOOK[check]
    return dict(id=uid, topic=topic, rule=text, counter=counter, exercise=exercise,
                verified='已独立复验并批准', version=version, check=check)


def registry(root, node=None, batch=None, action=None):
    folder = root / 'registry'
    folder.mkdir(mode=0o700, exist_ok=True)
    with locked(folder/'lock'):
        path = folder/'state.json'
        db = read(path, {'sources': {'primary': {}, 'secondary': {}}, 'version': 0, 'log': {}})
        if batch is not None:
            validate(batch)
            rows = dict(db['sources'][node])
            rows.update(batch['put'])
            for uid in batch['drop']:
                rows[uid] = None
            if digest({k: v for k, v in rows.items() if v}) != batch['inventory']:
                return {'resync': sorted(k for k, v in db['sources'][node].items() if v)}
            db['sources'][node] = rows
        available, conflicts = merge(db)
        for uid, events in db['log'].items():
            last = events[-1]
            if last['state'] in ('approve', 'rollback', 'propose', 'review') and not eligible(uid, last, available):
                record(db, uid, dict(last, state='invalid'))
        if action and action.cmd in ACTIONS:
            decide(db, available, action)
        rules = []
        expiry = int(time.time()) + TTL
        for uid, events in sorted(db['log'].items()):
            last = events[-1]
            if last['state'] in ('approve', 'rollback'):
                rules.append(rule(uid, last['check'], last['rev']))
                expiry = min(expiry, last['source']['expires'], last['second']['expires'])
        snapshot = dict(version=db['version'], expires=expiry, rules=rules)
        atomic(path, encode(db))
        cache(root, snapshot)
        if action and action.cmd == 'history':
            return db['log'].get(action.id, [])
        if action and action.cmd == 'list':
            return [dict(id=k, topic=available.get(k, {}).get('topic'), conflict=k in conflicts,
                         state=db['log'][k][-1]['state'] if k in db['log'] else 'candidate',
                         rev=len(db['log'].get(k, [])))
                    for k in sorted(set(available) | conflicts | set(db['log']))]
        return snapshot


def validate_snapshot(obj):
    require(set(obj) == {'version', 'expires', 'rules'} and isinstance(obj['rules'], list))
    require(type(obj['version']) is int and obj['version'] >= 0)
    require(type(obj['expires']) is int and time.time() < obj['expires'] <= time.time()+TTL+300)
    seen = set()
    for r in obj['rules']:
        uid = r['id']
        require(hex_id(uid) and uid not in seen and r['check'] in BOOK)
        require(type(r['version']) is int and 0 < r['version'] <= obj['version'])
        require(r == rule(uid, r['check'], r['version']))
        seen.add(uid)


def cache(root, snapshot):
    validate_snapshot(snapshot)
    target = root/'rules.meta.json'
    if target.is_file():
        try:
            old = read(target)
        except ValueError:
            old = {}
        if isinstance(old, dict) and type(old.get('version')) is int:
            require(snapshot['version'] >= old['version'])
    data = ''.join(encode(r)+'\n' for r in snapshot['rules'])
    atomic(root/'rules.jsonl', data)
    atomic(target, encode({'version': snapshot['version'], 'expires': snapshot['expires'],
                           'checksum': digest(snapshot)}))


def snapshot(root):
    try:
        meta = read(root/'rules.meta.json')
        checksum = meta.pop('checksum')
        meta['rules'] = [json.loads(s) for s in (root/'rules.jsonl').read_text().splitlines()]
        validate_snapshot(meta)
        require(checksum == digest(meta))
        return meta
    except Exception:
        raise ValueError('经验缓存缺失、损坏或过期') from None


def load_rules(root):
    return snapshot(root)['rules']


def remote(batch):
    validate(batch)
    import peer
    payload = {'summary':peer.get(ROOT,'secondary'),'batch':batch}
    reply = subprocess.run(SSH, input=encode(payload).encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=8, check=True)
    require(len(reply.stdout) <= LIMIT)
    data=json.loads(reply.stdout)
    peer.save(ROOT,'primary',data['summary'])
    return data['response']


def sync(root, conn, config):
    result = dict(status='isolated', pending=0, cache_valid=False, version=0, rules=0)
    node = config.get('node')
    if node not in ('primary', 'secondary'):
        return result
    try:
        with locked(root/'lessons.lock'):
            ack = root/'lessons.ack.json'
            out = root/'lessons.pending.json'
            try:
                known = read(ack, {})
                require(isinstance(known, dict) and all(map(hex_id, known)))
            except ValueError:
                known = {}
            rows = collect(conn)
            batch = dict(schema=1, inventory=digest(rows), drop=sorted(known.keys()-rows.keys()),
                         put={k: v for k, v in rows.items() if v != known.get(k)})
            result['pending'] = len(batch['put']) + len(batch['drop'])
            validate(batch)
            atomic(out, encode(batch))
            try:
                response = registry(root, node, batch) if node == 'primary' else remote(batch)
            except Exception:
                # An offline retraction must not leave a previously approved rule usable locally.
                if node == 'secondary' and (batch['drop'] or known.keys() & batch['put'].keys()):
                    (root/'rules.meta.json').unlink(missing_ok=True)
                raise
            if isinstance(response, dict) and 'resync' in response:
                ids = response['resync']
                require(isinstance(ids, list) and all(map(hex_id, ids)))
                atomic(ack, encode(dict.fromkeys(ids)))
                raise ValueError()
            if node == 'secondary':
                cache(root, response)
            atomic(ack, encode(rows))
            out.unlink(missing_ok=True)
            result.update(status='ok', pending=0)
    except subprocess.SubprocessError:
        result['status'] = 'offline'
    except Exception:
        result['status'] = 'error'
    try:
        snap = snapshot(root)
        result.update(cache_valid=True, version=snap['version'], rules=len(snap['rules']))
    except ValueError:
        pass
    return result


def cli():
    parser = argparse.ArgumentParser()
    ops = parser.add_subparsers(dest='cmd', required=True)
    for name in ('exchange', 'list', 'status', 'rules', 'history', 'lookup') + ACTIONS:
        p = ops.add_parser(name)
        if name in ACTIONS or name in ('history', 'lookup'):
            p.add_argument('id')
        if name == 'propose':
            p.add_argument('check', choices=BOOK)
            p.add_argument('author', choices=AGENTS)
        elif name == 'review':
            p.add_argument('reviewer', choices=AGENTS)
            p.add_argument('report')
        elif name in ACTIONS:
            p.add_argument('rev', type=int)
            if name == 'rollback':
                p.add_argument('target', type=int)
    args = parser.parse_args()
    node = read(ROOT/'config.json').get('node')
    if args.cmd == 'lookup':
        return dict(id=digest(['feedback', args.id]))
    if args.cmd == 'status':
        obj = snapshot(ROOT)
        return dict(node=node, version=obj['version'], expires=obj['expires'], rules=len(obj['rules']))
    if args.cmd == 'rules':
        return load_rules(ROOT)
    require(node == 'primary')
    if args.cmd == 'exchange':
        data = sys.stdin.buffer.read(LIMIT+1)
        require(len(data) <= LIMIT)
        request=json.loads(data)
        if set(request)=={'summary','batch'}:
            import peer
            validate(request['batch'])
            peer.save(ROOT,'secondary',request['summary'])
            return dict(summary=peer.get(ROOT,'primary'),response=registry(ROOT,'secondary',request['batch']))
        return registry(ROOT, 'secondary', request)
    return registry(ROOT, action=args)


if __name__ == '__main__':
    os.umask(0o077)
    try:
        print(encode(cli()))
    except Exception:
        sys.exit('经验处理失败，请核对节点、状态、版本、证据和缓存。')
