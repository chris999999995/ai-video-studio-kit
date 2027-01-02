#!/usr/bin/python3 -B
import sys,os,json,re,time,sqlite3,hashlib,fcntl,datetime,tempfile,shutil
from pathlib import Path
os.umask(0o077)
sys.path.insert(0,str(Path(__file__).resolve().parent))
import capture,decisions,lessons,peer
from decisions import need

H=Path.home()
R=H/'.local/share/content-review'
BASE=Path(os.environ.get('CONTENT_REVIEW_PROJECTS_DIR', str(H/'Documents'/'video-projects')))
CONTAINERS={'client-projects','业务项目'}
SYSTEM_EXCLUDED={'ops-system','系统运维'}
FOREVER=3650*86400
KINDS=('agy','agy-cli','codex','claude','gemini','hermes')
SENSITIVE=re.compile(
    r'(?i)(?:password|passwd|密钥|密码|口令|验证码|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|cookie)\s*[:=：]?\s*\S+'
    r'|bearer\s+\S+'
    r'|sk-[A-Za-z0-9_-]{12,}'
    r'|pvk_[A-Za-z0-9_-]{12,}'
    r'|(?<!\d)1[3-9]\d{9}(?!\d)'
    r'|(?<!\d)\d{17}[\dXx](?!\d)'
    r'|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')

def sha(b):return hashlib.sha256(b).hexdigest()
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def stamp(s):return float(s) if isinstance(s,(float,int)) else datetime.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def dump(x):return json.dumps(x,ensure_ascii=False,sort_keys=True)
def atomic(path,s):
 fd,tmp=tempfile.mkstemp(dir=path.parent)
 with os.fdopen(fd,'w') as f:f.write(s);f.flush();os.fsync(f.fileno())
 os.replace(tmp,path)
def valid(x):
 need(isinstance(x,str) and re.fullmatch(r'[\w-]{1,48}',x),'名称不合法')
 return x
def clean(t):
 t=re.sub(r'@\[[^\]]*\]|https?://\S+|/Users/\S+','〔附件〕',str(t))
 t=SENSITIVE.sub('〔敏感已脱敏〕',t)
 return ' '.join(t.split())[:220]
def body(t):
 if isinstance(t,list):t='\n'.join(x.get('text','') for x in t if isinstance(x,dict) and x.get('type') in ('input_text','text'))
 if not isinstance(t,str):return ''
 if '<USER_REQUEST>' in t:t=t.split('<USER_REQUEST>',1)[1].split('</USER_REQUEST>')[0]
 if '## My request:' in t:t=t.rsplit('## My request:',1)[1]
 if t.lstrip().startswith(('<environment_context>','# AGENTS.md','Side conversation boundary','<system','<turn_aborted','<local-command')):return ''
 return t.strip()
def _is_empty_dir(p):
 try:return p.is_dir() and not p.is_symlink() and not any(p.iterdir())
 except OSError:return False
def project_root(project):
 valid(project)
 top=BASE/project
 for container in sorted(CONTAINERS):
  biz=BASE/container/project
  try:
   if biz.is_dir() and not biz.is_symlink() and (not top.exists() or _is_empty_dir(top)):return biz
  except PermissionError:pass
 return top
def resolve_project_path(root_path):
 root=Path(root_path).resolve(strict=True)
 rel=root.relative_to(BASE.resolve())
 need(len(rel.parts)>=1 and root.is_dir() and '90-历史归档' not in rel.parts and not any(x.startswith('反馈巡检-') for x in rel.parts),'登记路径错误')
 if rel.parts[0] in CONTAINERS:
  need(len(rel.parts)>=2,'登记路径错误')
  project=valid(rel.parts[1])
 else:
  project=valid(rel.parts[0])
 need(project not in ({'待归属'}|CONTAINERS),'登记路径错误')
 return root,project

topics=[('表演时序','微笑|假笑|转头|表情|情绪|视线|尴尬|眼神'),('剪辑声音','音频|气口|字幕|口型|口播|配音|节奏|音效|切点|卡点|快门|定格|语速'),('商业核对','价卡|报价|价格|品牌|费用'),('质感构图','光线|机位|背景|道具|影调|色温|(?<!架)构图|美颜|质感|遮挡'),('创意策划','创意|审美|参考片|脚本|文案|剧情')]
domain=re.compile('镜头|分镜|片子|样片|成片|视频|画面|剪辑|导演|片头|片尾|剧本|拍摄|第.{1,3}秒|'+'|'.join(x[1] for x in topics))

def init():
 global c,conf
 conf=json.loads((R/'config.json').read_text())
 c=sqlite3.connect(str(R/'ledger.sqlite'),timeout=15)
 c.row_factory=sqlite3.Row
 c.executescript('''
 CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY,project TEXT,origin TEXT,ts REAL,note TEXT,topic TEXT,status TEXT DEFAULT '待核',reason TEXT,evidence TEXT,checksum TEXT,level TEXT DEFAULT 'advisory');
 CREATE TABLE IF NOT EXISTS trail(ts REAL,id TEXT,action TEXT,detail TEXT);
 CREATE TABLE IF NOT EXISTS binding(origin TEXT PRIMARY KEY,project TEXT);
 CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY,mtime INTEGER,size INTEGER);
 CREATE TABLE IF NOT EXISTS signed(project TEXT PRIMARY KEY,version TEXT,sha TEXT);
 CREATE TABLE IF NOT EXISTS signed_v2(project TEXT,version TEXT,sha TEXT,PRIMARY KEY(project,version));
 CREATE TABLE IF NOT EXISTS proof(id TEXT PRIMARY KEY,version TEXT,sha TEXT,verified REAL,expires REAL,artifact TEXT,asset TEXT);
 CREATE TABLE IF NOT EXISTS proof_v2(id TEXT,version TEXT,sha TEXT,verified REAL,expires REAL,artifact TEXT,asset TEXT,approval TEXT,PRIMARY KEY(id,version));
 CREATE TABLE IF NOT EXISTS paths(project TEXT,path TEXT UNIQUE);
 CREATE TABLE IF NOT EXISTS receipts(project TEXT,path TEXT PRIMARY KEY,snapshot TEXT,artifact TEXT,approval TEXT,state TEXT,at REAL);
 CREATE TABLE IF NOT EXISTS repairs(id TEXT,stamp REAL,kind TEXT);
 CREATE TABLE IF NOT EXISTS hints(id TEXT,project TEXT,unique(id,project));
 CREATE TABLE IF NOT EXISTS tracks(origin TEXT,project TEXT,ts REAL,unique(origin,project));
 CREATE TABLE IF NOT EXISTS anomalies(ts REAL,kind TEXT);
 CREATE TABLE IF NOT EXISTS manual(path TEXT,line TEXT,record TEXT,unique(path,line));
 CREATE TABLE IF NOT EXISTS lessons(id TEXT PRIMARY KEY,topic TEXT,rule TEXT,counter TEXT,exercise TEXT,verified TEXT);
 ''')
 cols={r[1] for r in c.execute('pragma table_info(items)')}
 if 'level' not in cols:
  c.execute("ALTER TABLE items ADD COLUMN level TEXT DEFAULT 'advisory'")
 p2_cols={r[1] for r in c.execute('pragma table_info(proof_v2)')}
 if 'approval' not in p2_cols:
  c.execute("ALTER TABLE proof_v2 ADD COLUMN approval TEXT")
 c.execute('INSERT OR IGNORE INTO signed_v2(project,version,sha) SELECT project,version,sha FROM signed')
 c.execute('INSERT OR IGNORE INTO proof_v2(id,version,sha,verified,expires,artifact,asset,approval) SELECT p.id,p.version,p.sha,p.verified,p.expires,p.artifact,p.asset,i.evidence FROM proof p LEFT JOIN items i ON p.id=i.id')
 c.commit()

