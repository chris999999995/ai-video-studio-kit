"""Mac 本机入口。工程与画面留在下载目录，改稿台离线可用。"""
import json, os, subprocess, sys, time
from pathlib import Path
from factory import ROOT,BASE,prepare,save,validate,render
from 定音 import master

def editor(project, data):
    layout=(ROOT/'镜头.html').read_text().split('</body>')[0]
    panel=(ROOT/'改稿.in.html').read_text()
    js=json.dumps(data,ensure_ascii=False).replace('<','\\u003c')
    out=project.with_name('改稿台.html')
    out.write_text(layout+panel.replace('__PROJECT__',js))
    return out

def main():
    args=[a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        choice=subprocess.run(['osascript','-e','POSIX path of (choose file with prompt "选择单人口播视频，或选之前保存的改稿 JSON")'],text=True,capture_output=True)
        if choice.returncode:return
        args=[choice.stdout.strip()]
    path=Path(args[0]).expanduser().resolve()
    if path.suffix.lower()=='.json':
        d=json.loads(path.read_text())
        validate(d)
        if path.name in ('project.json','这一版.json'):
            project=path
        else:
            dest=BASE/'改稿'/path.stem
            dest.mkdir(parents=True,exist_ok=True)
            project=dest/'project.json'
            save(project,d)
    else:
        project=prepare(path)
        d=json.loads(project.read_text())
        validate(d)
    page=editor(project,d)
    print('改稿台',page,flush=True)
    if '--edit' in sys.argv:
        if '--quiet' not in sys.argv:subprocess.run(['open',str(page)])
        return
    version=project.parent/time.strftime('%Y%m%d-%H%M%S')
    version.mkdir()
    save(version/'这一版.json',d)
    movie=render(d,version)
    try:
        master(version,version/'审片.mp4')
        movie=version/'审片.mp4'
    except (OSError,ValueError,subprocess.SubprocessError):
        print('定音未完成，已保留初剪。')
    print('成片',movie,flush=True)
    if '--quiet' not in sys.argv:subprocess.run(['open','-R',str(movie)])

if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except (ValueError,KeyError,TypeError,FileNotFoundError,subprocess.SubprocessError) as e:
        print('本次未完成。',str(e) if type(e)==ValueError else '请核对素材位置、脚本和本机运行环境。')
        sys.exit(1)
