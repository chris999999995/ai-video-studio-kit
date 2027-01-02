"""Offline tests. Two disposable homes, real primary CLI, no live SSH or operator data."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import lessons as lib


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = {}
        self.conn = {}
        for node in ['primary', 'secondary']:
            root = Path(temp.name)/node/'.local/share/content-review'
            root.mkdir(parents=True)
            self.root[node] = root
            (root/'config.json').write_text(json.dumps({'node': node}))
            db = sqlite3.connect(':memory:')
            db.row_factory = sqlite3.Row
            self.conn[node] = db
            self.addCleanup(db.close)
            db.executescript("""
              create table items(id primary key,project,topic,note,status,evidence,checksum);
              create table proof(id primary key,version,sha,verified,expires,artifact,asset);
            """)
        self.now = int(time.time())
        self.report = self.root['primary']/'review.json'
        self.messages = []
        self.fake = mock.patch.object(lib, 'remote', self.wire)
        self.fake.start()
        self.addCleanup(self.fake.stop)

    def add(self, node, uid, project, raw=None, topic='表演时序'):
        f = self.root[node]/uid
        m = self.root[node]/(uid+'.measurements')
        artifact = self.root[node]/(uid+'.artifact')
        artifact.write_text(raw or uid)
        data = dict(project=project, version='local version', sha256=lib.decisions.digest(artifact))
        m.write_text(json.dumps(dict(data, passed=True, observations={uid:dict(check='reaction')},
                                    checks=dict(reaction=self.values(uid)))))
        f.write_text(json.dumps(dict(data, decision='通过', items={uid:dict(decision='已核对')},
                                     measurements=m.name, measurements_sha256=lib.decisions.digest(m))))
        checksum = hashlib.sha256(f.read_bytes()).hexdigest()
        db = self.conn[node]
        db.execute('insert or replace into items values(?,?,?,?,?,?,?)',
                   (uid, project, topic, 'PRIVATE NOTE', '已验证', str(f), checksum))
        db.execute('insert or replace into proof values(?,?,?,?,?,?,?)',
                   (uid, 'local version', checksum, self.now-10, self.now+36000, str(artifact), data['sha256']))
        return lib.digest(['feedback', uid])

    def run_cli(self, *argv, batch=None, fail=False, node='primary'):
        r = subprocess.run([sys.executable, '-B', str(Path(lib.__file__).resolve()), *map(str, argv)],
                           input=json.dumps(batch), capture_output=True, text=True,
                           env={**os.environ, 'HOME': str(self.root[node].parents[2])})
        self.assertEqual(r.returncode != 0, fail, (argv[0], r.returncode))
        if not fail:
            return json.loads(r.stdout)

    def wire(self, batch):
        self.messages.append(batch)
        return self.run_cli('exchange', batch=batch)

    def sync(self, node='secondary', state='ok'):
        result = lib.sync(self.root[node], self.conn[node], {'node': node})
        self.assertEqual(result['status'], state)
        return result

    def values(self, uid):
        return dict(trigger=2 if uid=='first' else 1, notice=3, action=4, smile=5, shutter=6)

    def start(self):
        uid = self.add('secondary', 'first', 'PRIVATE ONE')
        other = self.add('primary', 'second', 'PRIVATE TWO')
        self.sync('primary')
        self.sync()
        self.report.write_text(json.dumps(dict(other=other, failed=dict(self.values('first'), smile=1),
                                               corrected=self.values('first'), replay=self.values('second'))))
        return uid

    def approve(self, uid, rev):
        self.run_cli('propose', uid, 'reaction', 'codex')
        self.run_cli('review', uid, 'hermes', self.report)
        self.run_cli('approve', uid, rev+2)

    def test_distribution_and_revisions(self):
        uid = self.start()
        self.assertEqual(self.run_cli('lookup', 'first', node='secondary')['id'], uid)
        self.run_cli('approve', uid, 0, fail=True)
        self.run_cli('propose', uid, 'reaction', 'codex')
        self.run_cli('review', uid, 'codex', self.report, fail=True)
        self.run_cli('approve', uid, 1, fail=True)
        self.run_cli('reject', uid, 1)
        self.assertEqual(self.sync()['rules'], 0)
        self.approve(uid, 2)
        self.assertEqual(self.sync()['rules'], 1)
        self.assertEqual(self.run_cli('rules'), self.run_cli('rules', node='secondary'))
        self.run_cli('revoke', uid, 2, fail=True)
        self.run_cli('revoke', uid, 5)
        self.assertEqual(self.sync()['rules'], 0)
        self.run_cli('rollback', uid, 6, 1, fail=True)
        self.run_cli('rollback', uid, 6, 5)
        self.assertEqual(self.sync()['rules'], 1)
        self.assertEqual(self.run_cli('history', uid)[-1]['rev'], 7)
        self.assertEqual(self.run_cli('rules', node='secondary')[0]['version'], 7)
        (self.root['secondary']/'first').write_text('changed')
        self.assertEqual(self.sync()['rules'], 0)
        self.run_cli('rollback', uid, 8, 5, fail=True)

    def test_invalid_or_self_report(self):
        uid = self.start()
        self.run_cli('propose', uid, 'reaction', 'agy')
        report = json.loads(self.report.read_text())
        same = self.add('secondary', 'third', 'PRIVATE ONE')
        self.sync()
        for change in [dict(other=same), dict(result='通过'), dict(failed=[]),
                       dict(failed=report['corrected']), dict(replay=report['failed'])]:
            self.report.write_text(json.dumps(dict(report, **change)))
            self.run_cli('review', uid, 'claude', self.report, fail=True)
        self.assertEqual(self.run_cli('rules'), [])

    def test_dedup_conflict_withdrawal(self):
        uid = self.start()
        self.add('primary', 'first', 'PRIVATE ONE')
        self.sync('primary')
        self.assertEqual(len(self.run_cli('list')), 2)
        self.approve(uid, 0)
        self.add('primary', 'first', 'PRIVATE ONE', 'incompatible evidence')
        self.assertEqual(self.sync('primary')['rules'], 0)
        self.assertTrue(any(x['conflict'] for x in self.run_cli('list')))
        self.assertEqual(self.run_cli('history', uid)[-1]['state'], 'invalid')
        self.conn['secondary'].execute("update items set status='排除'")
        self.sync()
        self.assertEqual(self.messages[-1]['drop'], [uid])

    def test_offline_and_cache(self):
        self.add('secondary', 'first', 'PRIVATE')
        with mock.patch.object(lib, 'remote', side_effect=subprocess.TimeoutExpired('ssh', 8)):
            self.assertEqual(self.sync(state='offline')['pending'], 1)
            self.assertTrue((self.root['secondary']/'lessons.pending.json').exists())
            self.assertTrue(self.sync('primary')['cache_valid'])
        self.assertTrue(self.sync()['cache_valid'])
        self.assertIn('put', self.messages[-1])
        self.assertEqual(len(self.messages[-1]['put']), 1)
        self.assertEqual(self.sync()['pending'], 0)
        self.assertFalse(self.messages[-1]['put'])
        self.assertFalse((self.root['secondary']/'lessons.pending.json').exists())
        with mock.patch.object(lib, 'remote', side_effect=subprocess.CalledProcessError(1, 'ssh')):
            self.assertTrue(self.sync(state='offline')['cache_valid'])
            (self.root['secondary']/'rules.jsonl').write_text('{}\n')
            self.assertFalse(self.sync(state='offline')['cache_valid'])
        self.assertTrue(self.sync()['cache_valid'])
        with mock.patch.object(lib.time, 'time', return_value=self.now+lib.TTL+20):
            self.assertRaises(ValueError, lib.load_rules, self.root['secondary'])

    def test_privacy_and_isolation(self):
        self.add('secondary', 'first', 'PRIVATE ONE')
        self.add('secondary', 'unknown', '待归属')
        self.add('secondary', 'skip', 'PRIVATE', topic='PRIVATE')
        self.add('secondary', 'stale', 'PRIVATE')
        self.conn['secondary'].execute("update proof set expires=0 where id='stale'")
        self.assertEqual(lib.sync(self.root['secondary'], None, {})['status'], 'isolated')
        self.assertEqual(len(self.messages), 0)
        self.sync()
        batch = self.messages[0]
        self.assertEqual(len(batch['put']), 1)
        for banned in ['PRIVATE', 'first', str(self.root['secondary']), 'local version']:
            self.assertNotIn(banned, lib.encode(batch))
        self.run_cli('exchange', node='secondary', batch=batch, fail=True)
        self.run_cli('exchange', batch=dict(batch, note='forbidden'), fail=True)
        next(iter(batch['put'].values()))['extra'] = 'forbidden'
        self.run_cli('exchange', batch=batch, fail=True)

    def test_changed_artifact_offline(self):
        uid = self.start()
        self.approve(uid, 0)
        self.assertEqual(self.sync()['rules'], 1)
        (self.root['secondary']/'first.artifact').write_text('modified')
        with mock.patch.object(lib, 'remote', side_effect=subprocess.TimeoutExpired('ssh', 8)):
            self.assertFalse(self.sync(state='offline')['cache_valid'])
        self.assertEqual(self.sync()['rules'], 0)
        self.assertEqual(self.run_cli('history', uid)[-1]['state'], 'invalid')

    def test_machine_checks(self):
        a, b = 'a'*64, 'b'*64
        for code, bad, good in [
            ('price', dict(approved=5, card=5, speech=5, subtitle=5, hidden=7), {'hidden': 5}),
            ('speech', dict(offset_ms=[0,101], intact=True), {'offset_ms':[0,100]}),
            ('continuity', dict(left=[a,b],right=[a,a]), {'left':[a,a]}),
            ('reveal', dict(compare=10,mark=8,reveal=20), {'mark':10}),
            ('reaction', dict(self.values('first'), smile=3), {'smile':5})]:
            self.assertFalse(lib.counterexample(code, dict(bad, **good)))
            self.assertTrue(lib.counterexample(code, bad))


if __name__ == '__main__':
    unittest.main(verbosity=2)