NEG=re.compile(r'反馈巡检|独立巡检|经验管理|GitHub|git (?:push|commit|pull)|架构图|本地仓库|技能同步|权限管理|内容能力底座|账本|登录项|技能分发|定时巡检|自动巡检|多Agent治理|<codex_delegation>|^【.*派工|^请用独立上下文|^独立新会话|ai-video-studio-kit|CLAUDE\.md|AGENTS\.md|收回权限|独立建仓库|上传github|给我派工词',re.I)
NEG_OVERRIDE=re.compile(r'第.{1,3}镜|镜头|画面|片尾|片头|配音|口型|价卡|字幕|口播|转场|台词|旁白|影调|分镜|转头|表情|快门|切点')
SHORT=re.compile(r'改|不|别|换|行|好|太|快|慢|一点|多|少|再|提前|延后|秒|撤|保留|可以|对|错|还|就这|第一|第二|重来|还是|过了|加|删|降低|看|早|晚|调')
FOLLOWUP=re.compile(r'再.{0,6}(?:早|晚|快|慢|亮|暗|短|长|点|秒)|改回|恢复原|不要这版|不要这个|换掉|换回|重剪|重拍|提前|延后|太假|太快|太慢|太早|太晚|别笑|更正[,， ：:]|上一版|这一镜|原来那版|就这版')
VISUAL=re.compile('配音|口播|音画|音轨|声画|气口|运镜|转场|音效|旁白|片尾|片头|调色|视频|分镜|镜头|画面|口型|实拍|素材|审片|广告|剪辑|转头|字幕|台词|样片|成片|录音|片子|快门')

def known():
 global accessible
 accessible=True
 explicit=set(conf['projects'])
 explicit.update(r[0] for r in c.execute('select project from binding union select project from paths'))
 n=set(explicit)
 n.update(r[0] for r in c.execute('select project from items'))
 cache=R/'project-index.json'
 try:
  if BASE.is_dir():
   directories=set()
   for x in BASE.iterdir():
    if not x.is_dir() or x.is_symlink() or not re.fullmatch(r'[\w-]{2,48}',x.name):continue
    if x.name in CONTAINERS:
     for sub in x.iterdir():
      if sub.is_dir() and not sub.is_symlink() and re.fullmatch(r'[\w-]{2,48}',sub.name) and sub.name not in ('待归属','90-历史归档'):
       directories.add(sub.name)
    elif x.name not in SYSTEM_EXCLUDED or x.name in explicit:
     directories.add(x.name)
   ordered=sorted(directories)
   write_if_changed(cache,dump({'names':ordered}))
   n.update(ordered)
  elif node in ('secondary','primary'):accessible=False
 except PermissionError:accessible=False
 if not accessible and cache.is_file():n.update(decisions.load(cache)['names'])
 return (n-{'待归属'}-CONTAINERS)-(SYSTEM_EXCLUDED-explicit)

def local_index(project,rows):
 local=R/'projects'/valid(project)/'feedback.jsonl'
 local.parent.mkdir(mode=0o700,exist_ok=True,parents=True)
 write_if_changed(local,''.join(dump(projection(r,True))+'\n' for r in rows))

def flush_queue(errors):
 # Keep the current difference, not a stream of duplicate hourly tasks.
 state=R/'mirror-state.json'
 old=decisions.load(state) if state.exists() else {}
 latest={}
 for uid,project,status in c.execute("select id,project,status from items where project!='待归属'"):
  latest.setdefault(project,{})[uid]=status
 deferred={}
 for project in set(old)|set(latest):
  if accessible and project not in errors:
   old[project]=latest.get(project,{})
  elif old.get(project,{})!=latest.get(project,{}):
   deferred[project]=latest.get(project,{})
 write_if_changed(state,dump(old))
 write_if_changed(R/'mirror-pending.json',dump(deferred))
 return len(deferred)

