"""Exchange only opaque project and open-item fingerprints in the personal domain."""
import hashlib, json, time, re
import lessons
from decisions import need
def key(s):
    return hashlib.sha256(s.encode()).hexdigest()
def check(data):
    need(isinstance(data,dict) and {'stamp','projects'}<=set(data)<= {'stamp','projects','advisory'} and
         type(data['stamp']) in (int,float) and 0<=data['stamp']<=time.time()+60 and
         isinstance(data['projects'],dict),'对端格式无效')
    for field in ('projects','advisory'):
        bucket=data.get(field,{})
        need(isinstance(bucket,dict),'对端项目记录异常')
        for p,ids in bucket.items():
            need(isinstance(ids,list) and all(isinstance(x,str) and re.fullmatch('[0-9a-f]{64}',x)
                                        for x in [p]+ids),'对端项目记录异常')
    return data
def save(root,node,data):
    target=root/('open-'+node+'.json')
    check(data)
    if target.exists() and check(lessons.read(target))['stamp']>data['stamp']:
        raise ValueError('对端版本倒退')
    lessons.atomic(target,lessons.encode(data))
def get(root,node):
    return check(lessons.read(root/('open-'+node+'.json'),{'stamp':0,'projects':{}}))
def refresh(root,c,node,problems):
    entries={}
    advisory={}
    for project,uid in c.execute("""select project,id from items where status='待核' and project!='待归属' and coalesce(level,'advisory')='veto'
        union select hints.project,id from hints join items using(id) where status='待核' and items.project='待归属' and coalesce(items.level,'advisory')='veto' """):
        entries.setdefault(key(project),[]).append(key(uid))
    for project,uid in c.execute("""select project,id from items where status='待核' and project!='待归属' and coalesce(level,'advisory')!='veto'
        union select hints.project,id from hints join items using(id) where status='待核' and items.project='待归属' and coalesce(items.level,'advisory')!='veto' """):
        advisory.setdefault(key(project),[]).append(key(uid))
    for p in problems:entries.setdefault(key(p),[]).append(key('unreadable'))
    save(root,node,{'stamp':time.time(),'projects':entries,'advisory':advisory})
def pending(root,node,project,ids):
    peer=get(root,'secondary' if node=='primary' else 'primary')
    need(-60<=time.time()-peer['stamp']<=7500,'另一机巡检摘要缺失或超两小时，待联网复核')
    return set(peer['projects'].get(key(project),[]))

def live(root,node):
    import os, subprocess
    name=os.environ.get('CONTENT_REVIEW_PEER_HOST', 'primary' if node=='secondary' else 'secondary')
    try:
        result=subprocess.run(['/usr/bin/ssh','-o','BatchMode=yes','-o','ConnectTimeout=6',
                               name,'content-review peer-status'],
                              stdin=subprocess.DEVNULL,capture_output=True,timeout=60,check=True)
        need(len(result.stdout)<=lessons.LIMIT,'对端摘要过大')
        data=check(json.loads(result.stdout))
        need(abs(time.time()-data['stamp'])<90,'需当次摘要')
        save(root,name,data)
        return 'online'
    except Exception:
        return 'offline_skipped'
