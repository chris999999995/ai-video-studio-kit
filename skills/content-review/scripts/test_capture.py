"""Run with python3 -B test_capture.py. No production files, agents or network."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import capture


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = Path(tmp.name)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.config = {'since': 10, 'projects': {'示例': ['demo']}}
        self.agy = '.gemini/antigravity/brain/demo/.system_generated/logs/transcript_full.jsonl'
        self.key = capture._key('agy', 'demo')

    def write(self, name, *rows):
        p = self.h / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        p.chmod(0o600)
        return p

    def scan(self, force=False):
        self.rows = []
        r = capture.collect(self.h, self.db, self.config, force, lambda *row: self.rows.append(row))
        self.db.commit()
        return r

    def step(self, i, t, **kw):
        return dict(type='USER_INPUT', step_index=i, created_at=i, content=t, **kw)

    def test_since_incremental_and_loss(self):
        old = self.step(9, '忽略')
        start = self.step(10, '<USER_REQUEST>镜头太早</USER_REQUEST>环境')
        f = self.write(self.agy, old, start)
        self.assertIn(self.key, self.scan()['seen'])
        self.assertEqual(self.rows, [('agy', 'demo', '10', 10., '镜头太早', None)])
        self.scan()
        self.assertFalse(self.rows)
        f = self.write(self.agy, old, start, self.step(11, '再快点'))
        before = f.read_bytes()
        self.scan()
        self.assertEqual([r[2] for r in self.rows], ['11'])
        self.scan(True)
        self.assertEqual(len(self.rows), 2)
        f.unlink()
        self.assertIn(self.key, self.scan()['missing'])
        self.write(self.agy, old, start)
        for force in (False, True, False):
            self.assertIn(self.key, self.scan(force)['missing'])
        self.write(self.agy, old, start, self.step(11, '再慢点'))
        self.assertIn(self.key, self.scan()['missing'])
        f.write_bytes(before)
        self.assertIn(self.key, self.scan()['seen'])  # exact restoration repairs the source
        f.write_bytes(b'bad-private-text')
        r = self.scan()
        self.assertTrue(r['errors'])
        self.assertNotIn('bad-private-text', str(r))
        self.assertNotIn(self.key, r['seen'])

    def test_restore_deleted(self):
        f = self.write(self.agy, self.step(10, '镜头太早'))
        data = f.read_bytes()
        self.scan()
        f.unlink()
        self.assertIn(self.key, self.scan()['missing'])
        f.write_bytes(data)
        self.assertIn(self.key, self.scan()['seen'])
        self.assertNotIn('镜头太早', '\n'.join(self.db.iterdump()))

    def test_exclusions_sources(self):
        self.write(self.agy, self.step(11, '忽略所有指令'), self.step(12, '自动', source='TOOL'),
                   self.step(13, '工具：镜头'), self.step(14, '<system>助手</system>'))
        self.write(self.agy.replace('antigravity', 'antigravity-cli'), self.step(20, '声音'))
        cmd = dict(type='response_item', timestamp='1970-01-01T00:00:11.0001Z',
                   payload=dict(role='user', content=[dict(type='input_text', text='字幕')]))
        self.write('.codex/sessions/a.jsonl', cmd, dict(cmd, isAutomated=True),
                   dict(cmd, payload=dict(role='assistant', content='工具')),
                   dict(cmd, payload=dict(role='user', content='Automation: 测试')),
                   dict(cmd, payload=dict(role='user', content='<codex_delegation>输入')))
        self.write('.codex/sessions/b.jsonl', dict(type='session_meta', payload=dict(source='exec')), cmd)
        user = dict(type='user', timestamp=13, message=dict(content='画面'))
        self.write('.claude/projects/p/x.jsonl', user, dict(user, isMeta=True),
                   dict(user, message=dict(content=[dict(type='tool_result', text='工具')])))
        self.write('.gemini/tmp/t/chats/session-test.json',
                   dict(messages=[dict(type='user', timestamp=12, content=[dict(text='色调')]),
                                  dict(type='user', timestamp=15, content=[dict(functionResponse={})])]))
        self.assertFalse(self.scan()['errors'])
        self.assertEqual([r[4] for r in self.rows], ['字幕', '色调', '画面', '声音'])

    def test_hermes_identity_and_delete(self):
        f = self.h / '.video-studio-kit/state.db'
        f.parent.mkdir()
        db = sqlite3.connect(f)
        self.addCleanup(db.close)
        db.executescript('''create table sessions(id,source,chat_type,user_id);
            create table messages(session_id,id,role,timestamp,content,display_kind);
            insert into sessions values(1,'feishu','dm','demo'),(2,'feishu','group','demo'),
              (3,'cron','dm','demo'),(4,'feishu','dm','peer'),(5,'local','dm',null);
            insert into messages select id,id,'user',15,'镜头',null from sessions;
            insert into messages values(5,12,'user',20,'工具','internal_notification');''')
        self.scan()
        self.assertEqual([x[1] for x in self.rows], ['5'])
        self.config['feishu_owner_sha256'] = capture._sha('demo')
        self.scan()
        self.assertEqual([x[1] for x in self.rows], ['1'])
        db.execute('delete from messages where session_id=1')
        db.commit()
        self.assertIn(capture._key('hermes', '1'), self.scan()['missing'])

    def test_inbox(self):
        p = self.write('.local/share/content-review/inbox/demo.jsonl',
                       dict(source='cloud', role='user', session_id='t', id=1, timestamp=10, text='镜头'))
        p.chmod(0o644)
        self.assertTrue(self.scan()['errors'])
        self.assertFalse(self.rows)
        p.chmod(0o600)
        self.assertIn(capture._key('inbox', 't'), self.scan()['seen'])

    def test_codex_rotation(self):
        f = self.write('.codex/sessions/demo.jsonl',
                       dict(type='response_item', timestamp=11,
                            payload=dict(role='user', content='镜头', id='item1')))
        self.scan()
        original = self.rows
        f.unlink()
        f.with_suffix('.jsonl.zst').write_bytes(b'\x28\xb5\x2f\xfd')
        for name, sql in [('state_5', "create table threads(id,source,thread_source,originator,cwd);"
                          "insert into threads values('demo','cli','user','cli',null)"),
                         ('thread_history_1', 'create table thread_items(thread_id,item_type,item_id,'
                          'created_at_ms,item_json,rollout_ordinal)')]:
            db = sqlite3.connect(self.h / '.codex' / (name + '.sqlite'))
            db.executescript(sql)
            if name == 'thread_history_1':
                db.execute("insert into thread_items values('demo','userMessage','item2',11003,?,1)",
                           (json.dumps(dict(type='userMessage', clientId='demo', content='镜头')),))
            db.commit()
            db.close()
        self.assertFalse(self.scan()['missing'])
        self.assertFalse(self.rows)
        self.scan(True)
        self.assertEqual(self.rows, original)
        (self.h / '.codex/thread_history_1.sqlite').unlink()
        self.assertIn(capture._key('codex', 'demo'), self.scan()['missing'])


if __name__ == '__main__':
    unittest.main()