def follow(kind,sid,ident,ts,t,cwd):
 t=body(t)
 if not t or ts<conf['since'] or len(t)>30000:return
 if NEG.search(t) and not NEG_OVERRIDE.search(t):return
 key=kind+'-'+sha(sid.encode())[:12]
 uid=sha(dump([kind,sid,ident,t]).encode())[:20]
 prev=c.execute('select project from items where id=?',(uid,)).fetchone()
 if prev and prev[0]!='待归属':return
 matches={x for x in names if x in t}
 roots=set()
 if cwd:
  cwds=str(cwd)
  for x in names:
   for cand in (project_root(x),BASE/x):
    cs=str(cand)
    if cwds==cs or cwds.startswith(cs+'/'):roots.add(x);break
 bound={x for x,y in conf['projects'].items() if sid in y}
 bound.update(x[0] for x in c.execute('select project from binding where origin=?',(key,)))
 active={x[0] for x in c.execute('select project from tracks where origin=? and ts between ? and ? order by ts desc limit 1',(key,ts-86400,ts))}
 context=bound or active or roots
 focus=matches or context
 if len(focus)>1 and '内容生产' in focus:focus=focus-{'内容生产'}
 has_domain=bool(domain.search(t))
 has_visual=bool(VISUAL.search(t))
 if not has_domain and not has_visual:
  if not (len(t)<120 and FOLLOWUP.search(t)):return
  recent_same=bool(c.execute("select 1 from items where origin like ? and ts between ? and ? limit 1",(key+'#%',ts-1800,ts)).fetchone())
  recent_cross=bool(c.execute("select 1 from items where project!='待归属' and ts between ? and ? limit 1",(ts-1200,ts)).fetchone())
  if not (bound or recent_same or recent_cross):return
  if not focus:
   focus={x[0] for x in c.execute("select distinct project from tracks where ts between ? and ?",(ts-1200,ts))}
  if not focus:return
 else:
  if not focus and has_visual:
   focus={x[0] for x in c.execute("select distinct project from tracks where ts between ? and ?",(ts-1200,ts))}
  if focus and not (bound or active or has_visual or (matches and has_domain and SHORT.search(t)) or focus.intersection(registered)):return
  if not focus and not has_visual:return
 project=next(iter(focus)) if len(focus)==1 and (matches or context) else '待归属'
 if project!='待归属':
  c.execute("insert into tracks values(?,?,?) on conflict(origin,project) do update set ts=max(ts,excluded.ts)",(key,project,ts))
 note=clean(t) if project!='待归属' else '〔按来源核对〕'
 topic=next((a for a,r in topics if re.search(r,t)),'项目判断')
 loc=key+'#'+(str(ident) if kind.startswith('agy') and str(ident).isdigit() else sha(str(ident).encode())[:10])
 if c.execute("insert or ignore into items(id,project,origin,ts,note,topic,level) values(?,?,?,?,?,?,'advisory')",(uid,project,loc,ts,note,topic)).rowcount:
  trail(uid,'捕获',loc)
 elif project!='待归属':
  c.execute("update items set project=?,note=? where id=? and project='待归属' and status='待核'",(project,note,uid))
 for x in focus:c.execute('insert or ignore into hints values(?,?)',(uid,x))

def trail(uid,action,info):
 c.execute('insert into trail values(?,?,?,?)',(time.time(),uid,action,info))
def write_if_changed(path,text):
 need(not path.is_symlink(),'路径冲突')
 if not path.is_file() or path.read_text()!=text:atomic(path,text)

def project_log(project,writer):
 return project_root(project)/'01-派工交付'/('反馈巡检-'+valid(writer))/'feedback.jsonl'
def projection(r,private=False):
 lvl=(r['level'] if 'level' in r.keys() and r['level'] else 'advisory')
 return dict(version='巡检',shot='待定位',source=r['origin'],observation=r['note'] if private else r['topic'],
             change=(r['reason'] or '待处理') if private else r['status'],scope=r['project'],
             check=r['checksum'] if private and r['checksum'] else '按本机回执复核',
             outcome={'待核':'待试','已验证':'技术验证','排除':'撤回','已阅':'已核对'}[r['status']],
             review_state=r['status'],level=lvl,feedback_id=r['id'],node=node)
def readlog(path):
 if not path.exists():return []
 need(not path.is_symlink() and path.is_file(),'项目反馈文件异常')
 with path.open() as f:
  fcntl.flock(f,fcntl.LOCK_SH)
  return [json.loads(l) for l in f if l.strip()]

def reference_mode(x,r,project):
 src=str(x.get('source','')).strip()
 if x.get('feedback_id')==r['id'] or src==r['origin']:return 'exact'
 orig_key,_,orig_step=r['origin'].partition('#')
 if re.fullmatch(r'(?:agy-cli|agy|codex|claude|gemini|hermes|inbox)-[0-9a-f]{12}',src) and orig_key==src:
  return 'session'
 match=re.fullmatch(r'agy (App|CLI) ([0-9a-f-]{8,36})\s*/\s*([0-9、,， ]+)',src,re.I)
 if match:
  prefix='agy-' if match[1].lower()=='app' else 'agy-cli-'
  steps=set(re.findall('[0-9]+',match[3]))
  if orig_step in steps:
   matches=[sid for sid in conf['projects'].get(project,[]) if sid.startswith(match[2])]
   if len(matches)==1 and orig_key==prefix+sha(matches[0].encode())[:12]:return 'exact'
   if re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',match[2],re.I):
    for cand in (match[2],match[2].lower()):
     if orig_key==prefix+sha(cand.encode())[:12]:return 'exact'
  return None
 um=re.fullmatch(r'(?:(agy-cli|agy|codex|claude|gemini|hermes)[:\-]|session-)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:#([^\s#]+))?',src,re.I)
 if um:
  kinds=(um[1].lower(),) if um[1] else KINDS
  sids={um[2],um[2].lower()}
  if src.lower().startswith('session-'):sids.add(src.partition('#')[0])
  step=um[3]
  for k in kinds:
   for sid in sids:
    if orig_key==k+'-'+sha(sid.encode())[:12]:
     if step is None:return 'session'
     if orig_step==step or orig_step==sha(step.encode())[:10]:return 'exact'
 return None

def reference(x,r,project):
 return bool(reference_mode(x,r,project))

def _veto_superseded(entries,idx):
 x=entries[idx]
 if x.get('outcome')!='否决':return False
 fid=x.get('feedback_id')
 src=x.get('source')
 for later in entries[idx+1:]:
  out=later.get('outcome')
  if not out or out=='否决':continue
  if fid and (later.get('feedback_id')==fid or later.get('supersedes')==fid or later.get('replaces')==fid):return True
  if src and later.get('source')==src and out in ('更正','已更正','撤回','已撤回','通过','已修复','技术验证','保留'):return True
 return False

