#!/usr/bin/python3 -B
"""Local-only portrait video mixer. Source A owns timing and speech."""
import os,sys,subprocess as sp,re,datetime
from pathlib import Path
home=Path.home()
python=Path(os.environ.get('STUDIO_PYTHON', Path(os.environ.get('VIRTUAL_ENV',home/'.venv'))/'bin/python'))
def choose(title):
    return sp.check_output(['osascript','-e','POSIX path of (choose file with prompt "'+title+'" of type {"public.movie"})'],text=True).strip()
def run():
    test='--check' in sys.argv
    files=[x for x in sys.argv[1:] if x!='--check']
    a,b=files if len(files)==2 else (choose('先选一段单人居中的口播原片'),choose('再选与口播对齐的竖屏背景动画，自动静音'))
    ff=sp.check_output([str(python),'-B','-c','import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())'],text=True).strip()
    def duration(f):
        info=sp.run([ff,'-hide_banner','-i',f],text=True,capture_output=True).stderr
        m=re.search(r'Duration: (\d+):(\d+):([\d.]+)',info)
        if not m or 'Video:' not in info or (f==a and 'Audio:' not in info):raise ValueError('输入无效。口播需有声音，背景需有视频。')
        return int(m[1])*3600+int(m[2])*60+float(m[3])
    da,db=map(duration,(a,b))
    if db+.1<da:raise ValueError('动画比口播短 %.2f 秒，请先对齐。'%(da-db))
    graph=("[1:v]fps=25,scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x143c33,setsar=1,tpad=stop_mode=clone:stop_duration=0.12[bg];"
           "[0:v]fps=25,crop='min(iw,ih)':'min(iw,ih)':(iw-ow)/2:(ih-oh)*0.40,scale=264:264,setsar=1,format=yuva444p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='255*clip(131.8-hypot(X-131.5,Y-131.5),0,1)'[head];"
           "[bg][head]overlay=56:1344:shortest=1[out]")
    out=home/'Downloads'/('口播初剪-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.mp4')
    args=[ff,'-n','-v','error','-i',a,'-i',b,'-filter_complex',graph,'-map','[out]','-map','0:a:0','-af','loudnorm=I=-14:TP=-1.6:LRA=7','-ar','48000','-c:a','aac','-c:v','libx264','-preset','veryfast','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart','-shortest']
    print('正在本地合成…',flush=True)
    sp.run(args+(['-t','2','-f','null','-'] if test else [str(out)]),check=True)
    if not test:
        print('已生成初剪',out);sp.run(['open','-R',str(out)])
if __name__=='__main__':
    try:run()
    except ValueError as e:print(e);sys.exit(1)
    except (OSError,sp.CalledProcessError):print('未完成，请检查输入或本地运行环境。');sys.exit(1)
