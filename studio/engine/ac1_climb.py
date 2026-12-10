"""Read AC1 authored guidance (PC v25). No geometry or collision rewriting.
Format cross-checked against AC1-Movement-Rewritten (MIT, Banned445),
src/assets/world.rs, and the original Flashback_Paradise archive.
"""
from collections import Counter
import struct
import numpy as np
import ac1_native as N

# AC1 beam=2, Studio beam=14. Preserve other AC1 types (generic overlay).
def guidance(body):
    p = N.find_hash(body, 'GuidanceSystem', 73)
    if p < 0:
        return []
    N.need(p+9 <= len(body), 'Truncated GuidanceSystem')
    active = body[p+4]
    count = N.u32(body,p+5)
    q = p+9
    N.need(active in (0,1) and q+53*count+4 <= len(body), 'Invalid guidance count')
    edges=[]
    for _ in range(count):
        N.need(N.u32(body,q+4)==N.H('GuidanceObject'), 'Invalid guidance object')
        enabled,kind,a,b=struct.unpack_from('<BIII',body,q+8)
        n=np.array(struct.unpack_from('<8f',body,q+21),dtype=np.float64).reshape(2,4)[:,:3]
        N.need(enabled in (0,1) and 0<=kind<=8 and np.isfinite(n).all(), 'Invalid guidance edge')
        edges.append((enabled,kind,a,b,n));q+=53
    coords=N.u32(body,q);q+=4
    end=q+2*coords
    N.need(coords%3==0 and end+8<=len(body) and N.u32(body,end+4)==N.H('EdgeFilter'), 'Invalid guidance coordinate array')
    pts=np.frombuffer(body[q:end],'<u2').astype(np.float64).reshape(-1,3)*.005-163.84
    N.need(all(max(a,b)<len(pts) and max(a,b)<=0x1fff for _,_,a,b,_ in edges), 'Invalid guidance indices')
    return [(kind,pts[a],pts[b],n) for enabled,kind,a,b,n in edges if active and enabled and kind]


STUDIO = {1: 1, 2: 14, 4: 4}        # ledge, beam, pole: the types the other games have too


def edges_of(archive,uids,decoder=None):
    """{uid: [(a, b, normal, normal, Studio's type)]}: the climbing edges objects of a map hold, in their own frame."""
    from ac1_groups import expand
    out={}
    for rec,rr in N.read_records(archive,decoder):
        for r in expand(rr):
            if r.uid in uids and r.uid not in out and r.kind==N.H('Entity') and N.find_hash(r.body,'GuidanceSystem',73)>=0:
                try:out[r.uid]=[(a,b,n[0],n[1],STUDIO[k]) for k,a,b,n in guidance(r.body) if k in STUDIO]
                except (ValueError,struct.error):continue
    return out


def climb_data(archive,decoder=None):
    rows=[(rec.name,r) for rec,rr in N.read_records(archive,decoder) for r in rr]
    skipped=Counter();rows=N.unique_rows(rows,skipped)
    entities=[r for _,r in rows if r.kind==N.H('Entity')]
    for _,r in rows:
        if r.kind==N.H('EntityGroup'):
            entities.extend(N.group_members(r))
    seen=set();edges=[];owners=[];kinds=Counter();systems=0
    for r in entities:
        if r.uid is None or r.uid in seen:continue
        seen.add(r.uid)
        if N.find_hash(r.body,'GuidanceSystem',73)<0:continue
        try:
            m=N.matrix(r.body).astype(np.float64)
            gs=guidance(r.body)
            normal_matrix=np.linalg.inv(m[:3,:3]).T
            pending=[]
            for k,a,b,n in gs:
                a=a@m[:3,:3]+m[3,:3];b=b@m[:3,:3]+m[3,:3]
                n=n@normal_matrix
                n/=np.maximum(np.linalg.norm(n,axis=1,keepdims=True),1e-12)
                h=n[np.argmin(abs(n[:,2])),:2];h=h/max(np.linalg.norm(h),1e-12)
                pending.append([*map(float,a),*map(float,b),14 if k==2 else k,*map(float,h)])
            N.need(all(np.isfinite(e).all() for e in pending),'Nonfinite world guidance')
        except (ValueError,struct.error,np.linalg.LinAlgError) as e:
            skipped[str(e)]+=1;continue
        systems+=1;edges.extend(pending);owners.extend([r.uid.hex()]*len(pending));kinds.update(e[6] for e in pending)
    # No-climb classification is not yet decoded; don't claim it was inspected.
    return dict(edges=edges,owners=owners,noclimb={},members={},skipped=dict(skipped),
                counts=dict(edges=len(edges),kinds={str(k):v for k,v in sorted(kinds.items())},systems=systems,collision_triangles=0,noclimb_triangles=0))