def reconcile(project,rows,stats):
 if not accessible:
  local_index(project,rows)
  stats['seen'].extend(r['origin'].split('#')[0] for r in rows if r['origin'].endswith('#manual'))
  return 0,0
 own=project_log(project,node)
 root=project_root(project)
 paths={Path(r[0]) for r in c.execute('select path from paths where project=?',(project,))}
 paths.update(root/x for x in conf.get('logs',{}).get(project,[]))
 recorded=set()
 for p in paths:
  need(root.resolve() in p.resolve().parents and p.name=='feedback.jsonl','项目索引越界')
  prev_lines={x[0] for x in c.execute('select line from manual where path=?',(str(p),))}
  if not p.exists():
   if prev_lines:raise ValueError('反馈文件缺失')
   continue
  entries=readlog(p)
  lines=set()
  for idx,x in enumerate(entries):
   need(isinstance(x,dict),'反馈非对象')
   line=sha(dump(x).encode())
   lines.add(line)
   fresh=c.execute('insert or ignore into manual values(?,?,?)',(str(p),line,str(x.get('feedback_id',''))[:30])).rowcount
   modes={r['id']:reference_mode(x,r,project) for r in rows}
   hits={rid for rid,m in modes.items() if m}
   exact_hits={rid for rid,m in modes.items() if m=='exact'}
   recorded.update(hits)
   is_veto=(x.get('outcome')=='否决') and not _veto_superseded(entries,idx)
   if exact_hits and is_veto and p.stat().st_mtime>=conf['since']:
    for hid in exact_hits:
     cur=c.execute('select status,level from items where id=?',(hid,)).fetchone()
     if cur and (cur['level'] or 'advisory')!='veto':
      if cur['status']=='已阅':
       c.execute("update items set level='veto',status='待核' where id=?",(hid,))
      else:
       c.execute("update items set level='veto' where id=?",(hid,))
      trail(hid,'手记否决升级',p.name)
   uid=sha((project+'|'+line).encode())[:20]
   origin='log'+uid
   # Historic task logs are read as baselines. A newly logged disposition is never proof.
   note_txt=clean(str(x.get('outcome',''))+' '+str(x.get('observation',''))+' '+str(x.get('change','')))
   topic_txt=next((a for a,pattern in topics if re.search(pattern,note_txt)),'项目判断')
   lvl='veto' if is_veto else 'advisory'
   if not exact_hits and (not hits or is_veto) and fresh and p.stat().st_mtime>=conf['since'] and x.get('outcome') and x.get('source'):
    if c.execute('insert or ignore into items(id,project,origin,ts,note,topic,level) values(?,?,?,?,?,?,?)',
         (uid,project,origin+'#manual',p.stat().st_mtime,note_txt,topic_txt,lvl)).rowcount:trail(uid,'手记待核',origin)
   elif not exact_hits and c.execute('select 1 from items where id=?',(uid,)).fetchone():
    c.execute("update items set level=?,note=case when note='〔可能敏感，按来源核对〕' then ? else note end,topic=case when note='〔可能敏感，按来源核对〕' then ? else topic end where id=?",(lvl,note_txt,topic_txt,uid))
   stats['seen'].append(origin)
   if c.execute('select 1 from items where id=?',(uid,)).fetchone():recorded.add(uid)
  for old_line in prev_lines-lines:
   c.execute('delete from manual where path=? and line=?',(str(p),old_line))
   old_uid=sha((project+'|'+old_line).encode())[:20]
   old_item=c.execute('select id,status,origin from items where id=?',(old_uid,)).fetchone()
   if old_item and old_item['origin'].endswith('#manual'):
    if old_item['status']=='待核':
     c.execute("update items set status='排除',reason=? where id=?",('原手记行已订正替换',old_uid))
     trail(old_uid,'手记订正归档',p.name)
    else:
     trail(old_uid,'手记行变更',p.name)
 rows=c.execute('select * from items where project=? order by ts,id',(project,)).fetchall()
 local_index(project,rows)
 if project=='待归属':return 0,0
 if not rows and not own.exists():return 0,0
 need(root.is_dir() and not root.is_symlink() and root.resolve() in own.resolve().parents,'项目目录未就绪')
 own.parent.mkdir(parents=True,exist_ok=True)
 old=readlog(own)
 need(all(isinstance(x,dict) and x.get('node')==node and x.get('feedback_id') for x in old),'未知项目记录，保留原件')
 prev={x['feedback_id']:x for x in old}
 new=[]
 repaired=0
 for r in rows:
  row=projection(r)
  row['recorded_elsewhere']=r['id'] in recorded
  if row!=prev.get(r['id']):
   if r['id'] not in prev and not row['recorded_elsewhere']:
    repaired+=1
    c.execute('insert into repairs values(?,?,?)',(r['id'],time.time(),'补记'))
   elif r['id'] in prev:trail(r['id'],'项目对账','更新巡检状态')
  new.append(row)
 for uid in prev.keys()-{r['id'] for r in rows}:
  need(c.execute('select 1 from items where id=?',(uid,)).fetchone(),'巡检账本与项目不一致')
 write_if_changed(own,''.join(dump(x)+'\n' for x in new))
 return repaired,len(recorded)

def active_rules():
 return lessons.load_rules(R) if conf.get('node') else []

def peer_pending(project,ids,allow_offline=False):
 peerfile=project_log(project,'primary' if node=='secondary' else 'secondary')
 if node not in ('secondary','primary'):return []
 remote=[]
 try:
  remote=list(peer.pending(R,node,project,ids))
 except ValueError:
  if not allow_offline:raise
 if not accessible:return remote
 return remote+[x['feedback_id'] for x in readlog(peerfile) if x.get('review_state')=='待核' and x.get('level')=='veto']

def proof_valid(q,r):
 if not q:return False
 try:
  art=Path(q['artifact'])
  ev=q['approval'] if 'approval' in q.keys() and q['approval'] else r['evidence']
  if not ev:return False
  f=Path(ev)
  data=decisions.load(f)
  if not (q['expires']>time.time() and q['sha']==digest(f) and
          q['version']==data['version'] and q['asset']==data['sha256']==digest(art)):
   return False
  if data.get('measurements'):
   return digest(f.parent/data['measurements'])==data['measurements_sha256']
  return True
 except (OSError,ValueError,KeyError,TypeError):return False

