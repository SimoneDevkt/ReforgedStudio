"""Library models built into an AC1 map: mesh, texture, material, collision, climbing edges, object.

The model comes ready from the AC2 builder (ac2editor/scenebuild._load_asset_parts: parts of at most 65,535 vertices,
their collision and edges): AC1's vertices are coded the same way. Every new object is one of the map's own with its
content replaced, so what isn't understood keeps a value the game already loads. Measured on Masyaf, Damascus and
Paradise (the layouts are in `Mesh`, `Shape`... below).

One object draws one material: a model of several is several objects at the same place, the first with the collision.
"""
import struct
from pathlib import Path

import numpy as np

import ac1_build as B
import ac1_cells as C
import ac1_native as N
import ac1_topology as T

MIN_BOX = 0.5                   # a flat bounding box may not be drawn (AC2)
DESCRIPTOR = bytes(8)+bytes(4)+b'\x06'+bytes(4)      # an ordinary EntityDescriptor
F = struct.Struct


def head(kind, uid):
    return b'\0'+uid+N.U32.pack(N.H(kind))


def as_row(like, body, uid, name):
    serial, raw = T.encode_row(like, body, uid, name)
    return N.Row(serial, like.kind, name, body, raw)


# ----------------------------------------------------------------------------------------- resources --

def mesh_body(tmpl, uid, vb, ib, material):
    """Mesh: 27 bytes, CompiledMesh (hash, 10 u32: size, format 22, stride 24, vertex bytes, index bytes, 0, 2,
    primitives, shadow primitives, data bytes), vertices, indices, the primitives twice, per-primitive flags + vertex
    count, unused words, versions, the materials."""
    nv, nt = len(vb)//24, len(ib)//6
    prim = struct.pack('<5I', 4, 0, nv, 0, nt)
    old_vb, old_ib = struct.unpack_from('<2I', tmpl, 43)
    tail = bytearray(tmpl[71+old_vb+old_ib+40:])
    struct.pack_into('<H', tail, 5, nv)
    tail[-9:-5] = material
    data = vb+ib+prim+prim
    return (head('Mesh', uid)+tmpl[9:31]+struct.pack('<10I', len(vb)+len(ib)+116, 22, 24, len(vb), len(ib), 0, 2, 1, 1, len(data))
            + data+bytes(tail))


def mesh_template(body):
    """True for a Mesh of one static primitive, the layout mesh_body rewrites."""
    if len(body) < 71+40+61 or any(body[9:27]) or N.u32(body, 27) != N.H('CompiledMesh'):
        return False
    size, fmt, stride, vb, ib, wide, x, count, shadow, data = struct.unpack_from('<10I', body, 31)
    return ((fmt, stride, wide, x, count, shadow) == (22, 24, 0, 2, 1, 1) and size == vb+ib+116 and data == vb+ib+40
            and len(body) == 71+vb+ib+40+61 and body[71+vb+ib+40:71+vb+ib+45] == b'\x03\x01\0\0\0'
            and body[-13:-9] == b'\x01\0\0\0' and not any(body[-5:]))


def shape_body(tmpl, uid, verts, tris):
    """MeshShape: vec4 vertices, the MOPP tree, indices, a material index per triangle, materials, filter, box."""
    import ac1_mopp
    v = np.ascontiguousarray(verts.astype(np.float32))
    code, grid = ac1_mopp.build(v, np.ascontiguousarray(tris.astype(np.int64)))
    N.need(sorted(ac1_mopp.triangles(code)) == list(range(len(tris))), 'Bad collision tree')
    n = N.u32(tmpl, 9); p = 13+16*n
    p += 4+N.u32(tmpl, p)+16
    p += 4+2*N.u32(tmpl, p)
    p += 4+N.u32(tmpl, p)
    refs = N.u32(tmpl, p)
    material, rest = tmpl[p+4:p+8], tmpl[p+4+4*refs:len(tmpl)-32]
    v4 = np.zeros((len(v), 4), '<f4'); v4[:, :3] = v
    return (head('MeshShape', uid)+N.U32.pack(len(v))+v4.tobytes()+N.U32.pack(len(code))+code+struct.pack('<4f', *grid)
            + N.U32.pack(3*len(tris))+tris.astype('<u2').tobytes()+N.U32.pack(len(tris))+bytes(len(tris))
            + N.U32.pack(1)+material+rest+struct.pack('<8f', *v.min(0), 1.0, *v.max(0), 1.0))


