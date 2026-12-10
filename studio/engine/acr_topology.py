"""ACR SP same-cell static Entity copy/remove with exact FastLoad round-trips.
Keep filter tables and external link prefixes intact. Never delete resources or
modify a merged carrier, and reject possible outstanding references.
"""
from collections import defaultdict
from copy import deepcopy
import struct
from pathlib import Path
from sp_edit_ids import fresh_pool, hits


def visit(v):
    # Only codec objects and their typed references, never byte buffers.
    from ac3codec import Obj, Ptr, Ref, Handle
    if isinstance(v, Obj):
        yield v
        for x in v.fields.values():yield from visit(x)
        for _,_,_,x in v.dyn or ():yield from visit(x)
    elif isinstance(v, (Ptr, Ref)):
        yield v
        if v.obj is not None:yield from visit(v.obj)
    elif isinstance(v, Handle):yield v
    elif isinstance(v,list) and (not v or not isinstance(v[0],bytes)):
        for x in v:yield from visit(x)


def owned_ids(ent):
    from ac3codec import Obj
    ids=[v.id for v in visit(ent) if isinstance(v,Obj) and v.id!=bytes(4)]
    if len(ids)!=len(set(ids)) or not ids or ids[0]!=ent.id:
        raise ValueError('Ambiguous owned identities in ACR entity')
    return ids


def clone_body(C, root, matrix, fresh):
    from ac3codec import Obj, Ptr, Ref, Handle
    r=deepcopy(root);r.obj.fields['GlobalMatrix']=matrix
    base=C.encode(r); mapping={uid:next(fresh) for uid in owned_ids(r.obj)}
    for v in visit(r.obj):
        if isinstance(v,(Obj,Ref,Handle)) and v.id in mapping:v.id=mapping[v.id]
        if isinstance(v,Ptr) and v.link in mapping:v.link=mapping[v.link]
    # ResetData (the saved state's links to the Entity and its components) is stored as single bytes.
    reset=r.obj.fields.get('ResetData')
    if isinstance(reset,Ptr) and reset.obj is not None:
        for k,x in reset.obj.fields.items():
            if isinstance(x,list) and x and all(isinstance(i,bytes) and len(i)==1 for i in x):
                data=b''.join(x)
                for uid,new in mapping.items():data=data.replace(uid,new)
                reset.obj.fields[k]=[data[i:i+1] for i in range(len(data))]
    result=C.encode(r)
    # All occurrences must be accounted for by typed identity/reference changes.
    expected=bytearray(base)
    for uid,new in mapping.items():
        p=base.find(uid)
        while p>=0:
            if expected[p:p+4]!=uid:raise ValueError('Overlapping UID patterns')
            expected[p:p+4]=new;p=base.find(uid,p+1)
    if bytes(expected)!=result or C.encode(C.decode(result))!=result:
        raise ValueError('Unknown UID occurrence in copied ACR entity')
    return r.obj.id,result


def grid_refs(C,body):
    from ac3codec import Ref
    root=C.decode(body);fields=root.obj.fields
    if C.encode(root)!=body:raise ValueError('GridCellDataBlock not byte-exact')
    refs=fields['Objects'];n=struct.unpack('<I',fields['NumberOfObjectsToActivate'])[0]
    if n>len(refs) or not all(isinstance(x,Ref) and x.obj is None and x.tag!=0 for x in refs):
        raise ValueError('Unknown activated object list')
    return root,refs,n


def update_grid(C,body,removes,adds):
    from ac3codec import Ref
    root,refs,n=grid_refs(C,body)
    active=refs[:n]; resources=refs[n:]
    for uid in removes|set(adds):
        if sum(x.id==uid for x in active)!=1 or any(x.id==uid for x in resources):
            raise ValueError('Entity is not listed exactly once in activated objects')
    result=[]
    for ref in active:
        if ref.id not in removes:result.append(ref)
        result.extend(Ref(ref.tag,ref.extra,uid) for uid in adds.get(ref.id,()))
    root.obj.fields['Objects']=result+resources
    root.obj.fields['NumberOfObjectsToActivate']=struct.pack('<I',len(result))
    data=C.encode(root)
    if C.encode(C.decode(data))!=data:raise ValueError('Grid update failed round-trip')
    return data


def scan(archive,shared,exclude=None):
    from forge import Forge
    from datafile import decompress
    from mapwalk import split_prefix,walk
    from transplant import object_at
    for path in (archive,*shared):
        with Forge(str(path)) as f:
            for rec in f.records:
                raw=f.read(rec)
                if rec.name=='GlobalMetaFile' or rec.size<=8:
                    yield raw;continue
                pairs,payload=split_prefix(raw);plain=decompress(payload)
                yield raw[:4+8*len(pairs)]
                if exclude is None:yield plain;continue
                rows,table=walk(plain);yield table
                for off,size,serial,filt in rows:
                    obj=object_at(plain,off,size)
                    b=exclude(path,rec,obj)
                    if b is not None:yield b