def evidence_check(r,version=None):
 if version is not None:
  q=c.execute('select * from proof_v2 where id=? and version=?',(r['id'],version)).fetchone()
  return proof_valid(q,r)
 q=c.execute('select * from proof_v2 where id=? and sha=?',(r['id'],r['checksum'])).fetchone()
 if q:return proof_valid(q,r)
 q=c.execute('select * from proof where id=?',(r['id'],)).fetchone()
 if not q:return False
 return proof_valid(q,r)

def scan(force=False,sync=False):
 global names,registered
 names=known()
 registered={r[0] for r in c.execute('select project from paths')}
 stats=capture.collect(H,c,conf,force,follow)
 errors=list(stats['errors'])
 if not accessible:
  stats['gaps'].append('文稿不可读，本机继续巡检，手记和项目索引待下次前台对账')
  c.execute('insert into anomalies values(?,?)',(time.time(),'文稿对账延后'))
 project_errors={};fixed=already=0
 for r in c.execute("select * from items where status='已验证'").fetchall():
  has_proof=c.execute('select 1 from proof_v2 where id=?',(r['id'],)).fetchone() or c.execute('select 1 from proof where id=?',(r['id'],)).fetchone()
  if not evidence_check(r) and has_proof:
   c.execute("update items set status='待核' where id=?",(r['id'],))
   c.execute('delete from proof_v2 where id=? and sha=?',(r['id'],r['checksum']))
   c.execute('delete from proof where id=? and sha=?',(r['id'],r['checksum']))
   c.execute('delete from signed_v2 where project=? and sha=?',(r['project'],r['checksum']))
   c.execute('delete from signed where project=? and sha=?',(r['project'],r['checksum']))
   trail(r['id'],'重开','证据过期、损坏或已变')
 for p in sorted({(x[0],) for x in c.execute("select distinct project from items union select project from paths union select '待归属'")}|{(x,) for x in conf.get('logs',{})}):
  if p[0] in CONTAINERS:continue
  try:
   rows=c.execute('select * from items where project=? order by ts,id',(p[0],)).fetchall()
   f,a=reconcile(p[0],rows,stats)
   fixed+=f;already+=a
  except Exception as ex:project_errors[p[0]]=str(ex) if type(ex)==ValueError else type(ex).__name__
 for r in c.execute("select * from items where status='已验证'").fetchall():
  has_proof=c.execute('select 1 from proof_v2 where id=?',(r['id'],)).fetchone() or c.execute('select 1 from proof where id=?',(r['id'],)).fetchone()
  if has_proof and (r['origin'].partition('#')[0] not in stats['seen'] or r['project'] in project_errors):
   c.execute("update items set status='待核' where id=?",(r['id'],))
   c.execute('delete from proof_v2 where id=?',(r['id'],))
   c.execute('delete from proof where id=?',(r['id'],))
   trail(r['id'],'重开','项目异常或来源丢失')
   if r['project'] not in project_errors:reconcile(r['project'],c.execute('select * from items where project=?',(r['project'],)).fetchall(),stats)
 queued=flush_queue(project_errors)
 c.commit()
 try:
  if sync:
   if node in ('secondary','primary'):
    failed=set(project_errors)
    for rr in c.execute("select project,origin from items where status!='排除' and coalesce(level,'advisory')='veto'"):
     if rr['origin'].split('#')[0] not in stats['seen']:failed.add(rr['project'])
    peer.refresh(R,c,node,failed)
   state=lessons.sync(R,c,conf)
   atomic(R/'last-sync.json',dump(state))
  else:state=decisions.load(R/'last-sync.json') if (R/'last-sync.json').exists() else {'status':'unknown'}
 except Exception as ex:state={'status':'error','type':type(ex).__name__}
 if conf.get("node") and state.get('status')!='ok':
  c.execute('insert into anomalies values(?,?)',(time.time(),'经验同步待重试'))
 for er in errors+list(project_errors.values())+(['来源缺失'] if stats['missing'] else []):c.execute('insert into anomalies values(?,?)',(time.time(),str(er)[:100]))
 for rr in c.execute("select * from receipts where state in ('有效','待前台核对')").fetchall():
  try:
   path=Path(rr['path'])
   snap=json.loads(rr['snapshot'])
   need(dump(decisions.load(path))==rr['snapshot'],'回执变化')
   if rr['artifact']:need(digest(Path(rr['artifact']))==snap['sha256'],'交件变化')
   need(digest(Path(rr['approval']))==snap['proof'],'复核原件变化')
   need(not project_errors.get(rr['project']),'项目异常')
   need(c.execute('select 1 from signed_v2 where project=? and version=? and sha=?',(rr['project'],snap['version'],snap['proof'])).fetchone(),'尚未签署本版')
   all_rows=c.execute("select * from items where project=? and status!='排除' order by id",(rr['project'],)).fetchall()
   by_id={r['id']:r for r in all_rows}
   snap_ids=snap.get('ids',[])
   need(all(uid in by_id for uid in snap_ids),'回执覆盖项缺失')
   target_rows=[by_id[uid] for uid in snap_ids]
   for r in target_rows:
    need(r['status']=='已验证' and evidence_check(r,snap['version']),'回执关联项证据失效')
    need(r['origin'].partition('#')[0] in stats['seen'] and r['origin'].partition('#')[0] not in stats['missing'],'来源丢失')
   rules=[]
   if 'measurements' in snap:
    rules=active_rules()
    need(snap.get('rules',{})=={x['id']:x['version'] for x in rules},'经验版本已变')
   decisions.validate(Path(rr['approval']),rr['project'],Path(rr['artifact']),snap['version'],target_rows,rules,all_rows=all_rows,check_fresh=False)
   c.execute("update receipts set state=? where path=?",('有效' if accessible else '待前台核对',rr['path']))
  except PermissionError:
   c.execute("update receipts set state='待前台核对' where path=?",(rr['path'],))
  except (OSError,ValueError,KeyError,TypeError):
   c.execute("update receipts set state='需重验' where path=?",(rr['path'],))
   trail(sha(rr['path'].encode())[:15],'回执失效','重新核验')
 c.commit()
 cutoff=time.time()-7*86400
 summary={'近七日捕获':c.execute('select count(*) from items where ts>=?',(cutoff,)).fetchone()[0],
          '近七日补记或重建':c.execute('select count(*) from repairs where stamp>=?',(cutoff,)).fetchone()[0],
          '本周事件':dict(c.execute('select action,count(*) from trail where ts>=? group by action',(cutoff,))),
          '近七日异常':dict(c.execute('select kind,count(*) from anomalies where ts>=? group by kind',(cutoff,))),
          '累计按状态':dict(c.execute('select status,count(*) from items group by status')),
          '回执':dict(c.execute('select state,count(*) from receipts group by state')),
          '经验':state}
 atomic(R/'weekly.json',dump(summary)+'\n')
 report={'项目目录可读':accessible,'排队项目':queued,'最近巡检':time.strftime('%Y-%m-%d %H:%M:%S %z'),'来源文件数或Hermes消息数':stats['stats'],
         '异常':errors,'覆盖缺口':stats['gaps'],'丢失会话':stats['missing'],'项目异常':project_errors,
         '手记行数':c.execute('select count(*) from manual').fetchone()[0],'经验':state,'已有关联':already,'补记或重建':fixed,'回执':summary['回执'],
         '未处理':dict(c.execute("select project,count(*) from items where status='待核' group by project")),
         '未处理否决':dict(c.execute("select project,count(*) from items where status='待核' and coalesce(level,'advisory')='veto' group by project")),
         '待阅提醒':dict(c.execute("select project,count(*) from items where status='待核' and coalesce(level,'advisory')!='veto' group by project"))}
 atomic(R/'health.json',dump(report)+'\n')
 return report,stats

