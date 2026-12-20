"""AC1 Director's Cut v25 reader, measured on LoadingRoom2, Assassination_Talal and Flashback_Paradise (DX9 PC).
No AC2 layout assumptions. Unknown objects are preserved as opaque data.
"""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import hashlib
import os
import struct
import zlib
import numpy as np

U32 = struct.Struct('<I')
MAGIC = 0x57fbaa33
CHUNK_VERSION = 0x1004fa99
H = lambda name: zlib.crc32(name.encode('ascii'))


def u32(data, off):
    return U32.unpack_from(data, off)[0]


def need(ok, message):
    if not ok:
        raise ValueError(message)


def decode_chunked(raw, decoder=None):
    """AC1 has no external-link count before its LZO1X chunks."""
    if decoder is None:
        from datafile import lzo1x_block as decoder
    p = 0
    chunks = []
    while p < len(raw):
        need(p + 17 <= len(raw), 'Truncated AC1 chunk')
        magic, version, one, codec, block, count = struct.unpack_from('<IIHBIH', raw, p)
        need((magic, version, one, codec) == (MAGIC, CHUNK_VERSION, 1, 1), 'Unknown AC1 chunk format')
        table = p + 17
        p = table + 4 * count
        need(count > 0 and p <= len(raw), 'Bad AC1 block table')
        out = []
        for i in range(count):
            size, packed = struct.unpack_from('<HH', raw, table + i*4)
            need(p+4+packed <= len(raw), 'Truncated AC1 block')
            checksum = u32(raw,p)
            b = raw[p+4:p+4+packed]
            p += 4+packed
            need(zlib.adler32(b,0)==checksum, 'Bad AC1 Adler32')
            if packed == size:
                out.append(b)
            else:
                plain, used = decoder(b,size)
                need(len(plain)==size and used==packed, 'Bad LZO1X extent')
                out.append(plain)
        chunks.append(b''.join(out))
    need(len(chunks)==2, 'Expected AC1 directory and data chunks')
    return chunks


@dataclass(frozen=True)
class Row:
    serial: int
    kind: int
    name: str
    body: bytes
    raw: bytes
    @property
    def uid(self):
        return self.body[1:5] if len(self.body)>=9 and self.body[0]==0 and u32(self.body,5)==self.kind else None


def rows(chunks):
    head, body = chunks
    need(len(head)>=2, 'Missing AC1 directory')
    n = struct.unpack_from('<H',head)[0]
    need(len(head)==2+8*n, 'AC1 directory length mismatch')
    p=0
    result=[]
    for i in range(n):
        serial,size=struct.unpack_from('<II',head,2+8*i)
        need(size>=12 and p+size<=len(body),'Bad AC1 object extent')
        raw=body[p:p+size]
        kind,bs,nl=struct.unpack_from('<III',raw)
        need(nl<=size-12,'Bad AC1 object name')
        result.append(Row(serial,kind,raw[12:12+nl].decode('latin1'),raw[12+nl:],raw))
        p+=size
    need(p==len(body),'Unaccounted AC1 object bytes')
    return result


def read_records(archive, decoder=None):
    from forge import Forge
    with Forge(str(archive)) as f:
        need(f.version==25,'Not a v25 archive')
        for rec in f.records:
            if rec.name=='GlobalMetaFile':
                continue
            yield rec, rows(decode_chunked(f.read(rec), decoder))


def matrix(b):
    need(len(b)>=73,'Short AC1 entity')
    m=np.frombuffer(b[9:73],'<f4').reshape(4,4).copy()
    need(np.isfinite(m).all() and np.allclose(m[:,3],[0,0,0,1],atol=1e-4),'Invalid AC1 matrix')
    need(abs(np.linalg.det(m[:3,:3]))>1e-8,'Singular AC1 matrix')
    return m


def find_hash(b,name,start=0):
    return b.find(U32.pack(H(name)),start)


