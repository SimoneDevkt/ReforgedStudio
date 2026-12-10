"""Experimental AC1 native editor: bounded rigid transforms, verified archive output.
Same-cell copy/remove for recognized static layouts; no cross-cell relocation or physics tree generation.
"""
from collections import Counter
import hashlib
import os
from pathlib import Path
import shutil
import struct
import uuid
import numpy as np
import ac1_native as N


def editable(rec, rr, row):
    """Return original matrix and secondary offset, or reject an unvalidated layout."""
    N.need(row.kind == N.H('Entity') and row.uid is not None and rec.name.startswith('Cell'), 'Not a top-level cell entity')
    N.need(not row.name.lower().startswith(('gp_', 'fx_', 'positionhelper', 'playerspawner')), 'Mission, effect or helper entity')
    grids = [r for r in rr if r.kind == N.H('GridCellDataBlock')]
    N.need(len(grids)==1 and N.cell_objects(grids[0]).count(row.uid)==1, 'Unknown cell membership')
    b = row.body
    old = N.matrix(b)
    N.need(len(b)>83 and N.find_hash(b,'Visual',73)==83 and b[87:88]==b'\x01', 'Unknown Visual layout')
    for name in ('RigidBodyComponent','MultiInertComponent','EntityGroup','GuidanceSystem','GuidanceSystemComponent'):
        N.need(N.find_hash(b,name,73)<0, f'Unsupported component: {name}')
    rb = N.find_hash(b,'RigidBody',73)
    inert = N.find_hash(b,'InertComponent',73)
    count = N.u32(b,74)
    # Only the single visual and the two-component visual/static-inert layouts.
    if rb>=0:
        N.need(count==2 and inert>83 and rb==inert+17 and b[rb+40:rb+104]==np.eye(4,dtype='<f4').tobytes(), 'Unknown static rigid body layout')
    else:
        N.need(count==1 and inert<0, 'Unknown visual-only layout')
    t=old.T.copy().tobytes(); p=b.find(t,73)
    N.need(p>=73 and b.find(t,p+1)<0 and b.count(old.tobytes())==1,'Unknown or ambiguous secondary matrix')
    desc=N.find_hash(b,'EntityDescriptor',73)
    N.need(desc>=0 and desc<p,'Unknown descriptor layout')
    return old,p


def eligible(archive,decoder=None,known_types=None):
    counts=Counter(); good=set(); embedded=set()
    for rec,rr in N.read_records(archive,decoder):
        for row in rr:
            if row.kind==N.H('EntityGroup'):
                embedded.update(e.uid for e in N.group_members(row))
            if row.uid is not None: counts[row.uid]+=1
            if row.kind!=N.H('Entity'):continue
            try:
                editable(rec,rr,row)
                if known_types is not None:
                    from ac1_topology import identity_slots
                    identity_slots(row,known_types)
            except (ValueError,struct.error):continue
            good.add(row.uid)
    return {u for u in good if counts[u]==1 and u not in embedded}


def transform(rec,rr,row,requested,allow_same=False,cell=None,cross=False):
    old,p=editable(rec,rr,row)
    new=np.asarray(requested,dtype='<f4')
    N.need(new.shape==(16,) and np.isfinite(new).all(),'Expected 16 finite matrix values')
    new=new.reshape(4,4)
    N.need(np.allclose(new[:,3],old[:,3],atol=1e-6),'Not an affine transform')
    if cell is not None:
        from native_placement import placement_matrix
        new=placement_matrix(old,requested,cell,cross=cross)
    else:
        N.need(np.linalg.norm(new[3,:3]-old[3,:3])<=1.00001,'Experimental translation limit: 1 m')
    relative=np.linalg.solve(old[:3,:3].astype('f8'),new[:3,:3].astype('f8'))
    angle=np.arctan2(relative[0,1],relative[0,0]); c,s=np.cos(angle),np.sin(angle)
    if cell is None:
        N.need(abs(np.degrees(angle))<=15.0001 and np.allclose(relative,[[c,s,0],[-s,c,0],[0,0,1]],atol=1e-5),'Only rigid world-Z rotation up to 15 degrees is supported; no scale')
    N.need(allow_same or not np.array_equal(old,new),'No matrix change')
    # Preserve the exact original homogeneous column.
    new[:,3]=old[:,3]
    b=bytearray(row.body); b[9:73]=new.tobytes(); b[p:p+64]=new.T.copy().tobytes()
    return bytes(b)


def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()