def review(project,version,src,p,health,stats,verify=False,allow_offline=False):
 need(project not in ({'待归属'}|CONTAINERS) and project in names,'未知项目')
 need(not health['项目异常'].get(project),'反馈文件异常')
 rules=[]
 if node in ('primary','secondary'):
  if health['经验'].get('status')=='ok':
   need(health['经验'].get('cache_valid'),'经验库离线或过期，请重试')
   rules=active_rules()
  elif health['经验'].get('status')=='offline':
   if health['经验'].get('cache_valid'):rules=active_rules()
   else:
    rf=R/'rules.jsonl'
    need(not rf.exists() or not rf.read_text().strip(),'经验库离线或过期，请重试')
  else:
   need(False,'经验库离线或过期，请重试')
 data=decisions.load(p)
 full_mode=bool(data.get('measurements')) or bool(rules)
 all_rows=c.execute("select * from items where project=? and status!='排除' order by id",(project,)).fetchall()
 by_id={r['id']:r for r in all_rows}
 if full_mode:
  need(not c.execute("select 1 from hints join items using(id) where hints.project=? and items.project='待归属' and items.status='待核'",(project,)).fetchone(),'相关短评待归属')
  rows=[r for r in all_rows if r['status']!='已阅']
 else:
  need(not c.execute("select 1 from hints join items using(id) where hints.project=? and items.project='待归属' and items.status='待核' and coalesce(items.level,'advisory')='veto'",(project,)).fetchone(),'相关否决短评待归属')
  if verify:
   unresolved_vetos=[r for r in all_rows if r['status']=='待核' and (r['level'] or 'advisory')=='veto']
   explicit_ids=set(data.get('items',{}).keys()) if isinstance(data.get('items'),dict) else set()
   need(explicit_ids<=set(by_id),'复核清单含未知反馈')
   target_ids={r['id'] for r in unresolved_vetos}|explicit_ids
   rows=[by_id[uid] for uid in sorted(target_ids)]
  else:
   need(not any(r['status']=='待核' and (r['level'] or 'advisory')=='veto' for r in all_rows),'仍有未核销否决项')
   explicit_ids=set(data.get('items',{}).keys()) if isinstance(data.get('items'),dict) else set()
   need(explicit_ids<=set(by_id),'复核清单含未知反馈')
   rows=[by_id[uid] for uid in sorted(explicit_ids)]
 ids=[r['id'] for r in rows]
 if not verify:need(not peer_pending(project,ids,allow_offline=allow_offline),'另一机仍有待核否决记录')
 origins={r['origin'].split('#')[0] for r in rows}
 origins.update(x[0] for x in c.execute('select origin from binding where project=?',(project,)))
 origins.update(x[0] for x in c.execute('select origin from tracks where project=?',(project,)))
 if full_mode or origins:
  need(origins and origins<=set(stats['seen']) and not origins.intersection(stats['missing']),'项目来源丢失、不可读或未捕获')
 for err in stats['errors']:
  tag=err.split(':')[0]
  need(tag not in origins and not any(x.startswith(tag+'-') for x in origins),'项目来源异常')
 if not verify:
  if data.get('project')==project and data.get('version') and data.get('version')!=version:
   need(False,'项目或版本不符')
  p_sha=digest(p)
  need(c.execute('select 1 from signed_v2 where project=? and version=? and sha=?',(project,version,p_sha)).fetchone(),'未复核、尚未签署本版或证据变化')
  need(all(r['status']=='已验证' and evidence_check(r,version) and c.execute('select 1 from proof_v2 where id=? and version=? and sha=?',(r['id'],version,p_sha)).fetchone() for r in rows),'未复核、旧版或证据变化')
 snap=decisions.validate(p,project,src,version,rows,rules,all_rows=all_rows,check_fresh=verify)
 if verify:
  exp_sec=FOREVER
  if isinstance(data.get('expires_in'),(int,float)) and 0<data['expires_in']<FOREVER:
   exp_sec=float(data['expires_in'])
  c.execute('insert or replace into signed_v2 values(?,?,?)',(project,version,snap['proof']))
  c.execute('insert or replace into signed values(?,?,?)',(project,version,snap['proof']))
  reason_txt='已核对逐条处置与实测' if full_mode else '轻管家已核销否决项'
  for r in rows:
   c.execute("update items set status='已验证',reason=?,evidence=?,checksum=? where id=?",(reason_txt,str(p),snap['proof'],r['id']))
   c.execute('insert or replace into proof_v2 values(?,?,?,?,?,?,?,?)',(r['id'],version,snap['proof'],snap['reviewed'],snap['reviewed']+exp_sec,str(src),snap['sha256'],str(p)))
   c.execute('insert or replace into proof values(?,?,?,?,?,?,?)',(r['id'],version,snap['proof'],snap['reviewed'],snap['reviewed']+exp_sec,str(src),snap['sha256']))
   trail(r['id'],'逐项复核' if full_mode else '轻管家核销',version)
  c.commit()
 return snap

