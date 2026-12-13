"""Orphanidou/Charlton template SQI; unchanged published functions, no ML."""
import ast,hashlib,json,math,threading,time,warnings
from bisect import insort
from collections import deque
from pathlib import Path
import numpy as np
from scipy import signal

METHOD='orphanidou2015_charlton_template'
class InvalidInput(ValueError):pass
class BackendError(RuntimeError):pass
class BusyError(RuntimeError):pass

def validate(samples,fs):
    if type(fs) is not int or not 100<=fs<=1000:raise InvalidInput('sample_rate_hz must be an integer in 100..1000')
    if not isinstance(samples,list) or len(samples)!=10*fs:raise InvalidInput('Supply exactly one completed 10-second window; no padding')
    for x in samples:
        try:valid=type(x) in (int,float) and math.isfinite(x)
        except OverflowError:valid=False
        if not valid:raise InvalidInput('Every ECG sample must be a finite number')

class SQIEngine:
    def __init__(self,folder=None):
        root=Path(folder) if folder else Path(__file__).resolve().parent
        try:
            self.provenance=json.loads((root/'provenance.json').read_text(encoding='utf8'))
            for name,digest in self.provenance['files_sha256'].items():
                if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:raise BackendError('SQI source checksum mismatch: '+name)
            # Only the original Hamilton method is needed from the detector library.
            # Its original body is unchanged; its sole instance state is self.fs.
            detector_ast=ast.parse((root/'vendor/ecgdetectors.py').read_text(encoding='utf8'))
            detector_class=next(n for n in detector_ast.body if isinstance(n,ast.ClassDef) and n.name=='Detectors')
            method=next(n for n in detector_class.body if isinstance(n,ast.FunctionDef) and n.name=='hamilton_detector')
            ns={'np':np,'signal':signal,'deque':deque,'insort':insort}
            exec(compile(ast.Module(body=[method],type_ignores=[]),'original_hamilton','exec'),ns)
            detector=type('HamiltonDetector',(),{'__init__':lambda self,fs:setattr(self,'fs',fs),'hamilton_detector':ns['hamilton_detector']})
            self.ns={'np':np,'signal':signal,'Detectors':detector,'fs':360}
            book=json.loads((root/'vendor/signal-quality-assessment.ipynb').read_text(encoding='utf8'))
            defs=[]
            for cell in book['cells']:
                src=''.join(cell.get('source',[]))
                if cell['cell_type']=='code' and 'def ' in src:
                    defs.extend(n for n in ast.parse(src).body if isinstance(n,ast.FunctionDef))
            exec(compile(ast.Module(body=defs,type_ignores=[]),'original_charlton_notebook','exec'),self.ns)
            assert 'assess_qual' in self.ns
        except (OSError,ValueError,KeyError,StopIteration,SyntaxError,AssertionError) as error:
            raise BackendError('Original SQI source unavailable or invalid') from error
        self.slot=threading.Lock()

    def metadata(self):
        return dict(method=METHOD,output_kind='qrs_usability',threshold=.66,
                    calibrated_quality_score=False,amplitude_scale_invariant=True,
                    output_device='CPU',quantization='none; no trained model',
                    paper='https://doi.org/10.1109/JBHI.2014.2338351',
                    implementation='https://peterhcharlton.github.io/bsp-book/tutorial/notebooks/signal-quality-assessment.html')

    def close(self):pass

    def compute(self,samples_mv,sample_rate_hz):
        # Argument name retained for HTTP API compatibility; units do not affect SQI.
        validate(samples_mv,sample_rate_hz)
        if not self.slot.acquire(blocking=False):raise BusyError('SQI worker is busy')
        start=time.perf_counter()
        try:
            x=np.asarray(samples_mv,float);fs=sample_rate_hz;self.ns['fs']=fs
            cc=None;feasible=False;beats=[];reason='Constant signal'
            if np.ptp(x)!=0:
                filtered=self.ns['filter_ecg'](x,fs)
                beats=self.ns['detect_beats'](filtered,fs)
                reason='Insufficient beat detections'
                if len(beats)>=2:
                    feasible=bool(self.ns['assess_feasibility'](beats))
                    rr=np.asarray(self.ns['find_rr_ints'](beats,fs))
                    hr=60*len(beats)/((beats[-1]-beats[0])/fs)
                    failures=[]
                    if hr<40 or hr>180:failures.append('Detected HR outside published 40-180 bpm feasibility range')
                    if rr.max()>3:failures.append('Detected RR exceeds published 3-second limit')
                    if rr.min()<=0 or rr.max()/rr.min()>=2.2:failures.append('Detected RR ratio fails published feasibility check')
                    reason='; '.join(failures)
                    if feasible:
                        with warnings.catch_warnings():
                            warnings.simplefilter('ignore')
                            templ=self.ns['calculate_template'](x,beats)
                            cc=float(self.ns['calculate_cc'](x,beats,templ))
                        if not math.isfinite(cc):raise BackendError('Undefined template correlation')
                        reason='Template correlation meets 0.66 threshold' if cc>=.66 else 'Template correlation below 0.66 threshold'
            acceptable=feasible and cc is not None and cc>=.66
            return dict(self.metadata(),status='ok',features=None,
                quality_label='acceptable' if acceptable else 'unacceptable',
                template_correlation=cc,beat_feasible=feasible,detected_beats=len(beats),
                reason=reason,input_samples=len(x),input_sample_rate_hz=fs,
                inference_seconds=time.perf_counter()-start)
        except (ValueError,IndexError,ZeroDivisionError,FloatingPointError) as error:
            raise BackendError('SQI cannot assess this window: '+type(error).__name__) from error
        finally:self.slot.release()
