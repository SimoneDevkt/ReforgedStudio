"""Experimental AC1 native editor: bounded rigid transforms, verified archive output.
Copy/remove/move of recognized static layouts anywhere on the map (ac1_cells.py); no physics tree generation.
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
    for name in ('RigidBodyComponent','MultiInertComponent','EntityGroup','GuidanceSystemComponent'):
        N.need(N.find_hash(b,name,73)<0, f'Unsupported component: {name}')
    rb = N.find_hash(b,'RigidBody',73)
    inert = N.find_hash(b,'InertComponent',73)
    count = N.u32(b,74)
    # The visual, then the optional climbing edges (local coordinates) and static collision.
    guidance=N.find_hash(b,'GuidanceSystem',73)
    n=1+(guidance>=0)
    if rb>=0:
        N.need(count==n+1 and inert>max(83,guidance) and rb==inert+17 and b[rb+40:rb+104]==np.eye(4,dtype='<f4').tobytes(), 'Unknown static rigid body layout')
    else:
        N.need(count==n and inert<0, 'Unknown visual-only layout')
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


def bounding(body):
    """Offset of the BoundingVolume's two corners, right before the EntityDescriptor."""
    d=body.rfind(N.U32.pack(N.H('EntityDescriptor')))
    N.need(d>=109 and N.u32(body,d-36)==N.H('BoundingVolume'),'Unknown bounding volume layout')
    return d-32


def set_fake_cell(body,index):
    """FakeCellIndex: the distant stand-in that replaces the entity, one per cell (0xFFFF: none). AC2 has it too:
    there, a copy that kept the index of its first cell came and went."""
    b=bytearray(body);struct.pack_into('<H',b,bounding(body)-14,index)
    return bytes(b)


def center(body):
    """World centre of the bounds: the point that decides the streaming cell (the pivot can be far from the model)."""
    v=struct.unpack_from('<6f',body,bounding(body))
    return tuple(float(N.matrix(body)[3,k])+(v[k]+v[k+3])/2 for k in range(3))