def deliver(mode,project,version,src,approval,dest,health,stats,standalone=False):
 need(accessible,'项目目录不可读，须前台对账')
 peer_check='local'
 if node in ('secondary','primary') and mode!='verify':
  peer_check=peer.live(R,node)
 allow_offline=(peer_check=='offline_skipped')
 p=Path(approval).resolve(strict=True)
 src=Path(src).resolve(strict=True)
 need(not src.name=='receipt.json','文件名冲突')
 snap=review(project,version,src,p,health,stats,mode=='verify',allow_offline=allow_offline)
 for var,field in [('CONTENT_REVIEW_EXPECTED_SHA256','sha256'),('CONTENT_REVIEW_EXPECTED_PROOF','proof')]:
  need(os.environ.get(var,snap[field])==snap[field],'技术检查后输入变化')
 if mode=='verify':
  scan(sync=True)
  return
 if mode=='gate':return
 tech_gate=None
 if src.suffix.lower()=='.mp4':
  if standalone:
   tech_gate='standalone'
  else:
   need(all(os.environ.get(key) for key in ('CONTENT_REVIEW_EXPECTED_SHA256','CONTENT_REVIEW_EXPECTED_PROOF')),'MP4 请从技术检查入口交付')
   tech_gate='qc_gate'
 target=Path(dest).absolute()
 need(not target.exists() and not target.is_symlink() and target.parent.is_dir(),'目标已存在或父目录无效')
 temp=Path(tempfile.mkdtemp(dir=target.parent))
 try:
  if mode=='release':
   shutil.copy2(src,temp/src.name)
   need(digest(temp/src.name)==snap['sha256'],'副本不符')
  health,stats=scan(True,True)
  need(accessible,'交付时项目目录不可读')
  if node in ('secondary','primary'):peer_check=peer.live(R,node)
  allow_offline=(peer_check=='offline_skipped')
  need(review(project,version,src,p,health,stats,allow_offline=allow_offline)==snap,'交付时状态变化')
  snap.update(project=project,mode=mode,at=time.time(),scope='仅反馈核对，另核技术、事实和发布授权',node=node,peer_check=peer_check)
  if tech_gate:snap['technical_gate']=tech_gate
  atomic(temp/'receipt.json',dump(snap)+'\n')
  need(not target.exists(),'目标冲突')
  temp.rename(target)
  c.execute('insert into receipts values(?,?,?,?,?,?,?)',(project,str(target/'receipt.json'),dump(snap),str(target/src.name) if mode=='release' else str(src),str(p),'有效',time.time()))
  c.commit()
 finally:
  if temp.exists():shutil.rmtree(temp)

def parse_record_note(a):
 is_veto=False
 note_source='desk'
 pos=[]
 i=0
 while i<len(a):
  tok=a[i]
  if tok=='--veto':
   is_veto=True;i+=1
  elif tok=='--source':
   need(i+1<len(a),'缺少 --source 参数')
   note_source=a[i+1];i+=2
  elif tok.startswith('--source='):
   note_source=tok.split('=',1)[1];i+=1
  else:
   pos.append(tok);i+=1
 need(len(pos)==2,'用法：record-note 项目 意见内容 [--veto] [--source 来源]')
 return pos[0],pos[1],is_veto,note_source

