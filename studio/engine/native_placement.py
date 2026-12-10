"""Native AC1/ACR stock model placement, without inventing asset serializers.

A placement reuses a byte-exact static entity already resident in the destination
cell. No references are transplanted across streaming cells or game editions.
Grid layout is checked against the actual GridCellDataBlock UID, not just its name.
"""
from pathlib import Path
import re
import struct
import numpy as np

CELL = re.compile(r'^Cell(\d{5})_DataBlock$')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def grid_bounds(layout, levels, ids):
    size, ox, oy, width = layout
    require(0 < size <= 4096 and 0 < width <= 1024 and 0 < levels <= 12
            and width >> (levels-1) > 0, 'Unknown native grid dimensions')
    require(len(ids) == sum((width >> l)**2 for l in range(levels)), 'Grid cell count mismatch')
    out = {}; k = 0
    for level in range(levels):
        w = width >> level; side = size << level
        for j in range(w*w):
            uid = ids[k]; x = ox + j % w * side; y = oy + j // w * side
            if uid != bytes(4):
                out[k] = (uid, (x, y, x + side, y + side))
            k += 1
    return out


def ac1_grid(archive, decoder=None):
    import ac1_native as N
    layouts=[]; partitions=[]; records={}
    for rec, rr in N.read_records(archive, decoder):
        for r in rr:
            if r.kind == N.H('World'):
                p=N.find_hash(r.body,'GridLayout')
                if p>=0 and N.find_hash(r.body,'GridLayout',p+4)<0:
                    size,x,y,_,w=struct.unpack_from('<5i',r.body,p+5)
                    layouts.append((size,x,y,w))
            elif r.kind == N.H('GridPartition'):
                partitions.append(r.body)
            elif r.kind == N.H('GridCellDataBlock') and CELL.fullmatch(rec.name):
                require(rec.name not in records,'Ambiguous GridCellDataBlock')
                records[rec.name]=r.uid
    require(len(layouts)==1 and len(partitions)==1,'Missing or ambiguous AC1 world grid')
    b=partitions[0]; levels,count=struct.unpack_from('<II',b,9);p=17;ids=[]
    require(count <= (len(b)-17)//16,'Truncated grid partition')
    for _ in range(count):
        zero,kind,uid,n=struct.unpack_from('<4I',b,p)
        require(zero==0 and kind==N.H('GridCell') and n <= (len(b)-p-16)//4,'Unknown AC1 GridCell layout')
        ids.append(struct.pack('<I',uid));p+=16+4*n
    require(p+4<=len(b) and p+4+N.u32(b,p)<=len(b),'Truncated grid loading map')
    return match_records(grid_bounds(layouts[0],levels,ids),records)


def acr_grid(archive,schema):
    from forge import Forge
    from datafile import decompress
    from mapwalk import split_prefix,walk
    from transplant import object_at
    from ac3codec import Codec
    C=Codec(schema); worlds=[];records={}
    with Forge(str(archive)) as f:
        for rec in f.records:
            if rec.name=='GlobalMetaFile' or rec.size<=8:continue
            plain=decompress(split_prefix(f.read(rec))[1]);rr,_=walk(plain)
            for off,size,_,_ in rr:
                r=object_at(plain,off,size);kind=schema.name_of(r['type'])
                if kind not in ('World','GridCellDataBlock'):continue
                if kind=='GridCellDataBlock' and not CELL.fullmatch(rec.name):continue
                root=C.decode(r['body'])
                require(C.encode(root)==r['body'],'Native world grid not byte-exact')
                if kind=='World':worlds.append(root.obj)
                else:
                    require(rec.name not in records,'Ambiguous GridCellDataBlock')
                    records[rec.name]=root.obj.id
    require(len(worlds)==1,'Missing or ambiguous ACR World')
    w=worlds[0].fields;g=w['GridLayout'].fields;p=w['Grid'].obj.fields
    layout=tuple(struct.unpack('<i',g[k])[0] for k in ('CellSize','BottomLeftX','BottomLeftY','GridDimensionLevel0'))
    levels=struct.unpack('<I',p['0x9A031B4B'])[0]
    ids=[cell.fields['DataBlock'].id for cell in p['Cells']]
    return match_records(grid_bounds(layout,levels,ids),records)


def match_records(bounds,records):
    out={}
    for name,uid in records.items():
        k=int(CELL.fullmatch(name)[1]);entry=bounds.get(k)
        if entry and uid==entry[0]:out[name]=entry[1]
    require(out,'No verified streaming cell records')
    return out


def within(rect,point):
    return rect is not None and rect[0]<=point[0]<rect[2] and rect[1]<=point[1]<rect[3]


def placement_matrix(old,requested,rect,cross=False):
    """The authored entity and its new pivot must be in the same measured cell.
    No scale changes, reflection, or teleport to a different streaming cell.
    """
    a=np.asarray(old,dtype=np.float64).reshape(4,4);b=np.array(requested,dtype=np.float64,copy=True)
    require(b.shape==(16,) and np.isfinite(b).all(),'Invalid native placement matrix')
    b=b.reshape(4,4)
    require(np.isfinite(a).all() and np.allclose(a[:,3],(0,0,0,1),atol=1e-6)
            and np.allclose(b[:,3],a[:,3],atol=1e-6),'Expected affine placement matrix')
    if cross:
        require(within(rect,b[3,:3]),'Placement outside the target streaming cell')
    else:
        require(within(rect,a[3,:3]) and within(rect,b[3,:3]),
                'Placement outside the template streaming cell: choose a native model already present in the destination cell')
        require(abs(b[3,2]-a[3,2]) <= 32,'Native placement vertical offset exceeds 32 m')
    rel=np.linalg.solve(a[:3,:3],b[:3,:3])
    require(np.allclose(rel@rel.T,np.eye(3),atol=1e-5) and abs(np.linalg.det(rel)-1)<1e-5,
            'Native placement preserves authored scale; only rigid transforms are supported')
    b[:,3]=a[:,3]
    # Recheck after conversion to the exact on-disk float representation.
    b=b.astype('<f4');require(within(rect,b[3,:3]),'Placement rounds outside streaming cell')
    return b


def native_keys(places,archive,aliases=()):
    """Validate frontend placement requests before any writes. Source must be
    the very same map (or its authenticated original/live alias from the caller).
    """
    sources={Path(archive).resolve(),*(Path(x).resolve() for x in aliases)}
    out=[]
    for place in places:
        key=place.get('key','');path,sep,model=key.rpartition('|')
        require(sep and Path(path).resolve() in sources,
                'Native SP placement currently reuses models of the open map only; external model import is not implemented')
        require(re.fullmatch(r'[0-9a-fA-F]{8}(?:#[0-9a-fA-F]{8})?',model) is not None,
                'Native SP placement requires a stock, uncut model UID')
        require(place.get('solid',True) and place.get('climb','native')=='native' and not place.get('group') and not place.get('path'),
                'Native placement preserves authored collision/climb data; generated guidance and custom groups are not supported')
        mesh,_,uid=model.partition('#');out.append((place,bytes.fromhex(mesh),bytes.fromhex(uid) if uid else None))
    return out


def resolve_places(places,archive,md,allowed,bounds,aliases=(),owners=None,crosscell=False):
    """Turn Library placements into actual native copy requests. A mesh UID
    alone is not an entity UID. Select a verified template in the target cell,
    with matching scale and authored collision mode; explicit #UID is strict.
    """
    result=[]
    for spec,mesh,explicit in native_keys(places,archive,aliases):
        requested=np.asarray(spec['matrix'],dtype=np.float64)
        require(requested.shape==(16,) and np.isfinite(requested).all(),'Invalid placement matrix')
        options=[]
        for e in md.entities:
            if e.uid not in allowed or e.group or e.mesh!=mesh or (explicit and e.uid!=explicit):continue
            try:m=placement_matrix(e.matrix,spec['matrix'],bounds.get(e.record))
            except (ValueError,np.linalg.LinAlgError):continue
            # Prefer the nearest valid instance with the native collision.
            distance=float(np.linalg.norm(m[3,:3]-np.asarray(e.matrix).reshape(4,4)[3,:3]))
            options.append((not bool(e.shapes),distance,e.uid,m))
        if not options and crosscell and owners is not None:
            options=cross_options(spec,mesh,explicit,md,allowed,bounds,owners)
        require(options,f"{spec.get('name',mesh.hex())}: no eligible native template in the destination cell with compatible scale/collision")
        opt=min(options,key=lambda x:x[:3]);_,_,uid,m=opt[:4]
        item=dict(uid=uid.hex(),matrix=m.ravel().tolist(),name=spec.get('name',mesh.hex()))
        if len(opt)>4:item['target_cell']=opt[4]
        result.append(item)
    return result


def resource_owners(archive, decoder=None):
    """AC1: {row UID: {record names}} for every data row (read-only)."""
    import collections, ac1_native as N
    out = collections.defaultdict(set)
    for rec, rr in N.read_records(archive, decoder):
        for r in rr:
            out[r.uid].add(rec.name)
    return out


def contains(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def reachable(uids, owners, bounds, target_cell):
    """Heuristic, read-only: is every resource UID held by the target cell record,
    by a coarser measured cell whose rectangle contains the target cell, or by a
    non-cell record? Returns (ok, missing UIDs). Unverified in game: the real
    dependency lists (GridCell dependency IDs) are not decoded yet."""
    rect = bounds.get(target_cell)
    require(rect is not None, 'Unknown target cell')
    missing = []
    for u in uids:
        recs = owners.get(u)
        if not recs:
            missing.append(u); continue    # external (shared archive) or absent
        ok = False
        for name in recs:
            other = bounds.get(name)
            if name == target_cell or other is None or contains(other, rect):
                ok = True; break
        if not ok:
            missing.append(u)
    return not missing, missing


def target_cell(point,bounds):
    """Smallest measured cell rectangle (finest level) holding the XY point."""
    best=None
    for name,r in bounds.items():
        if within(r,point) and (best is None or (r[2]-r[0])<(bounds[best][2]-bounds[best][0])):best=name
    return best


def aabb_inside(entity_matrix,vertices,rect):
    """All eight corners of the mesh's local AABB, transformed, must stay in rect."""
    v=np.asarray(vertices,dtype=np.float64).reshape(-1,3)
    require(len(v)>0,'Template has no geometry bounds')
    lo,hi=v.min(0),v.max(0);m=np.asarray(entity_matrix,dtype=np.float64).reshape(4,4)
    for k in range(8):
        c=np.array([hi[i] if k>>i&1 else lo[i] for i in range(3)])
        w=c@m[:3,:3]+m[3,:3]
        if not within(rect,w):return False
    return True


def cross_options(spec,mesh,explicit,md,allowed,bounds,owners):
    """Experimental cross-cell candidates: target = finest cell holding the new
    pivot; the whole transformed AABB must fit and every resource must pass
    `reachable`. Returns tuples (no_collision,distance,uid,matrix,target_cell)."""
    req=np.asarray(spec['matrix'],dtype=np.float64).reshape(4,4)
    cell=target_cell(req[3,:3],bounds)
    if cell is None:return []
    rect=bounds[cell];out=[]
    for e in md.entities:
        if e.uid not in allowed or e.group or e.mesh!=mesh or (explicit and e.uid!=explicit):continue
        if e.record==cell:continue
        uids=[e.mesh]+[s if isinstance(s,bytes) else s[0] for s in e.shapes if s]
        if not reachable(uids,owners,bounds,cell)[0]:continue
        try:
            m=placement_matrix(e.matrix,spec['matrix'],rect,cross=True)
            ent=md.meshes.get(e.mesh)
            if ent is None or not aabb_inside(m,ent[1],rect):continue
        except (ValueError,np.linalg.LinAlgError):continue
        d=float(np.linalg.norm(m[3,:3]-np.asarray(e.matrix).reshape(4,4)[3,:3]))
        out.append((not bool(e.shapes),d,e.uid,m,cell))
    return out
