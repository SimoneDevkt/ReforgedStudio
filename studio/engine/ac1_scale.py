"""AC1 objects at another size. No object of the game's maps has a scaled matrix (0 of 30,000 in Masyaf and Damascus),
so the size goes into what the object is made of: its meshes (every level of detail), its collision, its climbing edges
and its bounds, each a resized copy of the map's own."""
import struct

import numpy as np

import ac1_build as B
import ac1_native as N
import ac1_topology as T

LOD = N.H('LODDescriptor')


def split(old, requested):
    """A requested matrix -> (the same without the resizing, the size). Uniform sizes only."""
    b = np.array(requested, np.float64).reshape(4, 4)
    N.need(np.isfinite(b).all() and abs(np.linalg.det(b[:3, :3])) > 1e-9, 'Invalid placement matrix')
    rel = np.linalg.solve(np.asarray(old, np.float64).reshape(4, 4)[:3, :3], b[:3, :3])
    size = float(np.cbrt(np.linalg.det(rel)))
    if abs(size-1) < 2e-3:
        return b, 1.0
    N.need(size > 0, 'Mirrored objects are not supported')
    N.need(np.allclose(rel@rel.T, np.eye(3)*size*size, atol=2e-3*size*size), 'Only an equal size in every direction is supported')
    N.need(.05 <= size <= 20, 'Size out of range (0.05 to 20)')
    b[:3, :3] /= size
    return b, size


