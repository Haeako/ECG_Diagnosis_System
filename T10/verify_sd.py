"""Read physical SD CSV evidence and compare it with the production database session."""
import argparse,json,hashlib,time,sys
from pathlib import Path
from runner import fnv

def wait_for_card(run, poll_seconds=1):
    """Wait for the SD card containing the current run token (Windows)."""
    if sys.platform != 'win32':
        raise ValueError('Automatic drive detection is available on Windows; use --card otherwise')
    import ctypes
    token=json.loads((Path(run)/'summary.json').read_text())['run_token']
    print('Insert the SD card. Waiting for run '+token+' ...',flush=True)
    while True:
        cards=[]
        drives=ctypes.windll.kernel32.GetLogicalDrives()
        for index in range(26):
            if not drives & (1<<index):continue
            root=Path(chr(65+index)+':/')
            try:
                for journal in root.glob('J*.CSV'):
                    with journal.open(encoding='utf-8') as stream:
                        fields=stream.readline(256).strip().split(',')
                    if len(fields)==6 and fields[:3]==['SESSION','2',token]:
                        cards.append(root);break
            except (OSError,UnicodeError):continue
        if len(cards)>1:raise ValueError('Multiple cards match this run; specify --card')
        if cards:return cards[0]
        time.sleep(poll_seconds)

def verify(run,card):
    run=Path(run);card=Path(card).resolve();expected={}
    summary=json.loads((run/'summary.json').read_text())
    if summary.get('mode') in ('sd_database','sd_card_database'):
        from evaluate_session import evaluate
        return evaluate(run,card)
    for line in (run/'sd_manifest.jsonl').read_text().splitlines():
        row=json.loads(line);name=Path(row['path']).name
        if name in expected and row!=expected[name]:raise ValueError('Conflicting SD manifest '+name)
        expected[name]=row
    errors=[];proof=[];sample_rows=0
    for name,row in expected.items():
        path=(card/name).resolve()
        if not path.is_relative_to(card):raise ValueError('Unsafe manifest path')
        if not path.is_file():errors.append('Missing '+name);continue
        digest=hashlib.sha256();h=2166136261;n=0;rows=0;tail=b''
        with path.open('rb') as f:
            while True:
                data=f.read(1024*1024)
                if not data:break
                digest.update(data);h=fnv(data,h);n+=len(data)
                # Production D*.CSV has one waveform sample per non-header CSV row.
                if name.startswith('D'):
                    parts=(tail+data).split(b'\n');tail=parts.pop()
                    rows+=sum(bool(x.strip()) and x.split(b',',1)[0].isdigit() for x in parts)
        if n!=row['bytes'] or h!=row['fnv32']:errors.append('Size/hash mismatch '+name)
        if tail:errors.append('Partial trailing sample row '+name)
        if name.startswith('D'):sample_rows+=rows
        proof.append(dict(file=name,bytes=n,fnv32=h,sha256=digest.hexdigest(),sample_rows=rows))
    summary=json.loads((run/'summary.json').read_text());device=summary['device']
    if not expected:errors.append('Empty SD manifest')
    if sample_rows!=device['processed']:errors.append('SD waveform row count does not match processed samples; mixed fallback files are not automatically certified')
    journal=card/Path(device['sd_mark_path']).name
    if not journal.is_file():errors.append('Missing marker journal')
    else:
        saved=[line.split(',') for line in journal.read_text().splitlines() if line]
        markers=[json.loads(x) for x in (run/'markers.jsonl').read_text().splitlines()]
        ack={m['marker']:m for m in markers if m.get('kind')=='mark'}
        if len(saved)!=4 or set(ack)!={0,1,2,3}:errors.append('Missing/duplicate marker records')
        for fields in saved:
            if len(fields)!=4:errors.append('Malformed marker journal');continue
            i,ref,dev,acq=map(int,fields);m=ack.get(i)
            if m is None or (ref,dev,acq)!=(m['mark_reference_us'],m['mark_device_us'],m['mark_acquired']):errors.append('Marker content mismatch '+str(i))
    result=dict(status='PASS' if not errors else 'FAIL',errors=errors,files=proof,sample_rows=sample_rows,
                scope='Physical SD readback bytes/FNV + SHA256 archive + sample counts + all four persisted timing marks')
    (run/'sd_verification.json').write_text(json.dumps(result,indent=2));return result
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',required=True)
    choice=p.add_mutually_exclusive_group(required=True)
    choice.add_argument('--card');choice.add_argument('--wait',action='store_true',help='Wait for insertion of the matching SD card on Windows')
    a=p.parse_args()
    try:
        card=wait_for_card(a.run) if a.wait else a.card
        result=verify(a.run,card)
    except (OSError,ValueError,KeyError) as error:
        p.exit(1,'Verification failed: '+str(error)+'\n')
    print(json.dumps(result,indent=2));raise SystemExit(result['status'] not in ('PASS','SHORT_VALIDATION'))
