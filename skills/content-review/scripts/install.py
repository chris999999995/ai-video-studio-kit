#!/usr/bin/python3 -B
"""Install personal macOS LaunchAgent, retaining the ledger and scan horizon."""
import argparse, fcntl, json, os, plistlib, shutil, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path
os.umask(0o077)
home=Path.home()
root=home/'.local/share/content-review'
label='local.content-review'
domain='gui/'+str(os.getuid())
plist=home/'Library/LaunchAgents'/ (label+'.plist')
master=home/'.local/share/ai-video-studio-kit/skills/content-review'
script=master/'scripts/review.py'
target=root/'review.py'
link=Path(os.environ.get('CONTENT_REVIEW_BIN', str(home/'.local'/'bin'/'content-review')))
def launch(*args):
    return subprocess.run(['/bin/launchctl',*args],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode
def guard(value,err):
    if not value:sys.exit(err)
def replace(path,data=None,symlink=None):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as d:
        tmp=Path(d)/'new'
        if symlink is not None:tmp.symlink_to(symlink)
        else:tmp.write_bytes(data)
        os.replace(tmp,path)
def install(a):
    guard(sys.platform=='darwin' and Path(__file__).resolve()==master/'scripts/install.py','请从本人正式技能路径安装')
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    cfg=root/'config.json'
    db=root/'ledger.sqlite'
    guard(not root.is_symlink() and not cfg.is_symlink() and not db.is_symlink(),'本机运行路径异常')
    guard(not db.exists() or cfg.exists(),'账本已存在但配置丢失，禁止重置')
    with (root/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        config=json.loads(cfg.read_text()) if cfg.exists() else {'since':a.since if a.since is not None else time.time(),'projects':{}}
        guard(0<config['since']<=time.time()+3 and config.get('node',a.node)==a.node,'起点或设备角色冲突')
        config['node']=a.node
        for path in a.log:
            projects_dir=Path(os.environ.get('CONTENT_REVIEW_PROJECTS_DIR', str(home/'Documents'/'video-projects')))
            rel=path.resolve(strict=True).relative_to(projects_dir.resolve())
            guard(path.name=='feedback.jsonl' and path.is_file(),'任务日志错误')
            if rel.parts and rel.parts[0] in ('client-projects','业务项目'):
                guard(len(rel.parts)>=4,'任务日志错误')
                project=rel.parts[1]
                sub=str(Path(*rel.parts[2:]))
            else:
                guard(len(rel.parts)>=3 and rel.parts[0] not in ('client-projects','业务项目'),'任务日志错误')
                project=rel.parts[0]
                sub=str(Path(*rel.parts[1:]))
            logs=config.setdefault('logs',{}).setdefault(project,[])
            if sub not in logs:logs.append(sub)
            config['projects'].setdefault(project,[])
        if plist.exists():
            old=plistlib.loads(plist.read_bytes())
            guard(old['Label']==label and str(target) in old['ProgramArguments'],'同名服务冲突')
        if target.exists() and not target.is_symlink():
            guard(a.prior and (a.prior/'scripts/review.py').read_bytes()==target.read_bytes(),'旧程序与原件不一致')
        links={target:script,link:target,link.with_name('content-review-lessons'):script.with_name('lessons.py')}
        for rel in ('.codex/skills','.claude/skills','.gemini/config/skills'):
            if (home/rel).is_dir():links[home/rel/'content-review']=master
        before={}
        for dest,source in links.items():
            if dest.is_symlink():
                before[str(dest)]=os.readlink(dest)
                guard(dest.resolve()==source.resolve() or (a.prior and source==master and dest.resolve()==a.prior.resolve()),'同名链接冲突 '+str(dest))
            elif dest.exists():
                guard(dest==target,'同名文件冲突 '+str(dest))
        backup=root/'backups'/str(time.time_ns())
        backup.mkdir(parents=True,mode=0o700)
        (backup/'links.json').write_text(json.dumps(before,ensure_ascii=False))
        for path in (cfg,plist,target,root/'test_review.py',root/'rules.jsonl',root/'candidates.jsonl'):
            if path.is_file():shutil.copy2(path,backup/path.name)
        if db.exists():
            with sqlite3.connect(str(db)) as src, sqlite3.connect(str(backup/db.name)) as dst:src.backup(dst)
        replace(cfg,json.dumps(config,ensure_ascii=False).encode())
        for dest,source in links.items():
            if not dest.is_symlink() or dest.resolve()!=source.resolve():replace(dest,symlink=source)
        guard(os.access(link,os.X_OK) and os.access(link.with_name('content-review-lessons'),os.X_OK),'可执行位缺失')
        spec=dict(Label=label,ProgramArguments=['/usr/bin/python3','-B',str(target),'scan'],StartInterval=3600,
                  RunAtLoad=True,ProcessType='Background',StandardErrorPath=str(root/'error.log'))
        if not plist.exists() or plistlib.loads(plist.read_bytes())!=spec:
            replace(plist,plistlib.dumps(spec))
            launch('bootout',domain+'/'+label)
    if launch('print',domain+'/'+label):
        guard(not launch('bootstrap',domain,str(plist)),'服务注册失败')
    print('已安装',a.node,'3600s','since',config['since'],'backup',backup,flush=True)
    subprocess.run([sys.executable,'-B',str(target),'audit'],check=True)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('node',choices=['primary','secondary'])
    p.add_argument('--since',type=float,help='仅新安装有效')
    p.add_argument('--prior',type=Path,help='初版目录，核对后迁移旧链接')
    p.add_argument('--log',type=Path,action='append',default=[])
    install(p.parse_args())
