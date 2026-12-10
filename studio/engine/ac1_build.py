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
    N.need(len(grids)==1 and N.cell_objects(grids[0]).count(getattr(row,'group',row.uid))==1, 'Unknown cell membership')
    b = row.body
    old = N.matrix(b)
    N.need(len(b)>83 and N.find_hash(b,'Visual',73)==83 and b[87:88]==b'\x01', 'Unknown Visual layout')
    for name in ('MultiInertComponent','EntityGroup','GuidanceSystemComponent'):
        N.need(N.find_hash(b,name,73)<0, f'Unsupported component: {name}')
    inert = N.find_hash(b,'InertComponent',73)
    rb = N.find_hash(b,'RigidBody',max(inert,73))
    moving = b.count(N.U32.pack(N.H('RigidBodyComponent')),73)
    extra = moving+sum(b.count(N.U32.pack(N.H(k)),73) for k in ('Ambient3dSoundComponent','SearchPositionComponent'))
    count = N.u32(b,74)-extra
    # The visual, then the optional climbing edges (local coordinates) and static collision.
    guidance=N.find_hash(b,'GuidanceSystem',73)
    n=1+(guidance>=0)
    if inert>=0 or rb>=0 and not moving:
        N.need(count==n+1 and rb>=0 and inert>max(83,guidance) and rb==inert+17 and b[rb+40:rb+104]==np.eye(4,dtype='<f4').tobytes(), 'Unknown static rigid body layout')
    else:
        N.need(count==n and inert<0, 'Unknown visual-only layout')
    if extra:
        p=frames(b,old)[1][-1]
    else:
        t=old.T.copy().tobytes(); p=b.find(t,73)
        N.need(p>=73 and b.find(t,p+1)<0 and b.count(old.tobytes())==1,'Unknown or ambiguous secondary matrix')
    desc=N.find_hash(b,'EntityDescriptor',73)
    N.need(desc>=0 and desc<p,'Unknown descriptor layout')
    return old,p


