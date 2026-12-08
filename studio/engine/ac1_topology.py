"""AC1 same-cell static Entity copies/removals, not a general AC1 object codec.
The header and GameStateData reference layouts are verified against the DX9
reflection metadata and the original Paradise static props. Unknown layouts
are rejected; no opaque group, script, shared resource or collision is deleted.
"""
import struct
import ac1_native as N
from sp_edit_ids import fresh_pool, hits


# Measured embedded object headers in AC1 static props. The no-ID classes are
# permitted only with zero UID. No guessed component ids are rewritten.
NESTED = ('Visual','LODSelectorInstance','MeshInstanceData','SubMeshInstanceData',
          'CompiledMeshInstance','InertComponent','RigidBody','CollisionFilterInfo',
          'BoundingVolume','EntityDescriptor','GameStateData')
ZERO_IDS = {'CompiledMeshInstance','CollisionFilterInfo','EntityDescriptor'}
REF_CLASS = b'\x8a\x1a\xc8\xcf'
ENTITY_REF_CLASS = b'\xde\x09\x93\x29'


def identity_slots(row, known_types):
    """Return {UID: [byte offsets]} only for a recognized static layout.

    GameStateData contains references to Entity and its components. Check all
    occurrences of each nonzero identity, including these references, before
    renewing a copy. Reject any other reflected object header in this body.
    """
    b = row.body
    N.need(row.uid and row.serial == int.from_bytes(row.uid,'little'), 'Unknown Entity serial/identity layout')
    N.need(b[73:74] == b'\x03', 'Non-null AC1 hierarchy')
    types = {N.U32.pack(k): v for k,v in known_types.items()}
    found = [(p,types[b[p:p+4]]) for p in range(5,len(b)-3) if b[p:p+4] in types]
    N.need(found and found[0]==(5,'Entity') and all(k in NESTED for _,k in found[1:]), 'Unrecognized inline object type')
    seq = [k for _,k in found]
    N.need(seq.count('Entity')==1 and seq.count('Visual')==1 and seq.count('BoundingVolume')==1 and
           seq.count('EntityDescriptor')==1 and seq.count('GameStateData')==1 and
           seq.count('MeshInstanceData')>=1 and seq.count('SubMeshInstanceData')>=1,
           'Unrecognized static Entity object sequence')
    N.need(seq[-3:]==['BoundingVolume','EntityDescriptor','GameStateData'], 'Unrecognized static tail')
    N.need(seq.count('InertComponent')==seq.count('RigidBody') and seq.count('InertComponent')<=1,'Unrecognized physics layout')
    slots={}; components=[]
    for p,k in found:
        uid=b[p-4:p]
        if k in ZERO_IDS:
            N.need(uid==bytes(4),f'Nonzero UID in {k}')
            continue
        N.need(uid!=bytes(4) and uid not in slots, f'Ambiguous inline {k} UID')
        slots[uid]=[p-4]
        if k in ('Visual','InertComponent'):components.append(uid)
    g=found[-1][0]
    n=N.u32(b,g+4)
    N.need(n==1+len(components) and N.u32(b,g+8)==4+10*n and N.u32(b,g+12)==1, 'Unknown GameStateData reference list')
    for i,uid in enumerate([row.uid,*components]):
        p=g+16+10*i
        N.need(b[p:p+2]==(b'\x01\x41' if i==0 else b'\x01\x01') and b[p+2:p+6]==uid and
               b[p+6:p+10]==(ENTITY_REF_CLASS if i==0 else REF_CLASS), 'Unknown GameStateData link')
        slots[uid].append(p+2)
    for uid, offsets in slots.items():
        actual=[p for p in range(len(b)-3) if b[p:p+4]==uid]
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
    ids=[u for u in ids if u not in removes]+list(copies)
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