def transform(rec,rr,row,requested):
    """The entity body at a new rigid transform (the authored scale stays).
    The game adds the pivot to the BoundingVolume and does not rotate it: it is the box of the already rotated model
    (read in the running game). Left as it was on a turned entity, the model is culled by a box somewhere else."""
    from native_placement import placement_matrix
    old,p=editable(rec,rr,row)
    new=placement_matrix(old,requested,None,cross=True)
    b=bytearray(row.body); b[9:73]=new.tobytes(); b[p:p+64]=new.T.copy().tobytes()
    turn=np.linalg.inv(old[:3,:3].astype('f8'))@new[:3,:3].astype('f8')
    if not np.allclose(turn,np.eye(3),atol=1e-5):
        q=bounding(row.body); v=np.frombuffer(row.body,'<f4',6,q).astype('f8').reshape(2,3)
        N.need(np.isfinite(v).all(),'Invalid bounding volume')
        box=np.array([[v[i>>k&1,k] for k in range(3)] for i in range(8)])@turn
        b[q:q+24]=np.array([box.min(0),box.max(0)],'<f4').tobytes()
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
    # Native placements reuse an eligible authored instance.
    before=digest(src)
    allowed=eligible(src,decoder)
    placement_specs=req.get('places') or []
    copy_specs=list(req.get('copies') or [])
    outside=[]          # Library models that aren't copies of the map's own objects: built into it (ac1_assets.py)
    if placement_specs:
        import tempfile
        from native_placement import ac1_grid, resolve_places, native_keys
        N.need(exe is not None,'AC1 executable required for native placement')
        from ac1_reflection import scan
        known={h:t['name'] for h,t in scan(exe)['types'].items()}
        stock=[]
        for spec in placement_specs:
            try:native_keys([spec],src,aliases);stock.append(spec)
            except ValueError:outside.append(spec)
        if stock:
            copy_allowed=eligible(src,decoder,known_types=known);grid=ac1_grid(src,decoder)
            with tempfile.TemporaryDirectory() as cache:
                md=N.load(src,cache,log=log,decoder=decoder)
                for spec in stock:
                    try:copy_specs.append(dict(resolve_places([spec],src,md,copy_allowed,grid,aliases,free=True)[0],_library_place=True))
                    except ValueError:outside.append(spec)
    for item in copy_specs:
        N.need(isinstance(item,dict) and not item.get('climb') and not item.get('group') and not item.get('path'),'Unsupported copy request')
        uid=bytes.fromhex(item['uid']);N.need(len(uid)==4,'Invalid copy UID')
        copies[uid].append(item)
    for item in req.get('removes',[]):
        N.need(isinstance(item,str),'Invalid removal request')
        uid=bytes.fromhex(item);N.need(len(uid)==4 and uid not in removes,'Duplicate/invalid removal UID');removes.add(uid)
    N.need(not (set(moves)&removes or set(copies)&removes),'Conflicting edits')
    if copies:
        # A drawn part named after the solid entity at the same place (guardrailwood_Light1, guardrailwood) comes with
        # it: the collision and the climbing edges are there.
        here=defaultdict(list); parts={}
        for rec,rr in N.read_records(src,decoder):
            for r in rr:
                if r.uid not in allowed or r.kind!=N.H('Entity'):continue
                if N.find_hash(r.body,'RigidBody',73)>=0:here[r.body[9:73]].append(r)
                elif r.uid in copies:parts[r.uid]=r
        for uid,part in parts.items():
            for r in here[part.body[9:73]]:
                if not part.name.startswith(r.name+'_'):continue
                for item in copies[uid]:
                    if not any(np.allclose(x['matrix'],item['matrix'],atol=1e-3) for x in copies.get(r.uid,())):
                        copies[r.uid].append({k:v for k,v in item.items() if k!='_library_place'})
                        log(f'{part.name}: copied with {r.name}, its collision')
    targets=set(moves)|set(copies)|removes
    N.need(targets or outside,'No supported AC1 edits')
    N.need(targets<=allowed,'Request contains an unsupported or ambiguous entity; no archive was written')
    slots={};fresh=iter(())
    if copies or removes:
        N.need(exe is not None,'AC1 executable required for static topology edits')
        from ac1_reflection import scan
        known_types={h:t['name'] for h,t in scan(exe)['types'].items()}
        slots,fresh=T.prepare(src,copies,removes,tuple(Path(x).resolve() for x in shared),decoder,known_types,editable)
    changes={};found=set();hashes={};names={};entries={};created=[];placed=[]
    # Where each copy and move goes: its own cell, or the one at its new position with the resources it needs there.
    notes=[]; in_place={}; leaving=set(); arrivals=defaultdict(list); resources=defaultdict(list); relocated=0
    if copies or moves or outside:
        from ac1_cells import Catalog, pick_cell
        catalog=Catalog(src,decoder)

        def settle(rec,rr,r,matrix):
            """-> (target cell record name, transformed body)"""
            nonlocal relocated
            try:
                body=transform(rec,rr,r,matrix)
                if rec.name not in catalog.bounds:
                    return rec.name,body
                tc=pick_cell(rec.name,center(body),catalog.bounds)
            except ValueError as exc:
                raise ValueError(f'{r.name}: {exc}') from exc
            if tc!=rec.name:
                relocated+=1;body=set_fake_cell(body,catalog.fake_cell(tc))
                extra=catalog.closure(N.Row(r.serial,r.kind,r.name,body,r.raw),tc);resources[tc].extend(extra)
                log(f'{r.name}: {rec.name} -> {tc}, {len(extra)} resources')
            return tc,body

        for rec,rr in N.read_records(src,decoder):
            for r in rr:
                if r.uid in moves:
                    tc,body=settle(rec,rr,r,moves[r.uid])
                    N.need(body!=r.body,f'{r.name}: no matrix change')
                    row=T.encode_row(r,body)
                    if tc==rec.name:in_place[r.uid]=row
                    else:leaving.add(r.uid);arrivals[tc].append((*row,r.uid))
                for item in copies.get(r.uid,()):
                    N.need(rec.name in catalog.bounds,f'{r.name}: copy cell is not in the verified world grid')
                    tc,body=settle(rec,rr,r,item['matrix'])
                    uid,body=T.copy_body(r,body,slots[r.uid],fresh)
                    arrivals[tc].append((*T.encode_row(r,body,uid,r.name+'_RS_'+uid.hex()),uid))
                    created.append(uid.hex())
                    if item.get('_library_place'):placed.append(uid.hex())
        if outside:
            from ac1_assets import Assets
            from sp_edit_ids import fresh_pool
            assets=Assets(src,outside,known,catalog,decoder,log)
            ids=iter(fresh_pool(assets.ids_needed(),T.scan_blobs(src,tuple(Path(x).resolve() for x in shared),decoder)))
            new=assets.add_to(arrivals,resources,ids)
            created.extend(new);placed.extend(new);notes.extend(assets.notes)
            log(f'AC1 build: {len(outside)} Library models built as {len(new)} objects')
        # A model drawn by one entity often collides through another one at the same place.
        solid=defaultdict(list); bare={}
        for rec,rr in N.read_records(src,decoder):
            for r in rr:
                if r.kind!=N.H('Entity') or len(r.body)<73:continue
                if any(N.find_hash(r.body,k,73)>=0 for k in ('RigidBody','RigidBodyComponent')):solid[r.body[9:73]].append(r.name)
                elif r.uid in copies:bare[r.uid]=(r.name,r.body[9:73])
        for name,at in bare.values():
            other=solid.get(at)
            if any(name.startswith(o+'_') for o in other or ()):continue    # (copied with it)
            notes.append(f'{name}: no collision of its own'+(f' (in the game it comes from {", ".join(other)}, at the same place: copy that too)' if other else ''))
    from ac1_cells import edit_rows
    gone=removes|leaving
    with Forge(str(src)) as f:
        N.need(f.version==25,'Not a v25 archive')
        for rec in f.records:
            raw=f.read(rec);hashes[rec.index]=hashlib.sha256(raw).digest();names[rec.index]=rec.name
            if rec.name=='GlobalMetaFile':continue
            cs=N.decode_chunked(raw,decoder); rr=N.rows(cs)
            hits=[r.uid for r in rr if r.uid in targets]; here=set(hits)
            N.need(len(hits)==len(here) and not here&found,'Duplicate target');found|=here
            added=arrivals.get(rec.name,()); out=here&gone
            if out or added or here&set(in_place):
                if out or added:
                    framed=T.frame(edit_rows(rr,out,added,resources.get(rec.name,()),in_place))
                else:
                    framed=[cs[0],b''.join(in_place.get(r.uid,(r.serial,r.raw))[1] for r in rr)]
                replacement=N.stored_chunks(framed)
                N.need(N.decode_chunked(replacement,decoder)==framed,'Failed payload round-trip')
                expected=[(r.serial,r.raw) for r in N.rows(framed)]
                changes[rec.index]=(replacement,expected);entries[rec.index]=(rec.offset,rec.size)
    N.need(found==targets and set(arrivals)<=set(names[i] for i in changes),'Missing targets')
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
    for note in notes:log('AC1 build: '+note)
    log(f'AC1 build: {len(moves)} transforms, {len(created)} copies, {len(removes)} removals, {relocated} to another cell; {len(hashes)-len(changes)} unchanged records')
    return dict(dest=str(dst),verified=True,runtime_verified=False,checks=[f'{len(moves)} transforms, {len(created)} copies, {len(removes)} removals verified by readback',f'{len(hashes)-len(changes)} untouched payload hashes verified','Original archive SHA-256 unchanged'],report=['AC1 experimental build: offline validation only'],warnings=notes,created=created,added=created,placed=placed,plugs=[],changed_records=len(changes),unchanged_records=len(hashes)-len(changes))