def mesh(b):
    # Measured 24-byte vertices (static) or 32-byte vertices (skinned props/characters:
    # haystacks, carts, scaffolds, gates, doors, cages...).
    # Accept only a uniquely framed, validated compiled section.
    offsets=[]
    p=9
    while (p:=find_hash(b,'CompiledMesh',p))>=0:
        if p+44<=len(b):
            section,fmt,stride,vb,ib,wide,_,count,_,_=struct.unpack_from('<10I',b,p+4)
            if fmt==22 and stride in (24,32) and vb>0 and vb%stride==0 and ib%2==0 and wide==0 and count>0 and p+44+vb+ib+20*count<=p+8+section<=len(b):
                offsets.append((p,stride))
        p+=4
    need(len(offsets)==1,'Unknown AC1 mesh framing')
    p,stride=offsets[0]
    if stride==32:
        import ac1_chars
        res=ac1_chars._mesh(b)
        if isinstance(res,tuple):
            xyz,ts,uv,pr,mats,_skin=res
            return xyz,ts,uv,pr,[U32.pack(m) for m in mats]
        raise ValueError(res)
    stride,vb,ib=(u32(b,p+i) for i in (12,16,20))
    count=u32(b,p+32)
    start_data=p+44
    end=start_data+vb+ib
    need(count>0 and end+20*count<=len(b)-9-4*count,'Truncated AC1 mesh')
    v=np.frombuffer(b[start_data:start_data+vb],'<i2').reshape(-1,12)
    xyz=(v[:,:3].astype(np.float64)*np.abs(v[:,3:4].astype(np.float64))/(8*32767)).astype(np.float32)
    uv=v[:,10:12].astype(np.float32)/2048
    ix=np.frombuffer(b[start_data+vb:end],'<u2').astype(np.uint32)
    ts=[]; prim=[]
    for j in range(count):
        typ,base,nv,start,nt=struct.unpack_from('<5I',b,end+j*20)
        need(typ==4 and start+nt*3<=len(ix),'Unsupported AC1 primitive')
        t=ix[start:start+3*nt].reshape(-1,3)
        need(not t.size or int(t.max())<len(v),'Invalid AC1 mesh index')
        keep=(t[:,0]!=t[:,1])&(t[:,0]!=t[:,2])&(t[:,1]!=t[:,2])
        ts.append(t[keep]);prim.append(np.full(int(keep.sum()),j,np.int32))
    mp=len(b)-5-4*count
    need(u32(b,mp-4)==count,'Unknown AC1 material list')
    mats=[b[mp+4*j:mp+4*j+4] for j in range(count)]
    return xyz,np.concatenate(ts),uv,np.concatenate(prim),mats


def shape(b):
    n=u32(b,9);p=13+16*n
    need(n>0 and p+4<=len(b),'Invalid AC1 shape vertices')
    v=np.frombuffer(b[13:p],'<f4').reshape(-1,4)[:,:3].copy()
    q=p+4+u32(b,p)+16
    need(q+4<=len(b),'Invalid AC1 MOPP extent')
    cnt=u32(b,q);end=q+4+2*cnt
    need(cnt%3==0 and cnt>0 and end<=len(b),'Invalid AC1 shape indices')
    t=np.frombuffer(b[q+4:end],'<u2').astype(np.uint32).reshape(-1,3)
    need(np.isfinite(v).all() and int(t.max())<n,'Invalid AC1 collision geometry')
    k=find_hash(b,'CollisionFilterInfo',end)
    need(k>=0 and k+8<=len(b),'Missing AC1 collision layer')
    return v,t,u32(b,k+4)


