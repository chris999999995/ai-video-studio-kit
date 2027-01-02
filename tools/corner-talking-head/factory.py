"""Local speech-first editor. Edit project.json and re-run to reuse unchanged scenes."""
import base64,hashlib,json,os,re,shutil,statistics,subprocess as sp,sys,tempfile,time
from pathlib import Path
import imageio_ffmpeg
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'capeng' if (ROOT.parent/'capeng').is_dir() else ROOT.parent/'capability-engine'))
from capeng.plugins.video.subtitles import build_cues,write_srt
from capeng.adapters.asr import MlxWhisperASR
from capeng.plugins.l2.cache import Cache,digest
FF=imageio_ffmpeg.get_ffmpeg_exe()
FPS=25
BASE=Path.home()/'Downloads/口播工厂'
CACHE=Path.home()/'Library/Caches/JunfengStudio'
os.environ['PATH']=str(Path(FF).parent)+':'+os.environ['PATH']
os.environ['HF_HUB_OFFLINE']='1'

def save(path,data):
    with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False) as tmp:
        json.dump(data,tmp,ensure_ascii=False,indent=2)
    Path(tmp.name).replace(path)

def ff(*args):
    sp.run([FF,'-nostdin','-hide_banner','-v','error','-y',*map(str,args)],check=True)

def probe(path):
    duration=None
    info=sp.run([FF,'-hide_banner','-i',str(path)],capture_output=True,text=True).stderr
    m=re.search(r'Duration: (\d+):(\d+):([\d.]+)',info)
    if m:duration=int(m[1])*3600+int(m[2])*60+float(m[3])
    if not duration or 'Video:' not in info or 'Audio:' not in info:
        raise ValueError('请使用带原声的完整视频。')
    return duration

def locate(path,duration):
    swift=ROOT/'脸部定位.swift'
    exe=CACHE/('face-'+digest(swift)[:12])
    CACHE.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        if not exe.exists():
            tool=Path(tmp)/'face'
            sp.run(['swiftc',str(swift),'-o',str(tool)],check=True)
            shutil.move(tool,exe)
        ff('-i',path,'-vf',f'fps=8/{duration},scale=384:-2','-frames:v',8,Path(tmp)/'%02d.jpg')
        imgs=sorted(Path(tmp).glob('*.jpg'))
        out=sp.check_output([str(exe),*map(str,imgs)],text=True)
        rows=[list(map(float,l.split('\t')[1:])) for l in out.splitlines()]
        if len(rows)<max(1,len(imgs)*.5) or any(r[0]!=1 for r in rows):
            raise ValueError('未稳定检测到单人正脸。请换用单人居中的原片。')
        with Image.open(imgs[0]) as im:w,h=im.size
        _,x,y,fw,fh=map(statistics.median,zip(*rows))
        size=min(w,h,max(fw*w,fh*h)*1.89)
        if any(abs(r[1]-x)*w+0.5*r[3]*w>size*.5 or abs(r[2]-y)*h+0.5*r[4]*h>size*.5 for r in rows):
            raise ValueError('人物移动超出圆窗，请先分段。')
        return [round(x,5),round(y,5),round(size/min(w,h),5)]

def transcript(path,work):
    data=work/'听写.json'
    if data.exists():return json.loads(data.read_text())
    with tempfile.TemporaryDirectory() as temp:
        wav=Path(temp)/'voice.wav'
        ff('-i',path,'-vn','-ac',1,'-ar',16000,wav)
        model=MlxWhisperASR('mlx-community/whisper-small-mlx')
        result=model.transcribe(wav,language='zh')
        save(data,result)
        return result

def prepare(path):
    sha=digest(path)
    folder=BASE/(path.stem[:36]+'-'+sha[:9])
    folder.mkdir(exist_ok=True,parents=True)
    project=folder/'project.json'
    if project.exists():
        existing=json.loads(project.read_text())
        if existing.get('sha')!=sha:raise ValueError('素材与原工程冲突。')
        if existing.get('source')!=str(path):save(project,dict(existing,source=str(path)))
        return project
    duration=probe(path)
    face=locate(path,duration)
    print('单人定位完成，正在本地听写。',flush=True)
    data=transcript(path,folder)
    cues=build_cues(data,dict(max_chars=13,max_seconds=3.1),'zh')
    if not cues:raise ValueError('没有识别到中文口播。')
    segments=[]
    for c in cues:
        label=''.join(w['w'] for w in c['words']).strip()
        if not label:continue
        start,end=round(c['start'],2),round(c['end'],2)
        if segments and start<segments[-1][1]:start=segments[-1][1]
        if end>start:segments.append([start,end,label])
    if not segments:raise ValueError('转写时间不可用。')
    groups=[[]]
    for c in segments:
        group=groups[-1]
        if group and (c[0]-group[0][0]>=3.6 or len(group)>=3):groups.append([])
        groups[-1].append(c)
    scenes=[]
    for i,g in enumerate(groups):
        # Keep natural order. Never make up a product claim, a quote or a before/after pair.
        kind=['hook','plain','notes'][i%3] if len(g)==3 else ['hook','plain'][i%2]
        scenes.append(dict(start=0 if not i else round(g[0][0]*FPS)/FPS,kind=kind,
            tag='口播手记',title=g[0][2][:13],lines=[c[2] for c in g[1:]] or [g[0][2]]))
    save(project,dict(source=str(path),sha=sha,face=face,clips=[[0,round(duration*FPS)/FPS]],tail=0,
                      captions=segments,scenes=scenes))
    return project