def main(args):
 global node,names
 init()
 node=conf.get('node','local')
 op,*a=args
 if op=='peer-status':
  need(node in ('primary','secondary'),'未配置对端')
  h,st=scan(True)
  need(accessible,'无法核对手记')
  problems=set(h['项目异常'])
  for r in c.execute("select project,origin from items where status!='排除' and coalesce(level,'advisory')='veto'"):
   if r['origin'].partition('#')[0] not in st['seen']:problems.add(r['project'])
  peer.refresh(R,c,node,problems)
  print(dump(peer.get(R,node)))
  return
 if op=='bind':
  project,kind,sid=a
  valid(project)
  need(project not in ({'待归属'}|CONTAINERS),'项目名称不可为容器目录')
  need(kind in ('agy','agy-cli','codex','claude','gemini','hermes','inbox'),'来源无效')
  origin=kind+'-'+sha(sid.encode())[:12]
  old=c.execute('select project from binding where origin=?',(origin,)).fetchone()
  need(not old or old[0]==project,'该对话已绑定其他项目')
  c.execute('insert or ignore into binding values(?,?)',(origin,project));c.commit()
 if op=='register':
  root,project=resolve_project_path(a[0])
  c.execute('insert or ignore into paths values(?,?)',(project,str(root/'feedback.jsonl')))
  sid=os.environ.get('CODEX_THREAD_ID','')
  if node in ('primary','secondary') and re.fullmatch('[0-9a-f-]{36}',sid):
   key='codex-'+sha(sid.encode())[:12]
   if not c.execute('select 1 from binding where origin=?',(key,)).fetchone():
    c.execute('insert into tracks values(?,?,?) on conflict(origin,project) do update set ts=excluded.ts',(key,project,time.time()))
  c.commit()
 if op=='record-note':
  names=known()
  project,raw_text,is_veto,note_source=parse_record_note(a)
  valid(project)
  need(project not in ({'待归属'}|CONTAINERS) and project in names,'未知项目，请先建项目目录或登记')
  text=capture._text(raw_text,'inbox')
  need(bool(text),'意见内容无效或含禁止标记')
  ts=round(max(time.time(),float(conf['since'])),6)
  ident=f'note-{time.time_ns()}'
  sid='manual-notes'
  inbox_src=note_source if note_source in ('cloud','feishu','desk') else ('feishu' if '飞书' in note_source else ('cloud' if '云' in note_source else 'desk'))
  inbox_dir=R/'inbox'
  inbox_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
  inbox_file=inbox_dir/'manual-notes.jsonl'
  need(not inbox_file.is_symlink(),'收件箱路径异常')
  level='veto' if is_veto else 'advisory'
  entry=dict(source=inbox_src,role='user',session_id=sid,id=ident,timestamp=ts,text=text,project=project,level=level,note_source=clean(note_source))
  with inbox_file.open('a',encoding='utf-8') as f:
   f.write(dump(entry)+'\n');f.flush();os.fsync(f.fileno())
  os.chmod(inbox_file,0o600)
  key='inbox-'+sha(sid.encode())[:12]
  loc=key+'#'+sha(ident.encode())[:10]
  uid=sha(dump(['inbox',sid,ident,text]).encode())[:20]
  note=clean(text)
  topic=next((a_t for a_t,r_t in topics if re.search(r_t,text)),'项目判断')
  c.execute('insert or ignore into items(id,project,origin,ts,note,topic,status,level) values(?,?,?,?,?,?,?,?)',(uid,project,loc,ts,note,topic,'待核',level))
  trail(uid,'手工补记(否决)' if is_veto else '手工补记',clean(note_source) or loc)
  c.commit()
  scan(True,True)
  print(dump(dict(id=uid,project=project,origin=loc,level=level,status='待核')))
  return
 h,st=scan(op in ('release','bind','audit','gate','verify','close','register'),op in ('scan','audit','gate','verify','release','close','register'))
 if op in ('scan','audit','bind','register','preview'):
  if op=='register':
   print(dump(dict(project=project,access=accessible,problem=h['项目异常'].get(project),log=str(project_log(project,node)),
                   pending=h['未处理'].get(project,0),pending_veto=h['未处理否决'].get(project,0),pending_advisory=h['待阅提醒'].get(project,0),
                   rules=str(R/'rules.jsonl'),approved=(active_rules() if h['经验'].get('cache_valid') else []),sync=h['经验'].get('status'),gaps=h['覆盖缺口'],status='仅预览')))
  elif op=='preview':print(dump({'范围':'仅供预览，不得交付','状态':h}))
  else:print(dump(h))
  return int(op in ('scan','audit') and bool(h['异常'] or h['项目异常']))
 if op=='receipts':
  print(dump([dict(x) for x in c.execute('select project,path,state,at from receipts') if not a or x['project']==a[0]]))
  return
 if op=='pending':
  for r in c.execute("select id,project,origin,topic,coalesce(level,'advisory') as level from items where status='待核' order by ts"):
   if not a or a[0]==r['project']:print(dump(dict(r)))
  return
 if op=='veto':
  need(len(a)==2,'用法：veto 编号 理由')
  uid=a[0];reason=clean(a[1])
  r=c.execute('select * from items where id=?',(uid,)).fetchone()
  need(r and len(reason)>=2 and '敏感' not in reason,'需给出脱敏否决理由')
  c.execute("update items set level='veto',status='待核',reason=?,evidence=null,checksum=null where id=?",(reason,uid))
  c.execute('delete from proof where id=?',(uid,))
  c.execute('delete from proof_v2 where id=?',(uid,))
  trail(uid,'升级否决',reason)
  c.commit();scan(sync=True)
  print(dump(dict(id=uid,project=r['project'],level='veto',status='待核')))
  return
 if op=='ack':
  if len(a)==3 and a[0]=='--project':
   project=valid(a[1]);reason=clean(a[2])
   need(len(reason)>=8 and '敏感' not in reason,'需给出不少于8字脱敏核阅说明')
   need(project in names,'未知项目')
   targets=c.execute("select id from items where project=? and status='待核' and coalesce(level,'advisory')!='veto'",(project,)).fetchall()
   ids=[r['id'] for r in targets]
   for uid in ids:
    c.execute("update items set status='已阅',reason=? where id=?",(reason,uid))
    trail(uid,'已阅',reason)
   c.commit();scan(sync=True)
   print(dump(dict(project=project,acked=len(ids),ids=ids)))
   return
  need(len(a)==2,'用法：ack 编号 核阅说明 或 ack --project 项目 核阅说明')
  uid=a[0];reason=clean(a[1])
  r=c.execute('select * from items where id=?',(uid,)).fetchone()
  need(r and len(reason)>=8 and '敏感' not in reason,'需给出不少于8字脱敏核阅说明')
  need((r['level'] or 'advisory')!='veto','否决项不可直接标已阅，须走复核核销')
  need(r['status']=='待核','该条非待核状态')
  c.execute("update items set status='已阅',reason=? where id=?",(reason,uid))
  trail(uid,'已阅',reason)
  c.commit();scan(sync=True)
  print(dump(dict(id=uid,project=r['project'],status='已阅')))
  return
 if op in ('assign','exclude','reopen'):
  uid=a[0];reason=clean(a[1])
  r=c.execute('select * from items where id=?',(uid,)).fetchone()
  need(r and len(reason)>=8 and '敏感' not in reason,'需给出具体脱敏理由')
  project=valid(a[2]) if op=='assign' else r['project']
  if op=='assign':need(project not in CONTAINERS and project in names,'先登记项目')
  if op=='exclude':need(len(a)==3 and a[2]==r['origin'] and r['status']=='待核','排除须逐项核对来源')
  c.execute('update items set status=?,project=?,reason=?,evidence=null,checksum=null where id=?',('排除' if op=='exclude' else '待核',project,reason,uid))
  c.execute('delete from proof where id=?',(uid,))
  c.execute('delete from proof_v2 where id=?',(uid,))
  trail(uid,op,reason)
  c.commit();scan(sync=True)
  return
 if op in ('gate','release','close','verify'):
  standalone='--standalone' in a
  a=[x for x in a if x!='--standalone']
  need(len(a)==(5 if op in ('release','close') else 4),'须指定 项目 版本 成品 复核单 [新目录]')
  deliver(op,valid(a[0]),a[1],a[2],a[3],a[4] if len(a)>4 else None,h,st,standalone=standalone)
  print(op+' 反馈核对通过')
  return
 raise ValueError('未知操作，按 content-review 技能执行')

if __name__=='__main__':
 with (R/'lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX | (fcntl.LOCK_NB if sys.argv[1:]==['peer-status'] else 0))
  try:sys.exit(main(sys.argv[1:]) or 0)
  except Exception as e:
   why=str(e) if type(e)==ValueError and len(str(e))<64 and not re.search('[A-Za-z0-9/_-]{16,}',str(e)) else type(e).__name__
   print('反馈核对中止 '+why,file=sys.stderr)
   sys.exit(2)