def dds(b):
    if len(b)<84 or u32(b,76)!=H('CompiledTextureMap'):
        return None
    w,h,fmt,mips=(u32(b,p) for p in (9,13,21,33));size=u32(b,80)
    cc={2:b'DXT1',3:b'DXT1',4:b'DXT3',5:b'DXT5'}.get(fmt)
    if not cc or not (0<w<=16384 and 0<h<=16384 and 1<=mips<=16) or 84+size>len(b):return None
    unit=8 if cc==b'DXT1' else 16
    sizes=[max(1,(max(1,w>>i)+3)//4)*max(1,(max(1,h>>i)+3)//4)*unit for i in range(mips)]
    if sum(sizes)!=size:return None  # skip cube/unknown texture layouts
    hdr=struct.pack('<4sIIIIIII44s',b'DDS ',124,0x1|0x2|0x4|0x1000|0x20000|0x80000,h,w,sizes[0],0,mips,bytes(44))
    pf=struct.pack('<II4sIIIII',32,4,cc,0,0,0,0,0)
    caps=struct.pack('<IIIII',0x1000|(0x400008 if mips>1 else 0),0,0,0,0)
    return hdr+pf+caps+b[84:84+size]


def unique_rows(allrows, skipped):
    """The viewport uses a single object per UID; repeated identical resources
    and entities in different mission records must not overwrite one another.
    Conflicting UIDs are omitted rather than choosing an arbitrary occurrence.
    This is viewer-only: the original records and writer stay untouched.
    """
    seen={}; conflicts=set(); result=[]
    for rec,r in allrows:
        uid=r.uid
        if uid is None:
            result.append((rec,r));continue
        old=seen.get(uid)
        if old is None:
            seen[uid]=r;result.append((rec,r))
        elif old.kind==r.kind and old.body==r.body:
            skipped['duplicate UID occurrence (identical)']+=1
        else:
            conflicts.add(uid)
            skipped['conflicting UID occurrence']+=1
    if conflicts:
        skipped['ambiguous UIDs omitted']=len(conflicts)
    return [(rec,r) for rec,r in result if r.uid not in conflicts]


def cell_objects(row):
    """Measured AC1 GridCellDataBlock: 9-byte UID header, u32 count, IDs."""
    need(row.kind==H('GridCellDataBlock') and row.uid is not None and len(row.body)>=13,
         'Invalid AC1 GridCellDataBlock')
    n=u32(row.body,9)
    need(len(row.body)==13+4*n,'Unknown AC1 cell object list layout')
    return [row.body[13+4*i:17+4*i] for i in range(n)]


def group_members(row):
    """AC1 embeds full Entity objects with WORLD matrices in EntityGroup.
    Require a matching EntityDescriptor matrix, not just a plausible hash hit.
    Nested groups are flattened for viewing; never multiply by the parent.
    """
    b = row.body
    pat = U32.pack(H('Entity'))
    hits = []
    pos = 9
    while (pos := b.find(pat, pos)) >= 0:
        start = pos - 5
        pos += 4
        if b[start] not in (0, 1):
            continue
        try:
            matrix(b[start:])
        except (ValueError, struct.error):
            continue
        hits.append(start)
    for i, start in enumerate(hits):
        body = b[start:hits[i+1] if i+1 < len(hits) else len(b)]
        m = matrix(body)
        desc = find_hash(body, 'EntityDescriptor', 73)
        if desc < 0 or body.find(m.T.copy().tobytes(), desc) < 0:
            continue
        # First byte is an inline flag, not the top-level status byte.
        body = b'\0' + body[1:]
        yield Row(i, H('Entity'), f'{row.name}/{i+1}', body, b'')


def texture_spec_target(body):
    # PC TextureMapSpec (167 bytes): final UID names the full TextureMap.
    # Its three compiled descriptors carry the same UID at +95/+123/+151.
    if len(body) == 167:
        uid = body[163:167]
        if uid != bytes(4) and all(body[p:p+4] == uid for p in (95,123,151)):
            return uid
    return None


def load(archive, cache, log=print, decoder=None, terrain=False):
    from ac3editor.mapdata import MapData,Entity
    md=MapData(str(Path(archive).resolve()));skip=Counter();allrows=[]
    for rec, rs in read_records(archive,decoder):
        allrows.extend((rec.name,r) for r in rs)
    allrows=unique_rows(allrows,skip)
    by={r.uid:r for _,r in allrows if r.uid is not None}
    meshes={}; extra={}; textures={}; sets={}; specs={}; lods={}; lod_candidates={}
    texdir=Path(cache)/'textures';texdir.mkdir(parents=True,exist_ok=True)
    for rec,r in allrows:
        b=r.body;uid=r.uid
        if uid is None:continue
        try:
            if r.kind==H('Mesh'):
                v,t,uv,pr,mats=mesh(b);meshes[uid]=(r.name,v,t);extra[uid]=(uv,pr,mats)
            elif r.kind==H('MeshShape'):
                v,t,layer=shape(b);md.shapes[uid]=(r.name,v,t);md.shape_layer[uid]=layer
            elif r.kind==H('TextureMap'):
                raw=dds(b)
                if raw is not None:
                    p=texdir/(uid.hex()+'.dds');p.write_bytes(raw);textures[uid]=(r.name,str(p))
                else:skip['unsupported texture']+=1
            elif r.kind==H('TextureMapSpec'):
                target=texture_spec_target(b)
                if target is not None:specs[uid]=target
            elif r.kind==H('TextureSet') and len(b)>=45:
                sets[uid]=[b[i:i+4] for i in range(9,45,4)]
            elif r.kind==H('LODSelector'):
                # first descriptor with a local mesh; skip external references
                lod_candidates[uid]=[b[p+4:p+8] for p in range(17,len(b)-7)
                                     if u32(b,p)==H('LODDescriptor')]

        except (ValueError,struct.error,OverflowError) as e:
            skip[str(e)]+=1
    for uid, candidates in lod_candidates.items():
        # Prefer the highest detail actually decoded in this archive.
        lods[uid]=next((m for m in candidates if m in meshes),None)
    for _,r in allrows:
        if r.kind!=H('Material') or r.uid is None:continue
        b=r.body;refs=sets.get(b[13:17],[])
        candidates=[specs.get(x,x) for x in refs]
        candidates=[x for x in candidates if x in textures]
        diffuse=next((x for x in candidates if 'diffuse' in textures[x][0].lower()),None)
        if diffuse is None and refs:
            # First TextureSet slot is the colour map on PC; do not substitute normals.
            first=specs.get(refs[0],refs[0])
            if first in textures and not any(k in textures[first][0].lower() for k in ('normal','specular','bump','height')):
                diffuse=first
        md.materials[r.uid]=(r.name,textures[diffuse][1] if diffuse else None)
    entity_rows=[(rec,r,None) for rec,r in allrows if r.kind==H('Entity')]
    for rec,r in allrows:
        if r.kind==H('EntityGroup'):
            members=list(group_members(r))
            if not members:skip['unresolved EntityGroup']+=1
            entity_rows.extend((rec,e,r.name) for e in members)
    seen_entities=set()
    b_vis=U32.pack(H('Visual')); b_skel=U32.pack(H('SkeletonComponent'))
    for rec,r,group in entity_rows:
        if r.uid is None or r.uid in seen_entities:continue
        seen_entities.add(r.uid)
        b=r.body
        try:m=matrix(b)
        except ValueError:skip['invalid entity matrix']+=1;continue
        vis=None;more=[];shapes=[];comps=['(not decoded)']  # read-only, opaque components
        has_skel=b.find(b_skel,73)>=0
        raw_vis=[]
        pos=73
        while (pos:=b.find(b_vis,pos))>=0:
            if pos+9<=len(b) and b[pos+4]==1:
                u=b[pos+5:pos+9]
                if u!=bytes(4) and u not in raw_vis:raw_vis.append(u)
            pos+=4
        if raw_vis:vis=raw_vis[0]
        k=find_hash(b,'RigidBody',73)
        if k>=0 and b[k+20:k+24] in md.shapes:shapes.append(b[k+20:k+24])
        if has_skel:
            mid=lods.get(vis,vis)
            if mid not in meshes:
                if vis:skip['unresolved visual']+=1
                mid=None
        else:
            resolved=[]
            for v in raw_vis:
                rm=lods.get(v,v)
                if rm in meshes and rm not in resolved:
                    # keep primary visual plus distinct secondary props; skip redundant _LOD1/_LOD2 stand-ins
                    if resolved and meshes[rm][0].lower().endswith(('_lod1','_lod2','_lod_01','_lod_02')):
                        continue
                    resolved.append(rm)
            if resolved:
                mid=resolved[0];more=resolved[1:]
            else:
                if vis:skip['unresolved visual']+=1
                mid=None
        md.entities.append(Entity(r.name,r.uid,tuple(m.ravel()),mid,vis,shapes,comps,group=group,record=rec,layer=None,more=more))
    used={e.mesh for e in md.entities if e.mesh is not None}|{m for e in md.entities for m in getattr(e,'more',())}
    md.meshes={k:v for k,v in meshes.items() if k in used};md.mesh_extra={k:extra[k] for k in used}
    if terrain:
        import ac1_terrain
        ground,pics=ac1_terrain.pieces(allrows,textures)
        for u in pics:md.materials[u]=(textures[u][0],textures[u][1])
        for uid,name,rec,v,uv,t,prim in ground:
            md.meshes[uid]=(name,v,t);md.mesh_extra[uid]=(uv,prim,pics)
            md.entities.append(Entity('Terrain '+name,uid,tuple(np.eye(4).ravel()),uid,uid,[],['(not decoded)'],group=None,record=rec,layer=None))
    md.skipped=dict(skip)
    log(f'AC1: {len(md.entities)} entities, {len(meshes)} decoded meshes ({len(used)} linked), {len(md.shapes)} shapes, {len(textures)} DDS')
    return md


def stored_chunks(chunks):
    """Valid codec-1 stored blocks, for offline round-trip diagnostics only."""
    out=bytearray()
    for chunk in chunks:
        blocks=[chunk[i:i+32768] for i in range(0,len(chunk),32768)] or [b'']
        need(len(blocks)<=65535,'Too many AC1 blocks')
        out+=struct.pack('<IIHBIH',MAGIC,CHUNK_VERSION,1,1,0x80008000,len(blocks))
        out+=b''.join(struct.pack('<HH',len(b),len(b)) for b in blocks)
        out+=b''.join(U32.pack(zlib.adler32(b,0))+b for b in blocks)
    return bytes(out)


def probe_move(archive, dest, uid_hex, delta, decoder=None, yaw=0.0):
    """Offline-only translation / Z rotation probe; does not install or claim runtime safety.

    Keep index tables, opaque bytes and all other payloads untouched. Append a
    replacement payload at the end and redirect exactly one index entry.
    Old payload remains in place. The archive has not been tested in AC1.
    """
    from forge import Forge
    import shutil
    import tempfile
    src=Path(archive).resolve(); dst=Path(dest).resolve()
    need(dst.parent!=src.parent and not dst.exists(), 'Use a new output file in a separate test directory')
    uid=bytes.fromhex(uid_hex);need(len(uid)==4,'UID must be 4 bytes in Studio byte order')
    d=np.asarray(delta,dtype=np.float64)
    need(d.shape==(3,) and np.isfinite(d).all() and np.linalg.norm(d)<=1,'Probe translation must be at most one metre')
    need(np.isfinite(yaw) and abs(yaw)<=15 and (np.linalg.norm(d)>0 or yaw!=0),'Probe requires a change; yaw is limited to 15 degrees')
    candidates=[]
    with Forge(str(src)) as f:
        need(f.version==25,'Not an AC1 v25 archive')
        records=list(f.records)
        for rec in records:
            if rec.name=='GlobalMetaFile':continue
            cs=decode_chunked(f.read(rec),decoder)
            rr=rows(cs)
            for i,r in enumerate(rr):
                if r.uid==uid and r.kind==H('Entity'):
                    candidates.append((rec,cs,rr,i))
        need(len(candidates)==1,'Expected exactly one top-level AC1 Entity with this UID')
        rec,cs,rr,i=candidates[0];r=rr[i]
        grids=[x for x in rr if x.kind==H('GridCellDataBlock')]
        need(len(grids)==1 and cell_objects(grids[0]).count(uid)==1,
             'Entity is not listed exactly once in a known cell object list')
        need(rec.name.startswith('Cell') and find_hash(r.body,'Visual',73)>=0,'Only visual entities in cells are probe targets')
        old=matrix(r.body);new=old.copy();new[3,:3]+=d
        if yaw:
            # Local bounds are unchanged for rigid transforms; rotate the row-vector basis
            # about world Z while keeping the entity origin and any existing local scale.
            a=np.deg2rad(yaw);c,s=np.cos(a),np.sin(a)
            new[:3,:3]=old[:3,:3]@np.array([[c,s,0],[-s,c,0],[0,0,1]])
            # Only static visual or static inert objects with identity body-local transform.
            need(find_hash(r.body,'RigidBodyComponent',73)<0,'Dynamic rigid body is not a rotation target')
            rb=find_hash(r.body,'RigidBody',73)
            if rb>=0:
                need(find_hash(r.body,'InertComponent',73)>=0 and r.body[rb+40:rb+104]==np.eye(4,dtype='<f4').tobytes(),
                     'Unknown rigid body local transform')
        old_t=old.T.copy().tobytes();new_t=new.T.copy().tobytes()
        p=r.body.find(old_t,73)
        need(p>=73 and r.body.find(old_t,p+1)<0 and r.body.count(old.tobytes())==1,'Unknown or ambiguous secondary matrix')
        desc=find_hash(r.body,'EntityDescriptor',73)
        need(desc>=0 and desc<p,'Secondary matrix not inside known descriptor tail')
        # Do not silently relocate physics aggregates, groups, or climbing.
        for name in ('MultiInertComponent','EntityGroup','GuidanceSystem'):
            need(find_hash(r.body,name,73)<0,'Unsupported compound/climbing entity')
        b=bytearray(r.body);b[9:73]=new.tobytes();b[p:p+64]=new_t
        changed=rr[i].raw[:-len(r.body)]+bytes(b)
        body=b''.join(changed if j==i else row.raw for j,row in enumerate(rr))
        replacement=stored_chunks((cs[0],body))
        need(decode_chunked(replacement,decoder)==[cs[0],body],'AC1 payload round-trip failed')
        old_hash={r.index:hashlib.sha256(f.read(r)).hexdigest() for r in records}
    # Locate the actual index entry, not AC3's fixed 5000-entry tables.
    with src.open('rb') as f:
        f.seek(13);at=struct.unpack('<Q',f.read(8))[0]+40
        seen=set();entry=meta=None
        while at not in (0,2**64-1):
            need(at not in seen,'Index descriptor loop');seen.add(at);f.seek(at)
            n,flag,et,nxt,first,last,mt,third=struct.unpack('<IIQQIIQQ',f.read(48))
            if first<=rec.index<first+n:
                j=rec.index-first;entry=et+16*j;meta=mt+188*j;break
            at=nxt
        need(entry is not None,'Missing original index entry')
        f.seek(entry);o,key,size=struct.unpack('<QII',f.read(16))
        f.seek(meta);ms=struct.unpack('<I',f.read(4))[0]
        f.seek(o);header=bytearray(f.read(440))
        need(o==rec.offset and size==rec.size==ms and header[:8]==b'FILEDATA' and u32(header,395)==size,'Unknown record metadata layout')
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='ac1-probe-',suffix='.forge',dir=dst.parent);os.close(fd)
    try:
        shutil.copyfile(src,tmp)
        with open(tmp,'r+b') as f:
            f.seek(0,2);pos=f.tell();off=(pos+2047)//2048*2048
            f.write(bytes(off-pos));struct.pack_into('<I',header,395,len(replacement));f.write(header);f.write(replacement)
            f.write(bytes((-f.tell())%32768))
            f.seek(entry);f.write(struct.pack('<QII',off,key,len(replacement)))
            f.seek(meta);f.write(U32.pack(len(replacement)))
        with Forge(tmp) as f:
            need(len(f.records)==len(records),'Record count changed')
            for check in f.records:
                raw=f.read(check)
                if check.index==rec.index:
                    need(raw==replacement and rows(decode_chunked(raw,decoder))[i].body==bytes(b),'Modified entity verification failed')
                else:
                    need(hashlib.sha256(raw).hexdigest()==old_hash[check.index],'Unchanged record changed')
        os.replace(tmp,dst)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return dict(dest=str(dst),entity=r.name,record=rec.name,uid=uid_hex,
                old_position=old[3,:3].tolist(),new_position=new[3,:3].tolist(),
                yaw_degrees=float(yaw),old_matrix=old.ravel().tolist(),new_matrix=new.ravel().tolist(),
                unchanged_records=len(records)-1,verified_offline=True,runtime_verified=False)
