"""Explicit full-rate completed-window endpoint; lazy model loading."""
import asyncio,os,math
from typing import Literal
from pathlib import Path
from fastapi import APIRouter,HTTPException,Request
from pydantic import BaseModel,Field
from .pipeline import InferencePipeline,DeviceResult
from .module import SQI
from .module.template_sqi.engine import BackendError,BusyError,InvalidInput
router=APIRouter(prefix='/api/v1/inference',tags=['inference'])
_engine=None
_lock=asyncio.Lock()

class DeviceInput(BaseModel):
    session_id:str
    available_ms:float
    probability:float|None=Field(default=None,ge=0,le=1)
    valid:bool=False
    sqi_score:float|None=Field(default=None,ge=0,le=255)
    sqi_status:int|None=Field(default=None,ge=0,le=2)
    bpm:float|None=Field(default=None,ge=0)

async def recording_window(samples,session_id,window_id,start_ms):
    """Historical inference: no live freshness assertion or invented device result."""
    global _engine
    async with _lock:
        if _engine is None:
            config=os.getenv('ECG_INFERENCE_CONFIG')
            if not config or not Path(config).is_file():raise ValueError('Set ECG_INFERENCE_CONFIG to an inference config JSON')
            _engine=await asyncio.to_thread(InferencePipeline.from_config,config)
        return await asyncio.to_thread(_engine.infer,samples,session_id,window_id,start_ms,start_ms+10000,
                                      processing_start_ms=start_ms+10000,waveform_unit='normalized',offline=True)
class WindowInput(BaseModel):
    session_id:str=Field(min_length=1)
    window_id:str=Field(min_length=1)
    start_ms:float
    processing_start_ms:float
    snapshot_ms:float
    waveform:list[float]=Field(min_length=3600,max_length=3600)
    device:DeviceInput|None=None
    waveform_unit:Literal['normalized','mV','adc_counts']='normalized'
    adc_counts_per_mv:float|None=Field(default=None,gt=0)

@router.post('/window')
async def window(body:WindowInput,request:Request):
    global _engine
    # Neural modules/workspace run serially; no blocking computation on event loop.
    async with _lock:
        if _engine is None:
            config=os.getenv('ECG_INFERENCE_CONFIG')
            if not config or not Path(config).is_file():raise HTTPException(503,'Set ECG_INFERENCE_CONFIG to an inference config JSON')
            try:_engine=await asyncio.to_thread(InferencePipeline.from_config,config)
            except (ImportError,OSError,ValueError) as e:raise HTTPException(503,str(e)) from e
        try:
            result=await asyncio.to_thread(_engine.infer,body.waveform,body.session_id,body.window_id,
                body.start_ms,body.snapshot_ms,DeviceResult(**body.device.model_dump()) if body.device else None,
                body.processing_start_ms,waveform_unit=body.waveform_unit,adc_counts_per_mv=body.adc_counts_per_mv)
            return await asyncio.to_thread(request.app.state.inference_store.save,result)
        except ValueError as e:raise HTTPException(422,str(e)) from e
        except (BackendError,BusyError) as e:raise HTTPException(503,str(e)) from e


@router.get('/status')
async def status():
    import json
    config=os.getenv('ECG_INFERENCE_CONFIG')
    missing=[]
    if not config or not Path(config).is_file():
        return dict(ready=False,loaded=_engine is not None,missing=['inference config'],models=['SWT/SepConv','ECGFounder','Orphanidou/Charlton template SQI','SHDB Logistic fusion'])
    p=Path(config).resolve()
    try:
        cfg=json.loads(p.read_text())
        for key,files in [('swt_source',['model/trained_model.pt','utils/sep_conv.py','utils/localizer.py']),
                          ('ecgfounder_source',['net1d.py','util.py','tasks.txt','ptbxl_eval.py','checkpoint/1_lead_ECGFounder.pth']),
                          ('fusion_folder',['fusion_lr_full_shdb.joblib','protocol.json','publication_audit.json','thresholds.json'])]:
            root=Path(cfg[key]);root=root if root.is_absolute() else p.parent/root
            missing.extend(key+'/'+f for f in files if not (root/f).is_file())
    except (KeyError,ValueError,OSError) as e:missing.append(str(e))
    return dict(ready=not missing,loaded=_engine is not None,missing=missing,
                models=['SWT/SepConv','ECGFounder','Orphanidou/Charlton template SQI','SHDB Logistic fusion'],
                note='Readiness checks files; model hashes validated on first load. Full-rate 10s windows required.')


@router.get('/results')
async def results(request:Request):
    return await asyncio.to_thread(request.app.state.inference_store.recent)


class SQIWindowInput(BaseModel):
    samples_mv:list[float]=Field(min_length=1000,max_length=10000)
    sample_rate_hz:int=Field(default=360,ge=100,le=1000,strict=True)

@router.post('/sqi')
async def sqi_window(body:SQIWindowInput):
    # Independent of AF/SWT/fusion checkpoints; never blocks the asyncio loop.
    if not all(math.isfinite(value) for value in body.samples_mv):
        raise HTTPException(422,'Every ECG sample must be finite')
    try:
        return await asyncio.to_thread(SQI.evaluate_mv,body.samples_mv,body.sample_rate_hz)
    except InvalidInput as e:
        raise HTTPException(422,str(e)) from e
    except (BackendError,BusyError) as e:
        raise HTTPException(503,str(e)) from e