def frames(b,old):
    """(offsets of the world matrix, of its transposed copies) in an object with sounds or a moving body, which repeat
    it. The object's position must turn up nowhere else: a part that kept it wouldn't come along."""
    def find(pat):
        out=[]; p=b.find(pat)
        while p>=0:out.append(p);p=b.find(pat,p+1)
        return out
    plain,turned=find(old.tobytes()),find(old.T.copy().tobytes())
    at=old[3,:3]; k=int(np.argmax(np.abs(at)))
    N.need(abs(at[k])>2 and plain[:1]==[9] and turned,'Unknown matrix layout')
    known={p+48+4*k for p in plain}|{p+16*k+12 for p in turned}
    for o in range(4):
        v=np.frombuffer(b,'<f4',(len(b)-o)//4,o)
        with np.errstate(invalid='ignore'):
            hits=np.flatnonzero(np.abs(v-at[k])<.01)
        N.need({int(i)*4+o for i in hits}<=known,'A part holds its own position')
    return plain,turned


def eligible(archive,decoder=None,known_types=None,member_types=None):
    """The objects that can be edited. member_types (the game's class names): the ones inside groups too."""
    counts=Counter(); good=set(); embedded=Counter(); inside=set()
    for rec,rr in N.read_records(archive,decoder):
        for row in rr:
            if row.kind==N.H('EntityGroup'):
                embedded.update(e.uid for e in N.group_members(row))
                if member_types is not None:
                    from ac1_groups import members
                    for m in members(row):
                        try:editable(rec,rr,m)
                        except (ValueError,struct.error):continue
                        inside.add(m.uid)
            if row.uid is not None: counts[row.uid]+=1
            if row.kind!=N.H('Entity'):continue
            try:
                editable(rec,rr,row)
                if known_types is not None:
                    from ac1_topology import identity_slots
                    identity_slots(row,known_types)
            except (ValueError,struct.error):continue
            good.add(row.uid)
    return {u for u in good if counts[u]==1 and u not in embedded}|{u for u in inside if counts[u]==0 and embedded[u]==1}


def limits(archive,shared=(),exe=None,decoder=None):
    """{uid hex: {'remove': why it can't be removed, 'copy': why it can't be copied}} of the objects that can be edited."""
    import ac1_topology as T
    from ac1_cells import Catalog, stuck_alone
    from ac1_groups import expand
    from ac1_reflection import scan
    archive=Path(archive).resolve(); shared=tuple(Path(x).resolve() for x in shared)
    types={h:t['name'] for h,t in scan(exe)['types'].items()}
    allowed=eligible(archive,decoder,member_types=types)
    slots,locations,out={},{},{}
    def say(uid,what,why):out.setdefault(uid.hex(),{}).setdefault(what,why)
    for rec,rr in N.read_records(archive,decoder):
        for r in expand(rr):
            if r.uid not in allowed or r.kind!=N.H('Entity') or r.uid in slots:continue
            slots[r.uid]=T.owned(r,types);locations[r.uid]=rec.index
            try:T.identity_slots(r,types)
            except (ValueError,struct.error):say(r.uid,'copy','it has parts that can not be copied yet')
    why,_=T.removal_census(archive,shared,decoder,locations,slots,set(slots),alone=True)
    for uid,x in why.items():say(uid,'remove',x)
    for uid,name in stuck_alone(Catalog(archive,decoder),set(slots),shared).items():say(uid,'remove',f'{name} uses its model')
    return out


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
    b=bytearray(row.body); plain,turned=[9],[p]
    if any(N.find_hash(row.body,k,73)>=0 for k in ('RigidBodyComponent','Ambient3dSoundComponent','SearchPositionComponent')):plain,turned=frames(row.body,old)
    for q in plain:b[q:q+64]=new.tobytes()
    for q in turned:b[q:q+64]=new.T.copy().tobytes()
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
    notes=[]
    for k in ('groups','regions','sculpts','routes','nav_areas','climbable','climbable_outside','map_settings','spawns','boundaries'):
        if req.get(k):notes.append(f'{k.replace("_"," ")}: not supported in AC1, left out')
    moves={}
    for m in req.get('moves',[]):
        uid=bytes.fromhex(m['uid']);N.need(len(uid)==4 and uid not in moves,'Duplicate or invalid UID')
        moves[uid]=m['matrix']
    from collections import defaultdict
    import ac1_topology as T
    copies=defaultdict(list); removes=set()
    # Native placements reuse an eligible authored instance.
    before=digest(src)
    types=None
    if exe is not None:
        from ac1_reflection import scan
        types={h:t['name'] for h,t in scan(exe)['types'].items()}
    allowed=eligible(src,decoder,member_types=types)
    from ac1_groups import expand, members, rebuild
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
                    try:
                        # (its size apart: the template is looked for at its own)
                        m=np.array(spec['matrix'],'f8').reshape(4,4);size=float(np.cbrt(np.linalg.det(m[:3,:3])))
                        if not .05<=size<=20:raise ValueError('Size out of range')
                        m[:3,:3]/=size
                        got=dict(resolve_places([dict(spec,matrix=m.ravel().tolist())],src,md,copy_allowed,grid,aliases,free=True)[0],_library_place=True)
                        m=np.array(got['matrix'],'f8').reshape(4,4);m[:3,:3]*=size;got['matrix']=m.ravel().tolist()
                        copy_specs.append(got)
                    except ValueError:outside.append(spec)
    for item in copy_specs:
        N.need(isinstance(item,dict),'Unsupported copy request')
        if item.get('climb') not in (None,'','native'):notes.append(f"{item.get('name',item['uid'])}: the copy climbs as its original")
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
    targets=set(moves)|set(copies)|removes; skipped={}        # uid -> why it isn't moved or copied
    N.need(targets or outside,'No supported AC1 edits')
    stay={u:'not an object AC1 editing supports' for u in removes-allowed}      # uid -> why it isn't removed
    removes-=set(stay); targets-=set(stay)
    for uid in targets-allowed:
        skipped[uid]='not an object AC1 editing supports';moves.pop(uid,None);copies.pop(uid,None)
    targets&=allowed
    slots={};fresh=iter(());nav=set()
    if copies or removes:
        N.need(exe is not None,'AC1 executable required for static topology edits')
        from ac1_reflection import scan
        known_types={h:t['name'] for h,t in scan(exe)['types'].items()}
        slots,fresh,why,nav=T.prepare(src,copies,removes,tuple(Path(x).resolve() for x in shared),decoder,known_types,editable)
        for uid in set(why)&set(copies):skipped[uid]=f'it can not be copied: {why.pop(uid)}';del copies[uid]
        stay.update(why); removes-=set(why); targets=set(moves)|set(copies)|removes
    # The objects inside groups: their group is the row that changes.
    inside={}; group_moves=defaultdict(dict); group_rows={}
    for rec,rr in N.read_records(src,decoder):
        for r in rr:
            for m in members(r):
                if m.uid in targets:inside[m.uid]=r.uid;group_rows[r.uid]=r
    changes={};found=set();hashes={};names={};entries={};created=[];placed=[]
    # Where each copy and move goes: its own cell, or the one at its new position with the resources it needs there.
    in_place={}; leaving=set(); arrivals=defaultdict(list); resources=defaultdict(list); relocated=0
    if copies or moves or outside:
        from ac1_cells import Catalog, pick_cell
        catalog=Catalog(src,decoder)
        import ac1_scale
        # (a resized one: its meshes, their levels of detail, its collision)
        resized=list(moves.values())+[item['matrix'] for items in copies.values() for item in items]
        resized=sum(abs(np.linalg.det(np.array(m,'f8').reshape(4,4)[:3,:3])-1)>1e-3 for m in resized if len(m)==16)
        if resized:
            from sp_edit_ids import fresh_pool
            N.need(types is not None,'AC1 executable required to resize objects')
            pool=fresh_pool(24*resized,T.scan_blobs(src,tuple(Path(x).resolve() for x in shared),decoder))
            scaler=ac1_scale.Scaler(catalog,types,iter(pool),tuple(Path(x) for x in shared))

        def shaped(rec,rr,r,matrix):
            """-> (body at a matrix, the resources its size takes)"""
            rigid,size=ac1_scale.split(N.matrix(r.body),matrix)
            body=transform(rec,rr,r,rigid.ravel())
            return (body,[]) if size==1 else scaler.entity(body,size)

        def settle(rec,rr,r,matrix):
            """-> (target cell record name, transformed body)"""
            nonlocal relocated
            try:
                body,made=shaped(rec,rr,r,matrix)
                if rec.name not in catalog.bounds:
                    N.need(not made,'it can not be resized here')
                    return rec.name,body
                tc=pick_cell(rec.name,center(body),catalog.bounds)
            except (ValueError,np.linalg.LinAlgError,struct.error) as exc:
                raise ValueError(str(exc)) from exc
            for x in made:
                resources[tc].append(x);resources[tc].extend(catalog.closure(x,tc))
            if tc!=rec.name:
                relocated+=1;body=set_fake_cell(body,catalog.fake_cell(tc))
                extra=catalog.closure(N.Row(r.serial,r.kind,r.name,body,r.raw),tc);resources[tc].extend(extra)
                log(f'{r.name}: {rec.name} -> {tc}, {len(extra)} resources')
            return tc,body

        for rec,rr in N.read_records(src,decoder):
            for r in expand(rr):
                if r.uid in moves and r.uid in inside:
                    try:body,made=shaped(rec,rr,r,moves[r.uid])
                    except (ValueError,np.linalg.LinAlgError,struct.error) as exc:skipped[r.uid]=str(exc);continue
                    for x in made:
                        resources[rec.name].append(x);resources[rec.name].extend(catalog.closure(x,rec.name))
                    group_moves[r.group][r.uid]=body            # (it stays in its group's cell)
                elif r.uid in moves:
                    try:tc,body=settle(rec,rr,r,moves[r.uid])
                    except ValueError as exc:skipped[r.uid]=str(exc);continue
                    row=T.encode_row(r,body)
                    if tc==rec.name:in_place[r.uid]=row
                    else:leaving.add(r.uid);arrivals[tc].append((*row,r.uid))
                for item in copies.get(r.uid,()):
                    if rec.name not in catalog.bounds:skipped[r.uid]='it is not in a streaming cell';continue
                    try:tc,body=settle(rec,rr,r,item['matrix'])
                    except ValueError as exc:skipped[r.uid]=f'a copy: {exc}';continue
                    mine=slots[r.uid]
                    if len(body)!=len(r.body):              # (resized climbing edges move what follows them)
                        mine=T.identity_slots(N.Row(r.serial,r.kind,r.name,body,r.raw),types)
                    uid,body=T.copy_body(r,body,mine,fresh)
                    arrivals[tc].append((*T.encode_row(r,body,uid,r.name.replace('/','_')+'_RS_'+uid.hex()),uid))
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
        for uid in skipped:
            if uid not in in_place and uid not in leaving and not any(uid in g for g in group_moves.values()):moves.pop(uid,None)
        targets=set(moves)|set(copies)|removes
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
    from ac1_cells import edit_rows, rescue
    if removes and not (copies or moves or outside):
        from ac1_cells import Catalog
        catalog=Catalog(src,decoder)
    while True:
        # Each changed group as it will be; one left empty goes with its last object.
        lost=defaultdict(set)
        for uid in removes:
            if uid in inside:lost[inside[uid]].add(uid)
        gone={u for u in removes if u not in inside}|leaving
        for g in set(lost)|set(group_moves):
            body=rebuild(group_rows[g].body,group_moves.get(g,{}),lost.get(g,()))
            if body is None:gone.add(g);in_place.pop(g,None)
            else:in_place[g]=T.encode_row(group_rows[g],body)
        for g in group_rows:
            if g not in lost and g not in group_moves:in_place.pop(g,None)
        if not removes and not leaving:break
        stuck=rescue(catalog,gone,arrivals,resources,in_place,tuple(Path(x) for x in shared),set(lost))
        for g in set(stuck)&set(lost):            # (a group: the objects that were to leave it)
            stuck.update((uid,stuck[g]) for uid in lost[g]);del stuck[g]
        for uid in set(stuck)&leaving:
            raise ValueError(f'{uid.hex()}: can not leave its cell, {stuck[uid]} uses its model')
        if not stuck:break
        stay.update((uid,f'{name} uses its model') for uid,name in stuck.items())
        removes-=set(stuck); targets-=set(stuck)
    if stay or skipped:
        called={r.uid:r.name for _,rr in N.read_records(src,decoder) for r in expand(rr) if r.uid in stay or r.uid in skipped}
        for uid,reason in sorted(skipped.items()):notes.append(f'{called.get(uid,uid.hex())}: left as it was ({reason})')
        for uid,reason in sorted(stay.items()):notes.append(f'{called.get(uid,uid.hex())}: not removed ({reason})')
    if nav&removes:notes.append(f'{len(nav&removes)} removed objects are named by the navigation mesh: people still walk as if they were there')
    edited=set(lost)|set(group_moves)
    N.need(in_place or leaving or gone or arrivals or edited,'Nothing left to build. '+'; '.join(notes))
    targets={u for u in targets if u not in inside}|edited|{u for u in copies if u not in inside}
    with Forge(str(src)) as f:
        N.need(f.version==25,'Not a v25 archive')
        for rec in f.records:
            raw=f.read(rec);hashes[rec.index]=hashlib.sha256(raw).digest();names[rec.index]=rec.name
            if rec.name=='GlobalMetaFile':continue
            cs=N.decode_chunked(raw,decoder); rr=N.rows(cs)
            hits=[r.uid for r in rr if r.uid in targets]; here=set(hits)
            N.need(len(hits)==len(here) and not here&found,'Duplicate target');found|=here
            added=arrivals.get(rec.name,()); out=here&gone
            if out or added or rec.name in resources or here&(set(in_place)|edited):
                if out or added or rec.name in resources or here&edited:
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