def validate(data):
    src=Path(data['source'])
    if digest(src)!=data['sha']:raise ValueError('素材已变化，请从新素材开新版本。')
    dur=probe(src)
    clips=data['clips']
    if not clips or any(not 0<=a<b<=dur+.025 or round((b-a)*FPS)<1 for a,b in clips):
        raise ValueError('剪辑范围超出素材。')
    if any(abs(t*FPS-round(t*FPS))>.001 for pair in clips for t in pair):
        raise ValueError('剪辑点请对齐 0.04 秒。')
    speech=sum(round((b-a)*FPS) for a,b in clips)
    total=speech+round(data.get('tail',0)*FPS)
    scenes=data['scenes']
    starts=[round(s['start']*FPS) for s in scenes]+[total]
    if not scenes or starts[0]!=0 or any(x>=y for x,y in zip(starts,starts[1:])) or total<speech:
        raise ValueError('镜头从零开始，依次递增，且不能超长。')
    for scene in scenes:
        if scene['kind'] not in ['hook','plain','notes','compare','globe','lock','wrap','words']:raise ValueError('未知镜头类型')
        if len(scene['title'])>14 or not 1<=len(scene['lines'])<=3 or any(len(l)>18 for l in scene['lines']):
            raise ValueError('请缩短镜头标题或拆分长行。')
    prev=-1
    for a,b,label in data['captions']:
        if not (prev<=a<b and label.strip()) or len(label)>24:raise ValueError('请检查字幕重叠、空行或超长。')
        prev=b
    return starts,speech,total

def local_cues(data):
    rows=[];offset=0
    for a,b in data['clips']:
        for start,end,txt in data['captions']:
            lo=max(start,a);hi=min(end,b)
            if hi-lo>.04:rows.append([round(offset+lo-a,3),round(offset+hi-a,3),txt])
        offset+=b-a
    return rows