def texture_body(tmpl, uid, w, h, mips, pixels):
    """TextureMap: the size, the format and the mip count before the pixels, and again after them."""
    n = N.u32(tmpl, 80)
    start, end = bytearray(tmpl[:84]), bytearray(tmpl[84+n:])
    start[1:5] = uid
    for at, x in ((9, w), (13, h), (33, mips), (80, len(pixels))):
        struct.pack_into('<I', start, at, x)
    for at, x in ((8, w), (12, h), (20, mips)):
        struct.pack_into('<I', end, at, x)
    return bytes(start)+pixels+bytes(end)


def texture_template(body):
    if N.dds(body) is None:
        return False
    w, h, fmt, mips = (N.u32(body, p) for p in (9, 13, 21, 33)); end = body[84+N.u32(body, 80):]
    return len(end) >= 32 and struct.unpack_from('<5I', end, 8) == (w, h, 1, mips, fmt) and mips > 1


def spec_body(tmpl, uid, texture, w, h, fresh):
    """TextureMapSpec: the texture's size and four links to it, three owned format options."""
    b = bytearray(tmpl); b[1:5] = uid
    struct.pack_into('<2I', b, 58, w, h)
    for p in (75, 103, 131):
        b[p:p+4] = next(fresh)
    for p in (95, 123, 151, 163):
        b[p:p+4] = texture
    return bytes(b)


# The shader of AC1's ordinary objects (GEN_Standard): lit per pixel, soft shadows, a picture and a normal map. The
# single-picture ones (Env_Atlas, Env_Foliage) are lit per vertex with hard shadows: only for a map with nothing else.
STANDARD = bytes.fromhex('d84cfe00')
SELECT = bytes.fromhex('0d46087d')                  # TextureSelector
PROPERTIES = {bytes.fromhex(k): bytes.fromhex(v) for k, v in {
    '4d71451b': '0000000000000a0000000000',         # brightness: not raised
    'a8060fb5': '0000000000000a000000803f',         # opacity: 1
    '1f351590': '000000000000'+'0d00'+'0000803f'*3+'00000000'}.items()}       # colour: white
SELECTORS = {bytes.fromhex('8bb034ee'): 0, bytes.fromhex('9187658c'): 1}        # picture, normal map: TextureSet slots


def standard_kind(b):
    """'opaque' / 'cut' for a GEN_Standard Material of plain settings, else None."""
    if len(b) != 198 or b[9:13] != STANDARD or any(b[26:31]) or N.u32(b, 62) != 5:
        return None
    p, seen = 66, set()
    while p < len(b):
        k = b[p:p+4]; seen.add(k); p += 4
        if k in SELECTORS:
            if b[p:p+4] != SELECT or b[p+12:p+16] != SELECT or b[p+16:p+32] != bytes(4)+N.U32.pack(SELECTORS[k])+bytes(8):
                return None
            p += 32
        elif k in PROPERTIES:
            v = PROPERTIES[k]
            if b[p:p+len(v)] != v:
                return None
            p += len(v)
        else:
            return None
    if p != len(b) or len(seen) != 5:
        return None
    if b[31:46] == bytes(6)+b''+bytes(4)+b''+bytes(2):
        return 'opaque'
    return 'cut' if 0x40 <= b[35] <= 0xc8 else None


# -------------------------------------------------------------------------------------------- objects --

def headers(body, known):
    return T.drop_ao_payload(body, T.typed_headers(body, known))


def entity_template(rec, rr, row, known):
    """'solid' / 'bare' for an object of one mesh of one material this module can rewrite, else None."""
    b = row.body
    old, _p = B.editable(rec, rr, row)
    T.identity_slots(row, known)
    f = headers(b, known); seq = [k for _, k in f]
    if 'Ambient3dSoundComponent' in seq or seq.count('MeshInstanceData') != 1 or seq.count('SubMeshInstanceData') != 1 or 'LODSelectorInstance' in seq:
        return None
    if not np.allclose(old[:3, :3]@old[:3, :3].T, np.eye(3), atol=1e-3) or np.linalg.det(old[:3, :3]) < 0:
        return None
    d = {k: p for p, k in f}
    if b[d['EntityDescriptor']+4:d['EntityDescriptor']+21] != bytes(12)+b'\x06'+bytes(4) or any(b[d['BoundingVolume']+28:d['BoundingVolume']+36]):
        return None
    c = d['CompiledMeshInstance']; size, v, flags, n, n2 = struct.unpack_from('<5I', b, c+4)
    if (size, v, n2, flags & ~16) != (16+n, 17, n, 2) or b[c+24+n:c+32+n] != b'\x11\0\0\0\x1d\0\0\0':
        return None
    if 'SubMeshAOData' not in d and b[d['SubMeshInstanceData']+9] != 3:
        return None
    if 'RigidBody' in d and 'GuidanceSystem' in d:
        pt = d['Partitioner']; nodes = pt+10+2*N.u32(b, pt+6)+24
        ordinary = N.u32(b, d['CollisionFilterInfo']+4) == 1 and b[d['InertComponent']+4] == 1
        return 'solid' if ordinary and N.u32(b, nodes) == seq.count('PartNode') else None
    return 'bare' if 'RigidBody' not in d and 'GuidanceSystem' not in d else None


