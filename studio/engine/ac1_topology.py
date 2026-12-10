"""AC1 same-cell static Entity copies/removals, not a general AC1 object codec.
The header and GameStateData reference layouts are verified against the DX9
reflection metadata and the original Paradise static props. Unknown layouts
are rejected; no opaque group, script, shared resource or collision is deleted.
"""
import struct
import numpy as np
import ac1_native as N
from sp_edit_ids import fresh_pool, hits


# Measured embedded object headers in AC1 static props. The no-ID classes are
# permitted only with zero UID. No guessed component ids are rewritten.
NESTED = ('Visual','LODSelectorInstance','MeshInstanceData','SubMeshInstanceData','SubMeshAOData',
          'CompiledMeshInstance','GuidanceSystem','GuidanceObject','EdgeFilter','Partitioner','PartNode','InertComponent','RigidBody','CollisionFilterInfo',
          'BoundingVolume','EntityDescriptor','GameStateData')
ZERO_IDS = {'GuidanceObject','PartNode','CompiledMeshInstance','CollisionFilterInfo','EntityDescriptor'}
REF_CLASS = b'\x8a\x1a\xc8\xcf'
ENTITY_REF_CLASS = b'\xde\x09\x93\x29'


def typed_headers(b, known_types):
    """[(offset, class name)] of every known class hash in b, at any alignment, from byte 5."""
    a=np.frombuffer(b,np.uint8)[5:].astype(np.uint32)
    if len(a)<4:return []
    v=a[:-3]|a[1:-2]<<8|a[2:-1]<<16|a[3:]<<24
    keys=np.sort(np.fromiter(known_types,np.uint32,len(known_types)))
    at=np.minimum(np.searchsorted(keys,v),len(keys)-1)
    return [(int(p)+5,known_types[int(v[p])]) for p in np.flatnonzero(keys[at]==v)]


def occurrences(b, pattern):
    out=[]; p=b.find(pattern)
    while p>=0:
        out.append(p); p=b.find(pattern,p+1)
    return out


def drop_ao_payload(b, found):
    """SubMeshAOData: UID, class, u32 n, n ambient-occlusion bytes, then one byte and a UID of the next
    object (4,954/4,954 in Masyaf). It is owned by the SubMeshInstanceData right before it. The bytes are
    opaque: a class hash that appears inside them is not an object."""
    out=[]; skip=0
    for p,k in found:
        if p<skip:continue
        if k=='SubMeshAOData':
            N.need(out and out[-1][1]=='SubMeshInstanceData' and b[p-5]==0 and p+8<=len(b),'Unknown SubMeshAOData owner')
            skip=p+8+N.u32(b,p+4)
            N.need(skip+9<=len(b),'Truncated SubMeshAOData')
        out.append((p,k))
    for (p,k),(q,kk) in zip(out,out[1:]):
        if k=='SubMeshAOData':
            N.need(q==p+8+N.u32(b,p+4)+5 and kk in ('CompiledMeshInstance','SubMeshInstanceData'),'Unknown SubMeshAOData layout')
    return out


def identity_slots(row, known_types):
    """Return {UID: [byte offsets]} only for a recognized static layout.

    GameStateData contains references to Entity and its components. Check all
    occurrences of each nonzero identity, including these references, before
    renewing a copy. Reject any other reflected object header in this body.
    """
    b = row.body
    N.need(row.uid and row.serial == int.from_bytes(row.uid,'little'), 'Unknown Entity serial/identity layout')
    N.need(b[73:74] == b'\x03', 'Non-null AC1 hierarchy')
    found = typed_headers(b,known_types)
    found = drop_ao_payload(b,found)
    N.need(found and found[0]==(5,'Entity') and all(k in NESTED for _,k in found[1:]), 'Unrecognized inline object type')
    seq = [k for _,k in found]
    N.need(seq.count('Entity')==1 and seq.count('Visual')==1 and seq.count('BoundingVolume')==1 and
           seq.count('EntityDescriptor')==1 and seq.count('GameStateData')==1 and
           seq.count('MeshInstanceData')>=1 and seq.count('SubMeshInstanceData')>=1,
           'Unrecognized static Entity object sequence')
    N.need(seq[-3:]==['BoundingVolume','EntityDescriptor','GameStateData'], 'Unrecognized static tail')
    N.need(seq.count('InertComponent')==seq.count('RigidBody') and seq.count('InertComponent')<=1,'Unrecognized physics layout')
    guides=[p for p,k in found if k=='GuidanceSystem']
    N.need(len(guides)<=1 and all(seq.count(k)==len(guides) for k in ('EdgeFilter','Partitioner')),'Unrecognized climbing layout')
    objects=[p for p,k in found if k=='GuidanceObject']
    if guides:
        p=guides[0]
        N.need(objects==[p+13+53*i for i in range(N.u32(b,p+5))],'Unrecognized climbing edges')
    else:
        N.need(not objects and 'PartNode' not in seq,'Climbing edges without a GuidanceSystem')
    slots={}; components=[]
    for p,k in found:
        uid=b[p-4:p]
        if k in ZERO_IDS:
            N.need(uid==bytes(4),f'Nonzero UID in {k}')
            continue
        N.need(uid!=bytes(4) and uid not in slots, f'Ambiguous inline {k} UID')
        slots[uid]=[p-4]
        if k in ('Visual','GuidanceSystem','InertComponent'):components.append(uid)
    g=found[-1][0]
    n=N.u32(b,g+4)
    N.need(n==1+len(components) and N.u32(b,g+8)==4+10*n and N.u32(b,g+12)==1, 'Unknown GameStateData reference list')
    for i,uid in enumerate([row.uid,*components]):
        p=g+16+10*i
        N.need(b[p:p+2]==(b'\x01\x41' if i==0 else b'\x01\x01') and b[p+2:p+6]==uid and
               b[p+6:p+10]==(ENTITY_REF_CLASS if i==0 else REF_CLASS), 'Unknown GameStateData link')
        slots[uid].append(p+2)
    # The rigid body names the GuidanceSystem of its entity.
    bodies=[p for p,k in found if k=='RigidBody']
    if guides and bodies:
        uid=b[guides[0]-4:guides[0]]
        if b[bodies[0]+109:bodies[0]+113]==uid:slots[uid].append(bodies[0]+109)
    for uid, offsets in slots.items():
        actual=occurrences(b,uid)
        N.need(sorted(offsets)==actual, 'Ambiguous embedded identity/reference bytes')
    return slots