def render(data,folder):
    starts,speech,total=validate(data)
    cues=local_cues(data)
    scenes=data['scenes']
    cache_rows=[]
    template=ROOT/'镜头.html'
    clips=Cache(CACHE/'scenes',digest(template)+digest(Path(__file__)),cache_rows)
    pieces=[]
    with sync_playwright() as ctl:
        browser=ctl.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page()
        page.goto(template.as_uri())
        page.evaluate('document.fonts.ready')
        for i,scene in enumerate(scenes):
            a,b=starts[i:i+2]
            scene=dict(scene,index=i+1,total=len(scenes),duration=(b-a)/FPS)
            subset=[r for r in cues if r[0]*FPS<b and r[1]*FPS>a]
            def encode(dst):
                command=[FF,'-v','error','-framerate','25','-f','image2pipe','-i','pipe:0',
                    '-an','-c:v','libx264','-pix_fmt','yuv420p','-crf','15','-preset','veryfast','-threads','3',str(dst)]
                with sp.Popen(command,stdin=sp.PIPE) as proc:
                    for n in range(a,b):
                        sub=next((r[2] for r in subset if r[0]<=n/FPS<r[1]),'')
                        tail=data.get('footer','') if n>=speech else ''
                        frame=page.evaluate('paint',[scene,(n-a)/FPS,sub,n/total,tail])
                        proc.stdin.write(base64.b64decode(frame))
                    proc.stdin.close()
                    if proc.wait():raise ValueError('动画编码失败。')
            result=clips.get('scene',str(i+1),[scene,subset,a,b,total,speech,data.get('footer','')],'.mp4',encode)
            pieces.append(result['path'])
            print(f"{i+1}/{len(scenes)}", '复用' if result['status']=='hit' else '完成', flush=True)
        browser.close()
    with tempfile.TemporaryDirectory() as tmp:
        listing=Path(tmp)/'parts.txt'
        listing.write_text(''.join("file '"+p.replace("'","'\\''")+"'\n" for p in pieces))
        x,y,r=data['face']
        if not (0<x<1 and 0<y<1 and .05<r<=1):raise ValueError('人脸窗位置无效')
        size=f"trunc(min(iw,ih)*{r}/2)*2"
        graph=[];k=len(data['clips'])
        if k>1:
            graph+=['[1:v]fps=25,split='+str(k)+''.join(f'[v{i}]' for i in range(k)),
                    '[1:a:0]asplit='+str(k)+''.join(f'[a{i}]' for i in range(k))]
        for i,(a,b) in enumerate(data['clips']):
            vi=f'[v{i}]' if k>1 else '[1:v]fps=25,'
            ai=f'[a{i}]' if k>1 else '[1:a:0]'
            graph+=[f'{vi}trim=start={a}:end={b},setpts=PTS-STARTPTS[x{i}]',
                    f'{ai}atrim=start={a}:end={b},asetpts=PTS-STARTPTS,afade=t=in:d=0.014,afade=t=out:st={max(0,b-a-.02)}:d=.018[y{i}]'.replace('d=.018','d=0.018')]
        graph+=[''.join(f'[x{i}][y{i}]' for i in range(k))+f'concat=n={k}:v=1:a=1[v][a]',
                f"[v]crop='{size}':'{size}':iw*{x}-ow/2:ih*{y}-oh/2,scale=284:284:flags=lanczos,setsar=1,format=yuva444p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='255*clip(142-hypot(X-141.5,Y-141.5),0,1)'[face]",
                f"[0:v][face]overlay=50:1348:eof_action=pass:enable='lt(t,{speech/FPS})'[out]",
                f'[a]loudnorm=I=-14:TP=-1.8:LRA=7,aresample=48000,apad,atrim=duration={total/FPS}[audio]']
        candidate=folder/'初剪.mp4'
        ff('-f','concat','-safe','0','-i',listing,'-i',data['source'],'-filter_complex',';'.join(graph),
           '-map','[out]','-map','[audio]','-c:v','libx264','-crf','17','-preset','veryfast','-threads',4,
           '-pix_fmt','yuv420p','-c:a','aac','-b:a','160k','-movflags','+faststart',candidate)
    if abs(probe(candidate)-total/FPS)>.1:raise ValueError('成片时长异常。')
    write_srt(folder/'字幕.srt',[dict(start=a,end=b,words=[dict(w=s)]) for a,b,s in cues],'zh')
    save(folder/'验收.json',dict(duration=total/FPS,sha=digest(candidate),checks=inspect_video(candidate),scenes=[dict(id=r['id'],status=r['status'],sha=r['sha256']) for r in cache_rows]))
    return candidate

def inspect_video(path):
    info=sp.run([FF,'-nostdin','-hide_banner','-i',str(path),'-vf',
            'crop=1080:1380:0:0,freezedetect=n=-60dB:d=0.6,blackdetect=d=0.1:pic_th=0.98',
            '-af','silencedetect=noise=-50dB:d=2,loudnorm=I=-14:TP=-1.6:LRA=7:print_format=json',
            '-f','null','-'],check=True,capture_output=True,text=True).stderr
    def values(name):
        return list(map(float,re.findall(name+r':\s*(-?[\d.]+)',info)))
    duration=probe(path)
    starts=values('freeze_start')
    ends=values('freeze_end')
    if len(starts)>len(ends):ends.append(duration)
    frozen=sum(b-a for a,b in zip(starts,ends))
    stats=json.loads(re.search(r'\{\s*"input_i".*?\}',info,re.S).group())
    return dict(frozen_percent=round(100*frozen/duration,1),black_seconds=sum(values('black_duration')),
                long_silences=values('silence_duration'),LUFS=stats['input_i'],peak_dBTP=stats['input_tp'])


def main():
    if len(sys.argv)>1:path=Path(sys.argv[1]).expanduser().resolve()
    else:
        path=Path(sp.check_output(['osascript','-e','POSIX path of (choose file with prompt "选中文口播视频，或选择上次的 project.json 改稿重出")'],text=True).strip())
    project=path if path.suffix.lower()=='.json' else prepare(path)
    data=json.loads(project.read_text())
    print('脚本',project,flush=True)
    folder=project.parent/time.strftime('%Y%m%d-%H%M%S')
    folder.mkdir()
    save(folder/'这一版.json',data)
    out=render(data,folder)
    print('已生成',out,flush=True)
    if '--quiet' not in sys.argv:sp.run(['open','-R',str(out)])
if __name__=='__main__':main()