def strip_lighting(b, known):
    """Without the ambient occlusion baked for the old mesh, as the objects that have none."""
    d = {k: p for p, k in headers(b, known)}
    c = d['CompiledMeshInstance']; n = N.u32(b, c+16)
    b = b[:c+4]+struct.pack('<5I', 16, 17, 2, 0, 0)+b[c+24+n:]
    if 'SubMeshAOData' in d:
        a = d['SubMeshAOData']          # (owned pointer 00 + UID + object) -> 03, none
        b = b[:a-5]+b'\x03'+b[a+8+N.u32(b, a+4):]
    return b


def set_edges(b, edges, known):
    """The climbing edges [(a, b, normal, normal, type)] in the object's own coordinates."""
    d = {}
    for p, k in headers(b, known):
        d.setdefault(k, p)
    gs, ef, pt = d['GuidanceSystem'], d['EdgeFilter'], d['Partitioner']
    n = N.u32(b, pt+6); q = pt+10+2*n+24
    end = q+4+20*N.u32(b, q)
    points, objects = {}, bytearray()

    def point(v):
        k = tuple(int(x) for x in np.round(np.asarray(v, np.float64)/.005)+32768)
        return points.setdefault(k, len(points)) if all(0 <= x <= 65535 for x in k) else None
    count = 0
    for x, y, n0, n1, kind in edges:
        i, j = point(x), point(y)
        if i is None or j is None or i == j or max(i, j) > 0x1fff:
            continue
        objects += bytes(4)+N.U32.pack(N.H('GuidanceObject'))+struct.pack('<B3I', 1, int(kind), i, j)
        for m in (n0, n1):
            m = np.asarray(m, np.float64); m = m/max(float(np.linalg.norm(m)), 1e-9)*.992
            objects += struct.pack('<4f', *m, 0.0)
        count += 1
    pts = np.array(list(points), np.int64).reshape(-1, 3)
    if count:
        w = (pts-32768)*.005
        part = (struct.pack('<HI', 0, count)+np.arange(count, dtype='<u2').tobytes()+struct.pack('<6f', *w.min(0), *w.max(0))
                + N.U32.pack(1)+bytes(4)+N.U32.pack(N.H('PartNode'))+struct.pack('<IHHI', 0, 0, count, 1))
    else:
        pts = pts[:0]
        part = struct.pack('<HI', 0xffff, 0)+bytes(28)
    return (b[:gs+5]+N.U32.pack(count)+bytes(objects)+N.U32.pack(pts.size)+pts.astype('<u2').tobytes()
            + b[ef-4:pt+4]+part+b[end:])


# -------------------------------------------------------------------------------------------- a build --

