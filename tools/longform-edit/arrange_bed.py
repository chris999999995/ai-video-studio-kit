"""Arrange supplied stereo 48 kHz stems on a fixed speech timeline."""
import numpy as np
from scipy.io import wavfile
from scipy.ndimage import uniform_filter1d
R=48000
def read(path):
    rate,x=wavfile.read(path)
    if rate!=R or x.ndim!=2 or x.shape[1]!=2: raise ValueError(path)
    return x.astype('float32')/(1 if x.dtype.kind=='f' else 2**(8*x.dtype.itemsize-1))

def arrange(clean,voice,tracks,sections,anchors):
    if clean.shape!=voice.shape: raise ValueError('stem length')
    n=len(voice)
    bed=np.zeros_like(voice); report=[]
    for name,start,end,db,fade in sections:
        a,b=round(start*R),round(end*R)
        if not 0<=a<b<=n or fade<=0:raise ValueError(name)
        x=tracks[name]
        if len(x)<b-a:raise ValueError('short bed')
        rms=np.sqrt(np.mean(x[:len(x)//480*480].reshape(-1,960)**2,axis=1))
        attack=np.maximum(0,np.diff(rms,prepend=0))
        beats=[round((t-start)*100) for t in anchors if start+fade<t<end-fade]
        offsets=np.arange(1+(len(x)-(b-a))//480)
        score=sum((attack[offsets+k] for k in beats),np.zeros(len(offsets)))
        best=int(np.argmax(score))
        p=best*480
        y=x[p:p+b-a]
        env=np.minimum(1,np.minimum(np.arange(b-a),np.arange(b-a)[::-1])/(R*fade))
        bed[a:b]+=y*env[:,None]*10**(db/20)
        report.append(dict(track=name,start=start,end=end,offset=best/100,anchors=beats,attack=float(score[best]),baseline=float(score[0])))
    energy=np.sqrt(np.maximum(0,uniform_filter1d(np.mean(voice**2,axis=1),R//3)))
    duck=np.clip(energy/.035,0,1)
    return clean+bed*(1-.48*duck[:,None]),report
