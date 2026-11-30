"""Fetch official ECGFounder assets, accepting only experiment-audited hashes."""
from pathlib import Path
import json,urllib.request,hashlib,time
base=Path(__file__).resolve().parent
meta=json.loads((base/'models/ecgfounder_manifest.json').read_text())
root=base/'external/ECGFounder'
for key,item in meta.items():
    name=Path(item['path']).name
    dest=root/('checkpoint/'+name if name.endswith('.pth') else name)
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest()==item['sha256']:
        print('VERIFIED',name,flush=True);continue
    url=('https://huggingface.co/PKUDigitalHealth/ECGFounder/resolve/main/'+name if name.endswith('.pth') else 'https://raw.githubusercontent.com/PKUDigitalHealth/ECGFounder/master/'+name)
    tmp=dest.with_suffix(dest.suffix+'.download')
    print('DOWNLOADING',name,flush=True)
    with urllib.request.urlopen(url,timeout=45) as response,tmp.open('wb') as out:
        total=0;last=time.monotonic();digest=hashlib.sha256()
        while True:
            data=response.read(1024*1024)
            if not data:break
            out.write(data);digest.update(data);total+=len(data)
            if time.monotonic()-last>10:print(name,total,flush=True);last=time.monotonic()
    if digest.hexdigest()!=item['sha256']:
        data=tmp.read_bytes()
        # Original experiment archived Windows checkouts (CRLF); accept only an exact audited byte hash.
        candidates=[data.replace(b'\r\n',b'\n'),data.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')]
        match=next((x for x in candidates if hashlib.sha256(x).hexdigest()==item['sha256']),None)
        if match is None:raise ValueError('Hash mismatch: '+name)
        tmp.write_bytes(match)
        print('MATCHED audited checkout line endings:',name,flush=True)
    tmp.replace(dest);print('VERIFIED',name,total,flush=True)
