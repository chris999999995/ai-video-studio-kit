"""Decode through EOF. Compare actual stream lengths and detect tiled test reels."""
from fractions import Fraction
import subprocess

def inspect_edit(ffmpeg,media,spec):
    tb={}; ends={}; first={}; frames=[]
    cmd=[str(ffmpeg),'-v','error','-xerror','-nostdin','-i',str(media),'-map','0:v:0','-map','0:a:0','-fps_mode:v','passthrough','-f','framehash','-hash','md5','-']
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True) as proc:
        for line in proc.stdout:
            if line.startswith('#tb '):
                key,value=line[4:].split(':')
                tb[int(key)]=float(Fraction(value.strip()))
            elif not line.startswith('#'):
                k,_,pts,duration,_,h,*rest=line.strip().split(',')
                i=int(k)
                start=int(pts)*tb[i]
                first.setdefault(i,start)
                ends[i]=start+int(duration)*tb[i]
                if i==0:frames.append(h.strip())
        if proc.wait()!=0 or set(ends)!={0,1}:raise ValueError('音视频未完整解码')
    drift=max(abs(first[0]-first[1]),abs(ends[0]-ends[1]))
    if drift>max(.08,1.5*tb[0]):raise ValueError('音画边界偏差超限')
    n=len(frames)
    if not n:raise ValueError('无视频帧')
    errors=[]
    for repeats in range(3,min(n,100)+1):
        if n%repeats==0 and frames[:n//repeats]*repeats==frames:
            if not str(spec.get('loop_intent') or '').strip():errors.append('整段画面循环，请核实是否误用了压测片')
            break
    sections=spec.get('edit_sections',[])
    if sections:
        last=0
        for s in sections:
            if abs(s['start']-last)>.05 or not s['start']<s['end'] or not all(str(s.get(k) or '').strip() for k in ('purpose','sound')):
                errors.append('分段时间、叙事目的或声音安排缺失')
            last=s['end']
        if abs(last-ends[0])>.08:errors.append('分段与成片时长不符')
    if spec.get('speech_text') and spec.get('speech_limit'):
        if sum(c.isalnum() for c in spec['speech_text'])/ends[0]>spec['speech_limit']:errors.append('超出约定平均语速')
    return dict(frames=n,edge_drift_s=round(drift,5),errors=errors)