class Assets:
    """places -> per cell: its new objects and the rows they need (add_to)."""

    def __init__(self, src, places, known, catalog, decoder=None, log=print):
        self.src, self.places, self.known, self.catalog = src, places, known, catalog
        self.decoder, self.log = decoder, log
        self.notes = []
        self._find_templates()
        self._load()

    def _find_templates(self):
        by, entity = {}, {}
        for rec, rr in N.read_records(self.src, self.decoder):
            for r in rr:
                if r.uid is None:
                    continue
                by.setdefault(r.uid, r)
                if r.kind == N.H('Entity') and rec.name in self.catalog.bounds:
                    try:
                        kind = entity_template(rec, rr, r, self.known)
                    except (ValueError, struct.error, KeyError):
                        continue
                    if kind:
                        entity.setdefault(kind, []).append((len(r.body), rec, rr, r))
        kinds = lambda name: [r for r in by.values() if r.kind == N.H(name)]
        for k in entity:
            entity[k].sort(key=lambda x: (x[0], x[3].uid))
        self.solid = None
        for _, rec, rr, r in entity.get('solid', ()):
            rb = dict((k, p) for p, k in headers(r.body, self.known))['RigidBody']
            shape = by.get(r.body[rb+20:rb+24])
            try:
                if shape is None or N.shape(shape.body)[2] != 1:
                    continue
            except (ValueError, struct.error):
                continue
            self.solid = (rec, rr, r); self.shape = shape
            break
        self.bare = next(((rec, rr, r) for _, rec, rr, r in entity.get('bare', ())), None)
        self.mesh = next((r for r in sorted(kinds('Mesh'), key=lambda r: len(r.body)) if mesh_template(r.body)), None)
        self.texture = {}
        for r in sorted(kinds('TextureMap'), key=lambda r: len(r.body)):
            if 'diffuse' in r.name.lower() and texture_template(r.body):
                self.texture.setdefault({2: 3, 4: 4, 5: 5}.get(N.u32(r.body, 21)), r)
        # Materials of a single picture: opaque, and cut out by the picture's alpha.
        self.material, self.standard = {}, {}
        for r in sorted(kinds('Material'), key=lambda r: (len(r.body), r.uid)):
            b = r.body
            ts = by.get(b[13:17])
            if len(b) < 60 or ts is None or ts.kind != N.H('TextureSet') or len(ts.body) != 45 or any(ts.body[13:41]):
                continue
            spec = by.get(ts.body[9:13])
            if spec is None or len(spec.body) != 167 or spec.body[163:167] not in (spec.body[95:99],):
                continue
            if by.get(spec.body[163:167]) is None or len(b) != 102:
                continue
            alpha = b[35]
            if alpha == 0 and b[31:46] == bytes(6)+b'\x01'+bytes(4)+b'\x01\x01'+bytes(2):
                self.material.setdefault('opaque', (r, ts, spec))
            elif 0x40 <= alpha <= 0xc8:
                self.material.setdefault('cut', (r, ts, spec))
        self._find_standard(by, kinds)
        missing = [n for n, v in (('object with collision', self.solid), ('object without collision', self.bare),
                                  ('mesh', self.mesh), ('texture', self.texture.get(3)),
                                  ('material', self.material.get('opaque'))) if not v]
        if missing:
            raise ValueError('This AC1 map has no '+', '.join(missing)+' to make new models from')

    def _find_standard(self, by, kinds):
        """GEN_Standard instead of the single-picture materials, for a map that has one and a normal map to copy."""
        self.normal = None

        def texture_of(spec):
            if spec is None or len(spec.body) != 167 or spec.body[163:167] != spec.body[95:99]:
                return None
            return by.get(spec.body[163:167])
        for r in sorted(kinds('Material'), key=lambda r: r.uid):
            kind = standard_kind(r.body)
            ts = by.get(r.body[13:17]) if kind else None
            if ts is None or ts.kind != N.H('TextureSet') or len(ts.body) != 45 or any(ts.body[17:41]):
                continue
            diffuse, normal = by.get(ts.body[9:13]), by.get(ts.body[13:17])
            nt = texture_of(normal)
            if texture_of(diffuse) is None or nt is None:
                continue
            if self.normal is None and texture_template(nt.body) and N.u32(nt.body, 21) == 2:
                self.normal = (nt, normal)
            if kind not in self.standard:
                self.standard[kind] = (r, ts, diffuse)
        if self.normal is not None:
            self.material.update(self.standard)

    def _load(self):
        import library
        from ac2editor import scenebuild
        folders = library.ensure(list(dict.fromkeys(p['key'] for p in self.places)), log=self.log)
        cache, self.items = {}, []
        for p in self.places:
            try:
                self._load_one(p, folders, cache, scenebuild, library)
            except ValueError as exc:
                self.notes.append(f"{p.get('name', p['key'])}: left out ({exc})")
        N.need(self.items, 'No Library model could be built. '+'; '.join(self.notes))

    def _load_one(self, p, folders, cache, scenebuild, library):
        M4 = np.asarray(p['matrix'], np.float64).reshape(4, 4)
        N.need(np.isfinite(M4).all() and abs(np.linalg.det(M4[:3, :3])) > 1e-9, 'Invalid placement matrix')
        size = np.linalg.norm(M4[:3, :3], axis=1)
        if np.linalg.det(M4[:3, :3]) < 0:
            size[0] = -size[0]
        turn = M4[:3, :3]/size[:, None]
        N.need(np.allclose(turn@turn.T, np.eye(3), atol=1e-3), f"{p.get('name', p['key'])}: skewed placement")
        solid = bool(p.get('solid', True)); climb = library.climb_of(p) if solid else 'none'
        k = (folders[p['key']], solid, climb)
        if k not in cache:
            cache[k] = scenebuild._load_asset_parts(*k)
        for i, part in enumerate(cache[k]):
            m = np.eye(4); m[:3, :3] = turn
            m[3, :3] = M4[3, :3]-part['shift']@M4[:3, :3]
            self.items.append((p, part, (k, i, tuple(np.round(size, 5))), size, m, solid))

    def ids_needed(self):
        per = max(len(T.identity_slots(x[2], self.known)) for x in (self.solid, self.bare))
        return sum(len(part['groups'])*(per+12)+4 for _, part, *_ in self.items)+8

    def _flat_normal(self, fresh, made):
        """(spec uid, rows): a flat normal map, one for the whole build."""
        if 'normal' not in made:
            from ac2editor import scenebuild
            like, spec = self.normal
            tid, sid = next(fresh), next(fresh)
            tex = texture_body(like.body, tid, 16, 16, 5, scenebuild._dxt1_fill(16, 16, 5, (128, 128, 255)))
            N.need(N.dds(tex) is not None, 'Bad normal map')
            made['normal'] = (sid, [as_row(like, tex, tid, 'RS_Flat_NormalMap'),
                                    as_row(spec, spec_body(spec.body, sid, tid, 16, 16, fresh), sid, 'RS_Flat_NormalMapSpec')])
        return made['normal']

    # one material / one part, made once
    def _material(self, part, mk, fresh, made):
        from ac2editor import scenebuild
        key = (part['images'].get(mk, ''), part['labels'].get(mk, mk))
        if key in made:
            return made[key]
        have_cut = 'cut' in self.material
        kind, fmt, w, h, mips, px = scenebuild._encode_texture(*key, have_cut, False, {k: 0 for k in self.texture})
        if fmt not in self.texture:
            kind, fmt, w, h, mips, px = 0, 3, 16, 16, 5, scenebuild._dxt1_fill(16, 16, 5, (150, 150, 150))
        tid, sid, xid, mid = (next(fresh) for _ in range(4))
        tex = texture_body(self.texture[fmt].body, tid, w, h, mips, px)
        if N.dds(tex) is None:          # (a picture whose mips aren't a full chain)
            self.notes.append(f'{key[1]}: its picture could not be used')
            w = h = 16; mips = 5; fmt, kind = 3, 0
            tex = texture_body(self.texture[3].body, tid, w, h, mips, scenebuild._dxt1_fill(16, 16, 5, (150, 150, 150)))
        mat, ts, spec = self.material['cut' if kind == 1 else 'opaque']
        name = key[1][:60]
        sb = spec_body(spec.body, sid, tid, w, h, fresh)
        xb = bytearray(ts.body); xb[1:5] = xid; xb[9:13] = sid
        mb = bytearray(mat.body); mb[1:5] = mid; mb[13:17] = xid
        own = [p for p, k in T.typed_headers(mat.body, self.known) if k == 'TextureSelector']
        extra = []
        if mat.body[9:13] == STANDARD:
            xb[13:17], extra = self._flat_normal(fresh, made)
            own = own[1::2]             # (a property's type and its object's, for each of the two)
        else:
            own = own[-1:]
        for p in own:
            mb[p-4:p] = next(fresh)
        rows = [as_row(self.texture[fmt], tex, tid, name+'_DiffuseMap'), as_row(spec, sb, sid, name+'_DiffuseMapSpec'),
                as_row(ts, bytes(xb), xid, name+'_Set'), as_row(mat, bytes(mb), mid, name), *extra]
        made[key] = (mid, rows)
        return made[key]

    @staticmethod
    def _vertices(part, vs, vc, size):
        a = np.frombuffer(part['vb'], np.uint8).reshape(-1, 24)[vs:vs+vc].copy()
        V = part['V'][vs:vs+vc]*size
        hand = np.where(a[:, 6:8].copy().view('<i2').reshape(-1) < 0, -1, 1)
        if size[0] < 0:
            hand = -hand
        W = max(1, int(np.ceil(float(np.abs(V).max())*262136.0/32767.0))+1) if len(V) else 1
        N.need(W <= 32767, 'Model too large for AC1')
        pos = np.zeros((vc, 4), '<i2')
        pos[:, :3] = np.clip(np.round(V*262136.0/W), -32767, 32767)
        pos[:, 3] = W*hand
        a[:, :8] = pos.view(np.uint8).reshape(-1, 8)
        a[:, 11] = a[:, 15] = 0         # (blend weights of the layered materials)
        return a.tobytes(), V

    def _part(self, part, size, solid, name, fresh, mats, made, key):
        """[(mesh uid, material key, rows, vertices)], (shape uid, rows, vertices, edges)"""
        if key in made:
            return made[key]
        flip = size[0] < 0
        tris = np.frombuffer(part['ib'], '<u2').astype(np.int64).reshape(-1, 3)
        drawn = []
        for (vs, vc, start, nt), mk in zip(part['groups'], part['keys']):
            t = tris[start//3:start//3+nt]-vs
            if flip:
                t = t[:, ::-1]
            vb, V = self._vertices(part, vs, vc, size)
            mid, rows = self._material(part, mk, fresh, mats)
            uid = next(fresh)
            b = mesh_body(self.mesh.body, uid, vb, np.ascontiguousarray(t).astype('<u2').tobytes(), mid)
            N.mesh(b)
            drawn.append((uid, [as_row(self.mesh, b, uid, name+'_LOD0'), *rows], V))
        hull = None
        if solid:
            CV, CT = np.asarray(part['CV'], np.float64)*size, np.asarray(part['CT'], np.int64)
            if flip:
                CT = CT[:, ::-1]
            N.need(len(CV) <= 65535 and len(CT), f'{name}: unusable collision')
            uid = next(fresh); b = shape_body(self.shape.body, uid, CV, CT)
            N.shape(b)
            # (Studio's beams are 14; what AC1 has no type for holds as a ledge)
            edges = [(np.asarray(x)*size, np.asarray(y)*size, np.asarray(n0)/size, np.asarray(n1)/size, {14: 2, 2: 2, 4: 4}.get(int(k), 1))
                     for x, y, n0, n1, k in part['edges']]
            hull = (uid, [as_row(self.shape, b, uid, name+'_Shape')], CV, edges)
        made[key] = (drawn, hull)
        return made[key]

    def _object(self, like, matrix, mesh, hull, box, name, fresh):
        rec, rr, row = like
        slots = T.identity_slots(row, self.known)
        uid, b = T.copy_body(row, B.transform(rec, rr, row, matrix.ravel()), slots, fresh)
        b = strip_lighting(b, self.known)
        d = {}
        for p, k in headers(b, self.known):
            d.setdefault(k, p)
        b = bytearray(b)
        b[d['Visual']+5:d['Visual']+9] = mesh
        b[d['MeshInstanceData']+5:d['MeshInstanceData']+9] = mesh
        if hull:
            b[d['RigidBody']+20:d['RigidBody']+24] = hull[0]
        b = bytes(b)
        if hull:
            b = set_edges(b, hull[3], self.known)
        v = box@matrix[:3, :3]
        lo, hi = v.min(0), v.max(0)
        pad = np.maximum(0, MIN_BOX-(hi-lo))/2
        b = bytearray(b)
        struct.pack_into('<6f', b, B.bounding(bytes(b)), *(lo-pad), *(hi+pad))
        return uid, bytes(b)

    def add_to(self, arrivals, resources, fresh):
        """Fills ac1_build's arrivals / resources; -> the new objects' UIDs, one list per place."""
        mats, made, out = {}, {}, []
        for p, part, key, size, matrix, solid in self.items:
            name = part['part_name'][:48]
            drawn, hull = self._part(part, size, solid, name, fresh, mats, made, key)
            for i, (mesh, rows, V) in enumerate(drawn):
                h = hull if i == 0 else None
                pts = np.vstack([V, h[2]]) if h else V
                uid, b = self._object(self.solid if h else self.bare, matrix, mesh, h, pts, name, fresh)
                cell = C.pick_cell(None, B.center(b), self.catalog.bounds)
                b = B.set_fake_cell(b, self.catalog.fake_cell(cell))
                full = f'{name}_RS_{uid.hex()}'
                row = as_row((self.solid if h else self.bare)[2], b, uid, full)
                # It must still be an object this editor understands.
                T.identity_slots(row, self.known)
                new = rows+(h[1] if h else [])
                arrivals[cell].append((row.serial, row.raw, uid))
                resources[cell].extend(new)
                for x in (row, *new):
                    resources[cell].extend(self.catalog.closure(x, cell))
                out.append(uid.hex())
        return out
