"""The single public entry point for T11 preparation, capture and evaluation."""
from pathlib import Path
import argparse
import importlib.util
import os
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'scripts'))


def runtime():
    """Reuse the local frozen-model runtime without modifying the running web."""
    needs=['numpy','scipy','matplotlib','wfdb']
    if any(importlib.util.find_spec(name) is None for name in needs):
        candidate=ROOT.parent/'.cache/deploy_split/server/server_size/.venv/Scripts/python.exe'
        if candidate.exists() and not os.environ.get('T11_RUNTIME_SELECTED'):
            env=os.environ.copy();env['T11_RUNTIME_SELECTED']='1';env['PYTHONDONTWRITEBYTECODE']='1'
            env['PYTHONPATH']=str(ROOT/'.eval_deps')+os.pathsep+env.get('PYTHONPATH','')
            raise SystemExit(subprocess.call([str(candidate),str(Path(__file__).resolve()),*sys.argv[1:]],env=env))
        missing=[n for n in needs if importlib.util.find_spec(n) is None]
        raise SystemExit(f'Missing {missing}. Install T11/requirements.txt in your analysis environment.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    commands=p.add_subparsers(dest='command',required=True)
    q=commands.add_parser('prepare',help='Prepare immutable playback and GT bundles; does not flash')
    q.add_argument('--dataset',choices=['mitdb','aami-ec13'],default='mitdb')
    q.add_argument('--records',nargs='+',default=['100','202','203','208'])
    q.add_argument('--span-mv',type=float,default=10)
    q.add_argument('--download',action='store_true',help='Download missing official WFDB files')
    q=commands.add_parser('evaluate',help='Evaluate a current BLE CSV against one prepared record')
    q.add_argument('capture',type=Path);q.add_argument('--record',required=True)
    q.add_argument('--out',type=Path);q.add_argument('--models',choices=['server','none'],default='server')
    q.add_argument('--server-root',type=Path,default=ROOT.parent/'.cache/deploy_split/server/server_size')
    q.add_argument('--segment-seconds',type=int,choices=[30,60],default=30)
    q.add_argument('--scale',type=float,help='Independently calibrated ECG mV / ADC count; default fits gain/offset')
    q.add_argument('--offset',type=float,default=0)
    q.add_argument('--tolerance-ms',type=float,default=150,help='GT peak matching tolerance in milliseconds (default 150)')
    q=commands.add_parser('capture',help='Flash only the identified DAC, record BLE and monitor serial')
    q.add_argument('--records',nargs='+',default=['100','202','203','208'])
    q.add_argument('--dac-port',required=True)
    q.add_argument('--interval-seconds',type=int,default=180)
    q.add_argument('--gateway',default='http://127.0.0.1:8765')
    q.add_argument('--run-dir',type=Path)
    q.add_argument('--identify-only',action='store_true')
    args=p.parse_args();runtime()
    if args.command=='prepare':
        if args.dataset=='aami-ec13':
            from ecg_eval.ec13 import prepare_ec13
            prepare_ec13(args.span_mv)
        else:
            from ecg_eval.data import prepare_suite
            prepare_suite(args.records,args.span_mv,args.download)
    elif args.command=='evaluate':
        from ecg_eval.analysis import evaluate
        evaluate(args)
    else:
        from ecg_eval.capture import capture_suite
        capture_suite(args)


if __name__=='__main__':main()