def build(req,out_root,log=print,decoder=None,shared=(),exe=None,aliases=()):
    from forge import Forge
    src=Path(req['archive']).resolve(); root=Path(out_root).resolve()
    N.need(src.is_file() and src.parent!=root and src.parent not in root.parents,'Output must be outside source directory')
    for k in ('groups','regions','sculpts','routes','nav_areas','climbable','climbable_outside','map_settings','spawns','boundaries'):
        N.need(not req.get(k),f'AC1 experimental builder does not support {k}')
    moves={}
    for m in req.get('moves',[]):
        uid=bytes.fromhex(m['uid']);N.need(len(uid)==4 and uid not in moves,'Duplicate or invalid UID')
        moves[uid]=m['matrix']
    from collections import defaultdict
    import ac1_topology as T
    copies=defaultdict(list); removes=set()
    # Native placements reuse an eligible authored instance in its verified cell.
    before=digest(src)
    allowed=eligible(src,decoder)
    placement_specs=req.get('places') or []
    copy_specs=list(req.get('copies') or [])
    cells={}
    if placement_specs or copy_specs:
        from native_placement import ac1_grid, resolve_places, native_keys
        cells=ac1_grid(src,decoder)
        if placement_specs:
            import tempfile
            native_keys(placement_specs,src,aliases)
            N.need(exe is not None,'AC1 executable required for native placement')
            from ac1_reflection import scan
            known={h:t['name'] for h,t in scan(exe)['types'].items()}
            copy_allowed=eligible(src,decoder,known_types=known)
            with tempfile.TemporaryDirectory() as cache:
                md=N.load(src,cache,log=log,decoder=decoder)
                crosscell=os.environ.get('REFORGED_AC1_CROSSCELL')=='1'
                owners=None
                if crosscell:
                    from native_placement import resource_owners
                    owners=resource_owners(src,decoder)
                for spec in resolve_places(placement_specs,src,md,copy_allowed,cells,aliases,owners=owners,crosscell=crosscell):
                    copy_specs.append(dict(spec,_library_place=True))
    for item in copy_specs:
        N.need(isinstance(item,dict) and not item.get('climb') and not item.get('group') and not item.get('path'),'Unsupported copy request')
        uid=bytes.fromhex(item['uid']);N.need(len(uid)==4,'Invalid copy UID')
        copies[uid].append(item)
    for item in req.get('removes',[]):
        N.need(isinstance(item,str),'Invalid removal request')
        uid=bytes.fromhex(item);N.need(len(uid)==4 and uid not in removes,'Duplicate/invalid removal UID');removes.add(uid)
    N.need(not (set(moves)&removes or set(copies)&removes),'Conflicting edits')
    targets=set(moves)|set(copies)|removes
    N.need(targets,'No supported AC1 edits')
    N.need(targets<=allowed,'Request contains an unsupported or ambiguous entity; no archive was written')
    slots={};fresh=iter(())
    if copies or removes:
        N.need(exe is not None,'AC1 executable required for static topology edits')
        from ac1_reflection import scan
        known_types={h:t['name'] for h,t in scan(exe)['types'].items()}
        slots,fresh=T.prepare(src,copies,removes,tuple(Path(x).resolve() for x in shared),decoder,known_types,editable)
    changes={};found=set();hashes={};names={};entries={};created=[];placed=[]
    # Experimental cross-cell placements: the clone lands in the target cell's
    # record (needs REFORGED_AC1_CROSSCELL=1 plus the reachability probe).
    cross_added=defaultdict(list)
    cross_items={u:[i for i in v if i.get('target_cell')] for u,v in copies.items()}
    if any(cross_items.values()):
        with Forge(str(src)) as f0:
            for rec in f0.records:
                if rec.name=='GlobalMetaFile':continue
                rr0=N.rows(N.decode_chunked(f0.read(rec),decoder))
                for r in rr0:
                    for item in cross_items.get(r.uid,()):
                        tc=item['target_cell'];N.need(tc in cells,'Target cell is not in the verified world grid')
                        body=transform(rec,rr0,r,item['matrix'],allow_same=True,cell=cells[tc],cross=True)
                        uid,body=T.copy_body(r,body,slots[r.uid],fresh)
                        cross_added[tc].append((T.encode_row(r,body,uid,r.name+'_RS_'+uid.hex()),uid))
                        created.append(uid.hex());placed.append(uid.hex())
    with Forge(str(src)) as f:
        N.need(f.version==25,'Not a v25 archive')
        for rec in f.records:
            raw=f.read(rec);hashes[rec.index]=hashlib.sha256(raw).digest();names[rec.index]=rec.name
            if rec.name=='GlobalMetaFile':continue
            cs=N.decode_chunked(raw,decoder); rr=N.rows(cs); parts=[]; added=[]; local_removes=set(); local_new=[]
            touched=False
            for i,r in enumerate(rr):
                if r.uid in targets:
                    N.need(r.uid not in found,'Duplicate target');found.add(r.uid);touched=True
                    if r.uid in removes:
                        local_removes.add(r.uid);continue
                    body=transform(rec,rr,r,moves[r.uid]) if r.uid in moves else r.body
                    parts.append(T.encode_row(r,body))
                    for item in copies.get(r.uid,()):
                        if item.get('target_cell'):continue
                        N.need(rec.name in cells,'Copy cell is not in the verified world grid')
                        body=transform(rec,rr,r,item['matrix'],allow_same=True,cell=cells[rec.name])
                        uid,body=T.copy_body(r,body,slots[r.uid],fresh)
                        name=r.name+'_RS_'+uid.hex()
                        added.append(T.encode_row(r,body,uid,name)); local_new.append(uid); created.append(uid.hex())
                        if item.get('_library_place'):placed.append(uid.hex())
                else:parts.append((r.serial,r.raw))
            for row_bytes,uid in cross_added.get(rec.name,()):
                added.append(row_bytes);local_new.append(uid);touched=True
            if touched:
                if local_new or local_removes:
                    grids=[r for r in rr if r.kind==N.H('GridCellDataBlock')]
                    N.need(len(grids)==1,'Unknown cell grid layout')
                    grid=grids[0]
                    parts=[T.grid_row(grid,local_removes,local_new) if serial==grid.serial else (serial,b) for serial,b in parts]
                    # Grid first, then activated objects, then resources. Preserve
                    # Original rows keep their relative order; insert copies after
                    # the last Entity/EntityGroup and before following resources.
                    last_entity=max((i for i,(serial,b) in enumerate(parts) if N.u32(b,0) in (N.H('Entity'),N.H('EntityGroup'))),default=-1)
                    N.need(last_entity>=0 or not added,'No Entity slot for copies')
                    if added:parts[last_entity+1:last_entity+1]=added
                framed=T.frame(parts) if local_new or local_removes else [cs[0],b''.join(b for _,b in parts)]
                replacement=N.stored_chunks(framed)
                N.need(N.decode_chunked(replacement,decoder)==framed,'Failed payload round-trip')
                expected=[(r.serial,r.raw) for r in N.rows(framed)]
                changes[rec.index]=(replacement,expected);entries[rec.index]=(rec.offset,rec.size)
    N.need(found==targets,'Missing targets')
    N.need(digest(src)==before,'Source archive changed during build')
    # Locate each changed index row using the actual descriptor chain.
    locations={}
    with src.open('rb') as f:
        f.seek(13);at=struct.unpack('<Q',f.read(8))[0]+40;seen=set()
        while at not in (0,2**64-1):
            N.need(at not in seen,'Index descriptor loop');seen.add(at);f.seek(at)
            n,flag,et,nxt,first,last,mt,third=struct.unpack('<IIQQIIQQ',f.read(48))
            for idx in changes:
                if first<=idx<first+n:
                    j=idx-first;entry=et+16*j;meta=mt+188*j
                    f.seek(entry);o,key,size=struct.unpack('<QII',f.read(16));f.seek(meta);ms=struct.unpack('<I',f.read(4))[0]
                    f.seek(o);header=bytearray(f.read(440))
                    N.need((o,size)==entries[idx] and ms==size and header[:8]==b'FILEDATA' and N.u32(header,395)==size,'Unknown metadata layout')
                    locations[idx]=(entry,meta,key,header)
            at=nxt
    N.need(set(locations)==set(changes),'Missing index entries')
    folder=root/('ac1_'+uuid.uuid4().hex);folder.mkdir(parents=True,exist_ok=False)
    dst=folder/src.name;tmp=folder/(src.name+'.part')
    try:
        shutil.copyfile(src,tmp)
        N.need(digest(tmp)==before,'Source copy mismatch')
        with tmp.open('r+b') as f:
            for idx,(replacement,_) in changes.items():
                entry,meta,key,header=locations[idx]
                f.seek(0,2);pos=f.tell();off=(pos+2047)//2048*2048
                f.write(bytes(off-pos));struct.pack_into('<I',header,395,len(replacement));f.write(header);f.write(replacement)
                f.seek(entry);f.write(struct.pack('<QII',off,key,len(replacement)));f.seek(meta);f.write(N.U32.pack(len(replacement)))
            f.seek(0,2);f.write(bytes((-f.tell())%32768))
        with Forge(str(tmp)) as f:
            N.need({r.index:r.name for r in f.records}==names,'Record index changed')
            for r in f.records:
                raw=f.read(r)
                if r.index not in changes:N.need(hashlib.sha256(raw).digest()==hashes[r.index],'Unchanged record changed')
                else:
                    payload,expected=changes[r.index];N.need(raw==payload,'Modified payload mismatch')
                    rr=N.rows(N.decode_chunked(raw,decoder))
                    N.need([(x.serial,x.raw) for x in rr]==expected,'Object readback mismatch')
        N.need(digest(src)==before,'Source changed during build');os.replace(tmp,dst)
    except BaseException:
        shutil.rmtree(folder,ignore_errors=True);raise
    log(f'AC1 build: {len(moves)} transforms, {len(created)} copies, {len(removes)} removals; {len(hashes)-len(changes)} unchanged records')
    return dict(dest=str(dst),verified=True,runtime_verified=False,checks=[f'{len(moves)} transforms, {len(created)} copies, {len(removes)} removals verified by readback',f'{len(hashes)-len(changes)} untouched payload hashes verified','Original archive SHA-256 unchanged'],report=['AC1 experimental build: offline validation only'],warnings=['Not verified in game; no cell relocation, physics rebuild or guidance edits'],created=created,added=created,placed=placed,plugs=[],changed_records=len(changes),unchanged_records=len(hashes)-len(changes))