def mesh(body, uid, size):
    """A Mesh resized: its vertices' positions (i2 x, y, z, then their step with the handedness as its sign)."""
    N.need(N.u32(body, 27) == N.H('CompiledMesh'), 'Unknown mesh layout')
    _, fmt, stride, vb = struct.unpack_from('<4I', body, 31)
    N.need((fmt, stride) == (22, 24) and vb % 24 == 0, 'A mesh of another layout')
    a = np.frombuffer(body, '<i2', vb//2, 71).reshape(-1, 12).copy()
    w = a[:, 3].astype(np.int64)
    p = a[:, :3].astype(np.float64)*np.abs(w)[:, None]*size
    step = np.maximum(1, np.ceil(np.abs(p).max(1)/32767)).astype(np.int64)
    N.need(not len(step) or step.max() <= 32767, 'Too large')
    a[:, :3] = np.clip(np.round(p/step[:, None]), -32767, 32767)
    a[:, 3] = np.where(w < 0, -step, step)
    return body[:1]+uid+body[5:71]+a.tobytes()+body[71+vb:]


def lods(body):
    """Offsets of the mesh UIDs of a LODSelector."""
    return [p+4 for p in range(17, len(body)-7) if N.u32(body, p) == LOD]


def shape(body, uid, size):
    """A MeshShape resized: vertices, collision tree, box; the triangles and their materials stay."""
    import ac1_mopp
    v, t, _ = N.shape(body)
    v = np.ascontiguousarray((v.astype(np.float64)*size).astype(np.float32))
    code, grid = ac1_mopp.build(v, np.ascontiguousarray(t.astype(np.int64)))
    N.need(sorted(ac1_mopp.triangles(code)) == list(range(len(t))), 'Bad collision tree')
    n = N.u32(body, 9); p = 13+16*n
    v4 = np.frombuffer(body, '<f4', 4*n, 13).reshape(-1, 4).copy(); v4[:, :3] = v
    q = p+4+N.u32(body, p)+16
    box = np.frombuffer(body, '<f4', 8, len(body)-32).copy()
    N.need(np.allclose(box[:3], v.min(0)/size, atol=.02+.02*np.abs(box[:3])) and np.allclose(box[4:7], v.max(0)/size, atol=.02+.02*np.abs(box[4:7])), 'Unknown collision bounds')
    box[:3], box[4:7] = v.min(0), v.max(0)
    return (body[:1]+uid+body[5:13]+v4.astype('<f4').tobytes()+N.U32.pack(len(code))+code+struct.pack('<4f', *grid)
            + body[q:len(body)-32]+box.astype('<f4').tobytes())


class Scaler:
    """Resized copies of the map's resources, made once per size."""

    def __init__(self, catalog, known, fresh, shared=()):
        self.catalog, self.known, self.fresh, self.made = catalog, known, fresh, {}
        self.shared, self.index, self.read = shared, None, {}

    def _row(self, uid):
        """A resource of the map, or of the archives every map shares."""
        if uid in self.catalog.where:
            return self.catalog.row(uid)
        from forge import Forge
        if self.index is None:
            kinds = {N.H(k) for k in ('Mesh', 'LODSelector', 'MeshShape')}; self.index = {}
            for path in self.shared:
                for rec, rr in N.read_records(path, self.catalog.decoder):
                    for r in rr:
                        if r.kind in kinds:
                            self.index.setdefault(r.uid, (path, rec.index))
        N.need(uid in self.index, 'Its model is in no archive of the map')
        path, i = self.index[uid]
        if (path, i) not in self.read:
            with Forge(str(path)) as f:
                rec = next(r for r in f.records if r.index == i)
                self.read[path, i] = N.rows(N.decode_chunked(f.read(rec), self.catalog.decoder))
        return next(r for r in self.read[path, i] if r.uid == uid)

    def _new(self, uid, size, make):
        """-> (new UID, rows): make(row, new UID) -> (body, other rows)"""
        key = (uid, round(size, 4))
        if key not in self.made:
            row = self._row(uid); new = next(self.fresh)
            body, rows = make(row, new)
            serial, raw = T.encode_row(row, body, new, row.name)
            self.made[key] = (new, [N.Row(serial, row.kind, row.name, body, raw), *rows])
        return self.made[key]

    def _mesh(self, uid, size):
        def make(row, new):
            N.need(row.kind == N.H('Mesh'), 'Its model is not a mesh')
            return mesh(row.body, new, size), []
        return self._new(uid, size, make)

    def _visual(self, uid, size):
        """-> (new UID, rows, {mesh: resized mesh})"""
        if self._row(uid).kind != N.H('LODSelector'):
            new, rows = self._mesh(uid, size)
            return new, rows, {uid: new}
        meshes, extra = {}, []
        for p in lods(self._row(uid).body):
            m = self._row(uid).body[p:p+4]
            if m != bytes(4) and m not in meshes:
                meshes[m], rows = self._mesh(m, size); extra += rows

        def make(row, new):
            b = bytearray(row.body); b[1:5] = new
            for p in lods(row.body):
                b[p-8:p-4] = next(self.fresh)
                b[p:p+4] = meshes.get(row.body[p:p+4], bytes(4))
            return bytes(b), []
        new, rows = self._new(uid, size, make)
        return new, rows+extra, meshes

    def entity(self, body, size):
        """A static object's body, resized -> (body, the resources it needs)."""
        N.need(N.find_hash(body, 'RigidBodyComponent', 73) < 0, 'An object that moves cannot be resized')
        found = T.drop_ao_payload(body, T.typed_headers(body, self.known))
        b = bytearray(body); rows = []
        new, r, meshes = self._visual(bytes(b[88:92]), size); rows += r
        b[88:92] = new
        for p, k in found:
            if k == 'MeshInstanceData' and bytes(b[p+5:p+9]) in meshes:
                b[p+5:p+9] = meshes[bytes(b[p+5:p+9])]
        rb = next((p for p, k in found if k == 'RigidBody'), None)
        if rb is not None:
            def make(row, uid):
                N.need(row.kind == N.H('MeshShape'), 'Its collision is not a mesh')
                return shape(row.body, uid, size), []
            new, r = self._new(bytes(b[rb+20:rb+24]), size, make); rows += r
            b[rb+20:rb+24] = new
        b = bytes(b)
        if any(k == 'GuidanceSystem' for _, k in found):
            from ac1_assets import set_edges
            from ac1_climb import guidance
            edges = [(x*size, y*size, n[0], n[1], k) for k, x, y, n in guidance(b)]
            N.need(all(np.abs(e[i]).max() < 163 for e in edges for i in (0, 1)), 'Its climbing edges would be too far apart')
            b = set_edges(b, edges, self.known)
        p = B.bounding(b)
        box = np.frombuffer(b, '<f4', 6, p)*size
        return b[:p]+box.astype('<f4').tobytes()+b[p+24:], rows
