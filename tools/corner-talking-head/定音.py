"""只转码音轨。按首轮实测响度修正增益，峰值留给 AAC。"""
import json, sys, tempfile
from pathlib import Path
from factory import inspect_video, ff, save, digest, probe

def master(folder,destination):
    src=folder/'初剪.mp4'
    report=json.loads((folder/'验收.json').read_text())
    if report['sha']!=digest(src):raise ValueError('视频已变更，请重新质检。')
    gain=max(-5,min(5,-14-float(report['checks']['LUFS'])))
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        out=Path(tmp)/'output.mp4'
        ff('-i',src,'-c:v','copy','-af',f'volume={gain:.2f}dB,alimiter=limit=0.81:level=0:latency=1',
           '-c:a','aac','-b:a','192k','-movflags','+faststart',out)
        checks=inspect_video(out)
        if abs(probe(out)-report['duration'])>.1:raise ValueError('音轨时长不一致。')
        if destination.exists():raise FileExistsError('请换成新的输出名称。')
        out.replace(destination)
    save(folder/'定音验收.json',dict(report,checks=checks,sha=digest(destination)))
    print(checks)
if __name__=='__main__':master(Path(sys.argv[1]),Path(sys.argv[2]))
