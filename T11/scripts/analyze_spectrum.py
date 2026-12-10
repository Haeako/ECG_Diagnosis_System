"""Welch spectra of aligned reference/capture/error; no source modification."""
import argparse,json,hashlib
from pathlib import Path
import numpy as np
from scipy import signal,ndimage
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

def analyze(path):
 p=Path(path);out=p.parent/'spectrum';out.mkdir(exist_ok=True)
 a=np.genfromtxt(p,delimiter=',',names=True,encoding='utf-8-sig');t=a['time_s'];x=a['reference_mv'];y=a['capture_mv'];ok=np.isfinite(x)&np.isfinite(y)
 if not ok.all():raise ValueError('Nonfinite samples; analyze continuous segments separately')
 fs=1/np.median(np.diff(t));assert np.max(np.abs(np.diff(t)-1/fs))<1e-7
 e=y-x;n=round(fs*32);params=dict(fs=fs,window='hann',nperseg=n,noverlap=n//2,detrend='constant',scaling='density')
 f,px=signal.welch(x,**params);_,py=signal.welch(y,**params);_,pe=signal.welch(e,**params)
 _,co=signal.coherence(x,y,fs=fs,window='hann',nperseg=n,noverlap=n//2,detrend='constant')
 df=f[1]-f[0]
 def power(a,b):return float(pe[(f>=a)&(f<b)].sum()*df)
 total=power(0,fs/2+df)
 bands=[dict(low_hz=a,high_hz=b,error_rms_mv=np.sqrt(power(a,b)),error_power_percent=100*power(a,b)/total) for a,b in [(0,.5),(.5,5),(5,15),(15,40),(40,70),(70,100),(100,180.01)]]
 peaks,_=signal.find_peaks(10*np.log10(pe+1e-30),prominence=3,distance=round(.4/df))
 rows=[]
 for i in peaks:
  if f[i]<.5:continue
  floor=np.median(pe[max(0,i-32):i+33]);rows.append(dict(frequency_hz=float(f[i]),error_psd_mv2_hz=float(pe[i]),capture_vs_reference_db=float(10*np.log10((py[i]+1e-30)/(px[i]+1e-30))),local_peak_db=float(10*np.log10(pe[i]/floor)),coherence=float(co[i])))
 rows.sort(key=lambda r:r['error_psd_mv2_hz'],reverse=True)
 lines=[]
 for hz in [25,50,60,100,150]:
  mask=abs(f-hz)<=.25;i=np.flatnonzero(mask)[np.argmax(pe[mask])]
  lines.append(dict(target_hz=hz,peak_hz=float(f[i]),error_rms_mv=np.sqrt(power(hz-.25,hz+.25)),error_power_percent=100*power(hz-.25,hz+.25)/total,capture_vs_reference_db=float(10*np.log10((py[i]+1e-30)/(px[i]+1e-30)))))
 result=dict(source_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),samples=len(t),fs_hz=fs,duration_s=len(t)/fs,welch_resolution_hz=df,segment_s=32,error_rms_mv=float(np.sqrt(np.mean(e*e))),bands=bands,peaks=rows[:40],line_bands=lines,note='Residual includes physiological/filter/misalignment distortion; aligned capture was interpolated and is not raw ADC. Spectral lines alone do not prove hardware source.')
 (out/'summary.json').write_text(json.dumps(result,indent=2));np.savetxt(out/'psd.csv',np.c_[f,px,py,pe,co],delimiter=',',header='frequency_hz,reference_psd_mv2_hz,capture_psd_mv2_hz,error_psd_mv2_hz,coherence',comments='')
 plt.rcParams['svg.fonttype']='none'
 fig,ax=plt.subplots(3,1,figsize=(13,11),layout='constrained')
 for ps,label in [(px,'Original'),(py,'Capture aligned'),(pe,'Capture - original')]:
  ax[0].plot(f,10*np.log10(ps+1e-20),label=label,lw=.8);ax[1].plot(f,10*np.log10(ps+1e-20),label=label,lw=.8)
 ax[0].set(xlim=(0,180),ylabel='PSD (dB mV^2/Hz)',title='Record 202 | Welch Hann 32 s, 50% overlap');ax[1].set(xlim=(0,70),ylabel='PSD (dB mV^2/Hz)')
 for a0 in ax[:2]:
  a0.grid(alpha=.25);a0.legend()
  for hz in [50,60,100,150]:a0.axvline(hz,color='gray',ls=':',lw=.7)
 ff,tt,sp=signal.spectrogram(e,fs=fs,window='hann',nperseg=round(fs*8),noverlap=round(fs*4),detrend='constant',scaling='density')
 im=ax[2].pcolormesh(tt/60,ff,10*np.log10(sp+1e-20),shading='auto',cmap='magma',vmin=-85,vmax=-20,rasterized=True)
 ax[2].set(ylim=(0,180),xlabel='Reference time (min)',ylabel='Frequency (Hz)',title='Residual spectrogram (8 s windows)');fig.colorbar(im,ax=ax[2],label='dB mV^2/Hz')
 fig.savefig(out/'spectrum.svg');fig.savefig(out/'spectrum.png',dpi=130);plt.close(fig)
 print(json.dumps(result,indent=2))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('csv');analyze(p.parse_args().csv)