def copy_body(row, body, slots, fresh):
    b=bytearray(body); mapping={old:next(fresh) for old in slots}
    for old, offsets in slots.items():
        for p in offsets:
            N.need(b[p:p+4]==old, 'Identity bytes changed during transform')
            b[p:p+4]=mapping[old]
    return mapping[row.uid],bytes(b)


def encode_row(row, body, uid=None, name=None):
    name = row.name if name is None else name
    nb=name.encode('latin1'); bs=N.u32(row.raw,4)+len(body)-len(row.body)
    serial=row.serial if uid is None else int.from_bytes(uid,'little')
    return serial,struct.pack('<III',row.kind,bs,len(nb))+nb+body


def grid_row(row, removes, copies):
    ids=N.cell_objects(row)
    N.need(all(ids.count(u)==1 for u in removes), 'Invalid removal membership')
    # Every stock list is in ascending UID order (Paradise, Masyaf, Acre).
    ids=sorted([u for u in ids if u not in removes]+list(copies),key=lambda u:N.u32(u,0))
    N.need(len(ids)==len(set(ids)), 'Ambiguous cell membership')
    return encode_row(row,row.body[:9]+N.U32.pack(len(ids))+b''.join(ids))


def frame(rows):
    N.need(len(rows)<=65535,'Cell object count exceeds directory capacity')
    N.need(len({s for s,_ in rows})==len(rows),'Duplicate object serial in modified cell')
    return [struct.pack('<H',len(rows))+b''.join(struct.pack('<II',s,len(b)) for s,b in rows), b''.join(b for _,b in rows)]


def scan_blobs(archive, shared, decoder, exclude=None):
    from forge import Forge
    for path in (archive,*shared):
        with Forge(str(path)) as f:
            for rec in f.records:
                raw=f.read(rec)
                if rec.name=='GlobalMetaFile':
                    yield raw;continue
                chunks=N.decode_chunked(raw,decoder)
                if exclude is None:
                    yield chunks[0];yield chunks[1]
                else:
                    for row in N.rows(chunks):
                        b=exclude(path,rec,row)
                        if b is not None:yield b


def prepare(archive, copies, removes, shared, decoder, known_types, editable):
    targets=set(copies)|set(removes); slots={}; locations={}
    for rec,rr in N.read_records(archive,decoder):
        for row in rr:
            if row.uid not in targets or row.kind!=N.H('Entity'):continue
            N.need(row.uid not in slots,'Ambiguous topology target')
            editable(rec,rr,row)
            slots[row.uid]=identity_slots(row,known_types);locations[row.uid]=rec.index
    N.need(set(slots)==targets,'Missing topology target')
    # Refuse removal if even a possible reference to any owned identity is
    # found outside its own row or the one cell membership entry.
    doomed={x for uid in removes for x in slots[uid]}
    if doomed:
        def excluded(path,rec,row):
            if path==archive and row.uid in removes and rec.index==locations[row.uid]:return None
            if path==archive and row.kind==N.H('GridCellDataBlock'):
                ids=N.cell_objects(row)
                local={u for u in removes if locations[u]==rec.index}
                return row.body[:13]+b''.join(u for u in ids if u not in local)
            return row.raw
        for blob in scan_blobs(archive,shared,decoder,excluded):
            N.need(not hits(blob,doomed),'Another object may reference the removal target; refusing removal')
    total=sum(len(slots[uid])*len(specs) for uid,specs in copies.items())
    fresh=iter(fresh_pool(total,scan_blobs(archive,shared,decoder)))
    return slots,fresh