def prepare(archive,shared,copies,removes,C,schema,allowed):
    from forge import Forge
    from datafile import decompress
    from mapwalk import split_prefix,walk,NO_FILTER
    from transplant import object_at
    targets=set(copies)|set(removes);owned={};locations={}
    with Forge(str(archive)) as f:
        for rec in f.records:
            want={uid for uid in targets if allowed[uid][0]==rec.index}
            if not want:continue
            plain=decompress(split_prefix(f.read(rec))[1]);rows,table=walk(plain)
            grid=[]
            for off,size,serial,filt in rows:
                obj=object_at(plain,off,size);body=obj['body'];cn=schema.name_of(obj['type'])
                if cn=='GridCellDataBlock':grid.append(body)
                if cn!='Entity' or body[2:6] not in want:continue
                root=C.decode(body);uid=root.obj.id
                if C.encode(root)!=body or serial!=int.from_bytes(uid,'little') or filt!=NO_FILTER or uid in owned:
                    raise ValueError('Unsupported Entity serial/filter/identity layout')
                owned[uid]=owned_ids(root.obj);locations[uid]=rec.index
            if len(grid)!=1:raise ValueError('Expected exactly one cell grid')
            _,refs,n=grid_refs(C,grid[0])
            if any(sum(r.id==uid for r in refs[:n])!=1 or any(r.id==uid for r in refs[n:]) for uid in want):
                raise ValueError('Target not listed exactly once in activated cell objects')
    if set(owned)!=targets:raise ValueError('Missing topology target')
    doomed={x for u in removes for x in owned[u]}
    if doomed:
        def exclude(path,rec,obj):
            b=obj['body'];cn=schema.name_of(obj['type'])
            if path==archive and cn=='Entity' and b[2:6] in removes and rec.index==locations[b[2:6]]:return None
            if path==archive and cn=='GridCellDataBlock':
                local={u for u in removes if locations[u]==rec.index}
                if local:return update_grid(C,b,local,{})
            return b
        for blob in scan(archive,shared,exclude):
            if hits(blob,doomed):raise ValueError('Another object may reference the removal target; refusing removal')
    total=sum(len(owned[u])*len(specs) for u,specs in copies.items())
    return iter(fresh_pool(total,scan(archive,shared)))


def edit_cell(plain,changes,copies,removes,C,schema,fresh,transform,placed=None):
    from mapwalk import walk,rebuild,object_bytes,NO_FILTER
    from transplant import object_at
    rows,table=walk(plain);out=[];seen=set();created=[];new_by_src=defaultdict(list);grid_slots=[]
    targets=set(changes)|set(copies)|set(removes)
    for off,size,serial,filt in rows:
        obj=object_at(plain,off,size);body=obj['body'];cn=schema.name_of(obj['type'])
        filt=None if filt==NO_FILTER else filt
        uid=body[2:6] if cn=='Entity' and body[:2]==b'\0\1' else None
        if cn=='GridCellDataBlock':grid_slots.append((len(out),obj))
        if uid not in targets:
            out.append((serial,plain[off:off+size],filt));continue
        if uid in seen:raise ValueError('Duplicate target')
        seen.add(uid);root=C.decode(body)
        if C.encode(root)!=body:raise ValueError('Entity not byte-exact')
        if uid in removes:continue
        old=root.obj.fields['GlobalMatrix'];new=changes.get(uid,old)
        moved=deepcopy(root);moved.obj.fields['GlobalMatrix']=new
        encoded=C.encode(moved)
        if encoded != body.replace(old,new,1) or body.count(old)!=1:raise ValueError('Unexpected transform bytes')
        out.append((serial,object_bytes(obj,encoded),filt))
        for spec in copies.get(uid,()):
            matrix=transform(old,spec['matrix'],allow_same=True)
            fresh_uid,encoded=clone_body(C,root,matrix,fresh)
            clone=dict(obj,name=obj['name']+'_RS_'+fresh_uid.hex())
            out.append((int.from_bytes(fresh_uid,'little'),object_bytes(clone,encoded),filt))
            created.append(fresh_uid.hex());new_by_src[uid].append(fresh_uid)
            if placed is not None and spec.get('_library_place'):placed.append(fresh_uid.hex())
    if seen!=targets:raise ValueError('Missing edit targets')
    if copies or removes:
        if len(grid_slots)!=1:raise ValueError('Expected one GridCellDataBlock')
        i,obj=grid_slots[0]
        serial,_,filt=out[i];out[i]=(serial,object_bytes(obj,update_grid(C,obj['body'],removes,new_by_src)),filt)
    if len(out)>65535 or len({s for s,_,_ in out})!=len(out):raise ValueError('Invalid cell directory count or duplicate serial')
    return rebuild(out,table),created
