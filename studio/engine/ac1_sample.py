"""Export original AC1 cell payloads for format analysis, not a playable FORGE.

Read-only: scans the user's world and writes a small diagnostic ZIP outside
its directory. Raw markers are candidates, not a decoded physics/climb schema.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import zipfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent.parent
for folder in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps'):
    if str(folder) not in sys.path:
        sys.path.insert(0,str(folder))
import ac1_native as N

TARGETS=('EntityGroup','GuidanceSystem','GuidanceSystemComponent','GuidanceZoneComponent',
         'GuidanceZoneMesh','MultiInertComponent')


def markers(rows):
    """Count exact top-level hashes and possible inline component hashes."""
    hits=Counter()
    for r in rows:
        if r.kind==N.H('EntityGroup'):
            hits['EntityGroup']+=1
        for name in TARGETS[1:]:
            if r.kind==N.H(name):
                hits[name]+=1
            elif r.kind in (N.H('Entity'),N.H('EntityGroup')):
                hits[name]+=r.body[9:].count(struct.pack('<I',N.H(name)))
    return {k:v for k,v in hits.items() if v}


def choose(candidates, limit, max_records):
    """Greedy coverage, then highest density; bounded by raw payload budget."""
    left=list(candidates); selected=[];covered=set();used=0
    while len(selected)<max_records:
        fits=[x for x in left if x['size']<=limit-used]
        if not fits:break
        best=max(fits,key=lambda x:(len(set(x['markers'])-covered),
                 len(x['markers']),sum(x['markers'].values())/max(x['size'],1),-x['index']))
        selected.append(best);left.remove(best);used+=best['size'];covered.update(best['markers'])
    return selected


def export(archive, output, max_mib=24, max_records=8, decoder=None, log=print):
    from forge import Forge
    src=Path(archive).resolve();out=Path(output).resolve()
    N.need(src.is_file() and src.suffix.lower()=='.forge','Select an original AC1 FORGE')
    N.need(out.suffix.lower()=='.zip' and out.parent!=src.parent and not out.exists(),
           'Use a new ZIP outside the game archive directory')
    N.need(0<max_mib<=128 and 0<max_records<=64,'Limits: 1..128 MiB and 1..64 records')
    candidates=[]; totals=Counter();classes=Counter();errors=[];count=0
    with Forge(str(src)) as f:
        N.need(f.version==25,'Not a v25 archive')
        for rec in f.records:
            if rec.name=='GlobalMetaFile':continue
            try:
                raw=f.read(rec);rs=N.rows(N.decode_chunked(raw,decoder))
            except (ValueError,struct.error,OverflowError) as e:
                errors.append(dict(index=rec.index,name=rec.name,error=str(e)));continue
            count+=1
            classes.update(f'{r.kind:08x}' for r in rs)
            found=markers(rs);totals.update(found)
            if found:
                candidates.append(dict(index=rec.index,name=rec.name,size=len(raw),markers=found,
                                       sha256=hashlib.sha256(raw).hexdigest()))
            if count%100==0:log(f'AC1 sample: scanned {count} data records')
        selected=choose(candidates,int(max_mib*1024*1024),max_records)
        manifest=dict(format='reforged-ac1-samples-v1',archive=src.name,archive_size=src.stat().st_size,
                      data_records_scanned=count,errors=errors,class_hash_counts=dict(classes),
                      marker_counts=dict(totals),candidate_records=len(candidates),records=selected,
                      note='Original record payloads, not an installable archive. Inline hashes are candidate evidence.')
        out.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as td:
            temp=Path(td)/'sample.zip'
            by_index={r.index:r for r in f.records}
            with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_STORED) as z:
                for item in selected:
                    raw=f.read(by_index[item['index']])
                    N.need(hashlib.sha256(raw).hexdigest()==item['sha256'],'Source changed during scan')
                    item['file']=f"records/{item['index']:06d}.bin"
                    z.writestr(item['file'],raw)
                z.writestr('manifest.json',json.dumps(manifest,indent=2,ensure_ascii=True))
            # Exclusive create, never overwrite the requested path.
            with out.open('xb') as dst, temp.open('rb') as original:
                import shutil
                shutil.copyfileobj(original,dst)
    log(f'AC1 sample: {count} data records, {len(selected)} selected, {out.stat().st_size/1048576:.2f} MiB')
    if not selected:log('No matching payload within the budget; the ZIP contains diagnostics only.')
    return manifest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive');p.add_argument('output');p.add_argument('--max-mib',type=int,default=24)
    p.add_argument('--max-records',type=int,default=8)
    a=p.parse_args();export(a.archive,a.output,a.max_mib,a.max_records)


if __name__=='__main__':main()
