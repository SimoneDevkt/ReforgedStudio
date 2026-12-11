"""What Revelations SP needs on top of the Brotherhood SP build (scenebuild.py, layout "acr_sp").

The two formats are nearly the same (Entity matrix, Visual, textures, meshes, collision, climbing edges and cell lists
at the same offsets). Two things differ in how the build works here:
* Revelations' object schema can be read from ACRSP.exe, so Entities are edited and cloned as typed objects
  (ac3codec, byte-exact round trip) and every object a build adds or changes is checked with it.
* The cells are found from the world's own grid. Like AC1: an Entity is in the cell that holds the centre of its box,
  and uses resources of its own cell, the larger cells around it, the record's links, or the shared archive.
"""
import functools
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for _p in (REPO, os.path.join(REPO, "forgelib"), os.path.join(REPO, "forgelib", "maps"), os.path.join(REPO, "studio", "engine")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ac3editor import mapdata as M  # noqa: E402
from . import ac2data, templates  # noqa: E402

LAYOUT = "acr_sp"
# An Entity of only these, not moved by the game, is copied / moved as a whole.
PLAIN = {"Visual", "InertComponent", "GuidanceSystem", "EagleVisionComponent", "VisualProxyComponent"}
# These too, as long as none of them holds the Entity's place a second time (it would stay behind).
PLACED = {"Ambient3dSoundComponent", "FXComponent", "SoundEmitterComponent", "FreeRunTargetingMagnetComponent",
          "RigidBodyComponent", "SoftBodyComponent"}
# Resources an Entity can bring along to another cell.
RESOURCES = {ac2data._h(n) for n in ("LODSelector", "Mesh", "MeshShape", "BoxShape", "Material", "TextureSet",
                                     "CollisionMaterial", "TextureMap")}


@functools.lru_cache(maxsize=1)
def schema():
    """Revelations' object schema. Never made the process's current one (mapdata.schema stays AC3's)."""
    import acrlib
    root = acrlib.root()
    if not root:
        raise FileNotFoundError("Configure Revelations SP in File > Settings")
    return M.schema_of(os.path.join(root, acrlib.EXE), os.path.splitext(acrlib.EXE)[0])


@functools.lru_cache(maxsize=1)
def codec():
    return M.Codec(schema())


def decode(body):
    """The typed root of an object body (from its 00 01 mark); ValueError unless it re-encodes byte for byte."""
    C = codec()
    try:
        root = C.decode(body)
        exact = C.encode(root) == body
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"not decodable ({str(exc)[:60]})") from exc
    if not exact:
        raise ValueError("not byte-exact")
    return root


def components(ent):
    out = []
    for c in ent.fields.get("Components", []):
        c = M._obj(c)
        out.append((schema().name_of(c.type_hash), c) if c is not None else ("(linked)", None))
    return out


def plain_reason(root):
    """Why an Entity can't be copied or moved as a whole; None when it can."""
    ent = root.obj
    if schema().name_of(ent.type_hash) != "Entity":
        return "not a plain Entity"
    h = ent.fields.get("Hierarchy")
    if not (isinstance(h, M.Ptr) and h.status == 3):
        return "part of a hierarchy"
    if ent.fields.get("IsStatic") != b"\x01":
        return "moved by the game"
    names = [n for n, _ in components(ent)]
    other = sorted(set(names) - PLAIN - PLACED)
    if other:
        return "has " + ", ".join(other)
    if set(names) & PLACED and _placed_twice(root):
        return "a part of it holds its own place"
    if not any(n in ("Visual", "InertComponent") for n in names):
        return "nothing to see or touch"
    return None


def _placed_twice(root):
    """Whether a number of an Entity besides its matrix is its position (within 1 cm)."""
    M4 = np.frombuffer(root.obj.fields["GlobalMatrix"], "<f4").reshape(4, 4)
    k = int(np.argmax(np.abs(M4[3, :3])))
    x = float(M4[3, k])
    if abs(x) < 2:
        return True                                 # (too near the origin to tell)
    body = codec().encode(root)
    known = body.find(root.obj.fields["GlobalMatrix"]) + 48 + 4 * k
    for o in range(4):
        v = np.frombuffer(body, "<f4", (len(body) - o) // 4, o)
        with np.errstate(invalid="ignore"):
            hits = np.flatnonzero(np.abs(v - x) < .01)
        if any(int(i) * 4 + o != known for i in hits):
            return True
    return False


def member_objects(root):
    """[(uid, the Ref that holds it)] of the Entities a group holds."""
    return [(struct.unpack("<I", r.obj.id)[0], r) for r in root.obj.fields.get("Entities", [])
            if getattr(r, "obj", None) is not None and "GlobalMatrix" in r.obj.fields]


def _alone(root, obj):
    """A group's member as the body of an Entity of its own."""
    import copy
    one = copy.copy(root)
    one.obj = obj
    body = codec().encode(one)
    decode(body)
    return body


def member_body(body, uid):
    """The body of one of a group's objects, as an Entity of its own; ValueError when it can't be edited."""
    root = decode(body)
    ref = next((r for u, r in member_objects(root) if u == uid), None)
    if ref is None:
        raise ValueError("not found in its group")
    one = _alone(root, ref.obj)
    why = plain_reason(decode(one))
    if why:
        raise ValueError(why)
    return one


def edit_group(blob, body_off, moves, removes, bodies=None):
    """A group object with some of its members moved ({uid: matrix}) and some taken out; None when none are left.
    bodies: {uid: the body of a moved member as it is to be}, for the resized ones."""
    at = body_off - 10
    body = bytes(blob[at:])
    root = decode(body)
    M0 = matrix_of(body)
    points, gone = [], []
    for uid, ref in member_objects(root):
        if uid in removes:
            gone.append(ref)
        elif uid in moves:
            new = (bodies or {}).get(uid) or edit_body(_alone(root, ref.obj), moves[uid])
            ref.obj = decode(new).obj
            q = _box_at(new)
            if q is not None:
                v = np.frombuffer(new, "<f4", 6, q).astype(np.float64).reshape(2, 3) + matrix_of(new)[3, :3]
                points += [[v[i >> k & 1, k] for k in range(3)] for i in range(8)]
    f = root.obj.fields
    f["Entities"] = [r for r in f["Entities"] if not any(r is g for g in gone)]
    if gone and not f["Entities"]:
        return None
    if points:                                      # (large enough along the map's axes and its own)
        rel = np.array(points) - M0[3, :3]
        rel = np.vstack([rel, rel @ np.linalg.inv(M0[:3, :3])])
        box = f["BoundingVolume"].fields
        for k, pick, far in (("Min", np.minimum, rel.min(0)), ("Max", np.maximum, rel.max(0))):
            box[k] = pick(np.frombuffer(box[k], "<f4").astype(np.float64), far).astype("<f4").tobytes()
    new = codec().encode(root)
    decode(new)
    if any(g.obj.id in new for g in gone):
        raise ValueError("another part of its group names it")
    out = bytearray(bytes(blob[:at]) + new)
    nl = struct.unpack_from("<I", out, 8)[0]
    struct.pack_into("<I", out, 4, len(out) - nl - 13)
    return out


def eligible(archive):
    """{uid: (record, name, is solid)} of the Entities of the map's cells, alone or in a group, that can be copied and
    moved."""
    from forge import Forge
    seen, twice = {}, set()
    with Forge(os.path.abspath(archive)) as f:
        for rec in f.records:
            if not templates._CELL_RE.match(rec.name):
                continue
            d, first = ac2data.decompress_record(f.read(rec))
            if d is None:
                continue
            for oid, name, kind, body in ac2data.walk_record(d, first):
                if kind == ac2data.T_ENTITY_GROUP:
                    try:
                        root = decode(body)
                        for u, ref in member_objects(root):
                            uid = struct.pack("<I", u)
                            if uid in seen:
                                twice.add(uid)
                            one = decode(_alone(root, ref.obj))
                            if plain_reason(one) is None:
                                seen[uid] = (rec.name, name, any(n == "InertComponent" for n, _ in components(one.obj)))
                    except ValueError:
                        pass
                    continue
                if kind != ac2data.T_ENTITY:
                    continue
                uid = ac2data._uid_bytes(oid)
                if uid in seen:
                    twice.add(uid)
                try:
                    root = decode(body)
                except ValueError:
                    continue
                if plain_reason(root) is None:
                    seen[uid] = (rec.name, name, any(n == "InertComponent" for n, _ in components(root.obj)))
    return {u: v for u, v in seen.items() if u not in twice}


# ------------------------------------------------------------------------------------------- entities --

def _box_at(body):
    """Offset of the Entity's own BoundingVolume corners: the one right before an EntityDescriptor, the last."""
    p = len(body)
    while True:
        p = body.rfind(ac2data.B_BOUNDING_VOL, 0, p)
        if p < 0:
            return None
        if body[p + 36:p + 40] == ac2data.B_ENTITY_DESC:
            return p + 4


def matrix_of(body):
    return np.frombuffer(body, "<f4", 16, 11).astype(np.float64).reshape(4, 4)


def center(body):
    """World centre of the box, the point that decides the cell."""
    q = _box_at(body)
    p = matrix_of(body)[3, :3]
    if q is None:
        return p
    v = np.frombuffer(body, "<f4", 6, q).astype(np.float64)
    return p + (v[:3] + v[3:]) / 2


def edit_body(body, matrix):
    """An Entity (or group) body at `matrix`: its box turned with it (the game adds the pivot to the box and doesn't
    turn it), no distant stand-in, and collision of its own instead of the cell's merged one."""
    root = decode(body)
    f = root.obj.fields
    old = matrix_of(body)
    new = np.asarray(matrix, np.float64).reshape(4, 4).copy()
    if not np.isfinite(new).all() or abs(np.linalg.det(new[:3, :3])) < 1e-9:
        raise ValueError("invalid matrix")
    new[:, 3] = (0.0, 0.0, 0.0, 1.0)
    f["GlobalMatrix"] = new.astype("<f4").tobytes()
    if "FakeCellIndex" in f:
        f["FakeCellIndex"] = b"\xff\xff"
    for name, c in components(root.obj):
        if name == "InertComponent":
            c.fields["IsMerged"] = b"\x00"
    out = bytearray(codec().encode(root))
    if len(out) != len(body):
        raise ValueError("unexpected length")
    turn = np.linalg.inv(old[:3, :3]) @ new[:3, :3]
    q = _box_at(bytes(out))
    if q is not None and not np.allclose(turn, np.eye(3), atol=1e-5):
        v = np.frombuffer(bytes(out), "<f4", 6, q).astype(np.float64).reshape(2, 3)
        box = np.array([[v[i >> k & 1, k] for k in range(3)] for i in range(8)]) @ turn
        out[q:q + 24] = np.array([box.min(0), box.max(0)], "<f4").tobytes()
    out = bytes(out)
    decode(out)
    return out


def edit_blob(blob, body_off, matrix):
    """edit_body on a whole object (its header + name, then the body; body_off: scenebuild's _fields_at)."""
    at = body_off - 10
    return bytearray(bytes(blob[:at]) + edit_body(bytes(blob[at:]), matrix))


def clone(blob, body_off, matrix, name, fresh):
    """(id, object) of a copy of an Entity object: every identity it owns renewed, under `name`."""
    import acr_topology
    body = bytes(blob[body_off - 10:])
    root = decode(body)
    why = plain_reason(root)
    if why:
        raise ValueError(why)
    ids = iter(lambda: struct.pack("<I", fresh()), None)
    uid, new = acr_topology.clone_body(codec(), root, root.obj.fields["GlobalMatrix"], ids)
    new = edit_body(new, matrix)
    nm = name.encode("ascii", "replace")
    kind = struct.unpack_from("<I", blob, 0)[0]
    out = bytearray(struct.pack("<III", kind, 0, len(nm)) + nm + new)
    struct.pack_into("<I", out, 4, len(out) - len(nm) - 13)
    return struct.unpack("<I", uid)[0], out


# ---------------------------------------------------------------------------------------------- sizes --
# (the game's own objects have no size: the matrices don't scale, and an Entity's Scale is 1 but on a few effects)

def split_size(old, matrix):
    """A requested matrix -> (the same without the resizing, the size)."""
    from ac1_scale import split
    return split(old, matrix)


def scale_vertices(vb, size, stride=24):
    """A vertex buffer at another size: each vertex starts with i2 x, y, z, then their step (its sign: the handedness)."""
    a = np.frombuffer(bytes(vb), "<i2").reshape(-1, stride // 2).copy()
    w = a[:, 3].astype(np.int64)
    p = a[:, :3].astype(np.float64) * np.abs(w)[:, None] * size
    step = np.maximum(1, np.ceil(np.abs(p).max(1) / 32767)).astype(np.int64) if len(a) else w
    if len(step) and step.max() > 32767:
        raise ValueError("too large")
    a[:, :3] = np.clip(np.round(p / step[:, None]), -32767, 32767)
    a[:, 3] = np.where(w < 0, -step, step)
    return a.tobytes()


def scale_mesh(blob, size):
    """A Mesh object at another size (same id)."""
    out = bytearray(blob)
    md = out.find(ac2data.B_MESH_DATA)
    if md < 0 or out[md + 5] == 0 or out[md + 6] < 16 or out[md + 6] % 4:
        raise ValueError("its model is animated")
    stride = out[md + 6]
    p = md + 11 + 32 * struct.unpack_from("<I", out, md + 7)[0]
    p += 4 + 32 * struct.unpack_from("<I", out, p)[0]
    n = struct.unpack_from("<I", out, p)[0]
    if n % stride or p + 4 + n > len(out):
        raise ValueError("a mesh of another layout")
    out[p + 4:p + 4 + n] = scale_vertices(out[p + 4:p + 4 + n], size, stride)
    return out


def scale_shape(blob, fields_at, size):
    """A MeshShape object at another size (same id): its vertices, lookup tree and box."""
    from ac3editor import mopp
    b = bytes(blob)
    nv = struct.unpack_from("<I", b, fields_at)[0]
    p = fields_at + 4 + 12 * nv
    v = np.frombuffer(b, "<f4", 3 * nv, fields_at + 4).reshape(-1, 3).astype(np.float64) * size
    q = p + 4 + struct.unpack_from("<I", b, p)[0] + 16
    n = struct.unpack_from("<I", b, q)[0]
    t = np.frombuffer(b, "<u2", n, q + 4).reshape(-1, 3).astype(np.int64)
    v32 = np.ascontiguousarray(v.astype(np.float32))
    code, (ox, oy, oz, sc) = mopp.build(v32, np.ascontiguousarray(t))
    box = np.frombuffer(b, "<f4", 8, len(b) - 32).copy()
    box[:3] *= size
    box[4:7] *= size
    out = bytearray(b[:fields_at + 4] + v32.tobytes() + struct.pack("<I", len(code)) + bytes(code)
                    + struct.pack("<4f", ox, oy, oz, sc) + b[q:-32] + box.astype("<f4").tobytes())
    nl = struct.unpack_from("<I", out, 8)[0]
    struct.pack_into("<I", out, 4, len(out) - nl - 13)
    return out


def edges_of(blob):
    """The climbing edges of an Entity object, as scenebuild.write_guidance takes them."""
    gs = blob.find(ac2data.B_GUIDANCE)
    if gs < 0:
        return []
    n = struct.unpack_from("<I", blob, gs + 5)[0]
    p = gs + 9 + 37 * n
    pts = np.frombuffer(bytes(blob), "<u2", struct.unpack_from("<I", blob, p)[0], p + 4).astype(np.float64).reshape(-1, 3)
    pts = (pts - 32768) * .005
    out = []
    for k in range(n):
        on, sub, i, j = struct.unpack_from("<BIII", blob, gs + 9 + 37 * k + 8)
        m = np.frombuffer(bytes(blob), "<i2", 8, gs + 9 + 37 * k + 21).astype(np.float64).reshape(2, 4)[:, :3] / 510
        if on:
            out.append((pts[i], pts[j], m[0], m[1], sub))
    return out


class Sizer:
    """Resized copies of a map's meshes and collision, made once per size."""

    def __init__(self, world, fresh):
        self.world, self.fresh, self.made = world, fresh, {}
        self.partial = False                        # (the last object has lights or effects, which keep their size)

    def _source(self, oid):
        homes = self.world.where.get(oid)
        if not homes:
            raise ValueError("its model is outside this map")
        ri, o = homes[0]
        return o[2], bytes(self.world.plain[ri][1][o[3]:o[3] + o[4]]), ri

    def _renumber(self, blob, oid):
        out = bytearray(blob)
        at = 12 + struct.unpack_from("<I", out, 8)[0] + 2
        struct.pack_into("<I", out, at, oid)
        return out

    def _resource(self, oid, size):
        """-> (new id, [(id, object, record it comes from)], {old mesh: new mesh})"""
        key = (oid, round(size, 4))
        if key in self.made:
            return self.made[key]
        kind, blob, ri = self._source(oid)
        new = self.fresh()
        at = 12 + struct.unpack_from("<I", blob, 8)[0] + 10
        rows, meshes = [], {}
        if kind == ac2data._h("Mesh"):
            out = scale_mesh(blob, size)
            meshes[oid] = new
        elif kind == ac2data._h("MeshShape"):
            out = scale_shape(blob, at, size)
        elif kind == ac2data._h("LODSelector"):
            import acr_topology
            from ac3codec import Obj, Ref
            root = decode(blob[at - 10:])
            # (an owned descriptor per level of detail)
            for x in acr_topology.visit(root.obj):
                if isinstance(x, Obj) and x is not root.obj and x.id != bytes(4):
                    x.id = struct.pack("<I", self.fresh())
                elif isinstance(x, Ref) and x.obj is None and x.id != bytes(4):
                    m = struct.unpack("<I", x.id)[0]
                    mid, more, _ = self._resource(m, size)
                    rows += more
                    meshes[m] = mid
                    x.id = struct.pack("<I", mid)
            out = bytearray(blob[:at - 10] + codec().encode(root))
        else:
            raise ValueError("its model or collision is of another kind")
        out = self._renumber(out, new)
        nl = struct.unpack_from("<I", out, 8)[0]
        struct.pack_into("<I", out, 4, len(out) - nl - 13)
        decode(bytes(out[12 + nl:]))
        self.made[key] = (new, rows + [(new, bytes(out), ri)], meshes)
        return self.made[key]

    def entity(self, blob, body_off, size):
        """An Entity object resized -> (object, [(id, object, record)] it needs)."""
        import acr_topology
        from ac3codec import Handle, Ref
        from . import scenebuild
        at = body_off - 10
        root = decode(bytes(blob[at:]))
        names = {n for n, _ in components(root.obj)}
        if names & PLACED - {"Ambient3dSoundComponent"}:
            raise ValueError("it moves or has effects: it can't be resized")
        rows, ids = [], {}
        self.partial = False
        for name, c in components(root.obj):
            for k, x in c.fields.items():
                for r in acr_topology.visit(x):
                    if isinstance(r, Ref) and r.obj is None and r.id != bytes(4):
                        oid = struct.unpack("<I", r.id)[0]
                        if (name, k) == ("Visual", "Object") and oid not in self.world.where:
                            self.partial = True
                            continue
                        target = (name, k) == ("Visual", "Object") or name == "InertComponent" and \
                            oid in self.world.where and self.world.where[oid][0][1][2] in (ac2data._h("MeshShape"), ac2data._h("BoxShape"))
                        if target:
                            new, more, meshes = self._resource(oid, size)
                            rows += more
                            ids[oid] = new
                            ids.update(meshes)
        if not ids:
            raise ValueError("a light or an effect: it can't be resized")
        for x in acr_topology.visit(root.obj):
            if isinstance(x, (Ref, Handle)) and struct.unpack("<I", x.id)[0] in ids:
                x.id = struct.pack("<I", ids[struct.unpack("<I", x.id)[0]])
        out = bytearray(bytes(blob[:at]) + codec().encode(root))
        edges = edges_of(bytes(out))
        if edges:
            out = bytearray(scenebuild.write_guidance(bytes(out), body_off, [(a * size, b * size, n0, n1, s) for a, b, n0, n1, s in edges]))
        q = _box_at(bytes(out[at:]))
        if q is not None:
            v = np.frombuffer(bytes(out), "<f4", 6, at + q) * size
            out[at + q:at + q + 24] = v.astype("<f4").tobytes()
        nl = struct.unpack_from("<I", out, 8)[0]
        struct.pack_into("<I", out, 4, len(out) - nl - 13)
        decode(bytes(out[at:]))
        return out, rows


# --------------------------------------------------------------------------------- templates to lend --

# Worlds whose templates name nothing of their own, tried in this order.
LENDERS = ("DataPC_LGS_C04_Galata.forge", "DataPC_LGS_C03_ForumOfOx.forge", "DataPC_ACFE_DenDefence.forge",
           "DataPC_ACFE_Cappadocia.forge")


LENDERS_ACB = ("DataPC_LGS302_Catacombs.forge", "DataPC_LGS306_CloacaMaxima.forge", "DataPC_LGS308_LateranPalac.forge",
               "DataPC_LGS304_TrajanMarket.forge")


def lent_templates(archive, log=print, layout=LAYOUT):
    """The object templates (templates.discover_world's solid_t, vis_t, opaque_t, extra_rows) of another world of the game
    (Revelations', or Brotherhood's for its new maps), for a map that has none: nothing in them is found in that world
    only, but for what a build replaces. None without one."""
    import datafile
    from . import ac2install, scenebuild

    def path(name):
        if layout == LAYOUT:
            import acr_sp_edit
            return str(acr_sp_edit.original_path(name))
        kept = ac2install.original_of(name, "ACB")
        return kept if os.path.exists(kept) else os.path.join(ac2install.live_dir("ACB"), name)
    for name in LENDERS if layout == LAYOUT else LENDERS_ACB:
        if name.lower() == os.path.basename(archive).lower():
            continue
        try:
            src = path(name)
            img = scenebuild.forge_write.ArchiveImage.read(src)
        except (OSError, ValueError):
            continue
        plain = {}
        for i, sf in enumerate(img.files):
            links, pay, tail = templates.split_links(bytes(sf.payload))
            if pay is not None:
                plain[i] = (links, datafile.decompress(pay), datafile.first_chunk_raw_size(pay), tail)
        here = {o[0] for _l, d, f0, _t in plain.values() for o in templates.raw_objects(d, f0)}
        try:
            got = templates.discover_world(img, plain, set(), log=lambda *_a: None, layout=layout,
                                           grid=World(src, img, plain).grid() if layout == LAYOUT else None)
        except (RuntimeError, ValueError):
            continue

        def local(blob, at, own, here=here):
            a = np.frombuffer(bytes(blob[at:]), np.uint8).astype(np.uint32)
            return set(np.unique(a[:-3] | a[1:-2] << 8 | a[2:-1] << 16 | a[3:] << 24).tolist()) & here - set(own)
        out = dict(extra=got["extra_rows"])
        for k in ("solid_t", "vis_t"):
            t = got[k]
            if t is not None and not local(t["te0"], t["body0"], [*t["old"], t["mesh"], t["mat"], t.get("shape", 0)]):
                out[k] = t
        o = got["opaque_t"]
        own = [o["id"], o["set_id"], *(v[0] for v in o["maps"].values())]
        if not local(o["bytes"], o["fields"], own) and not local(o["set_bytes"], o["set_fields"], own):
            out["opaque_t"] = dict(o, cell_links=struct.pack("<I", 0), lent=True)
        if "solid_t" in out and "opaque_t" in out:
            log(f"object templates of {name}")
            return out
    return None


# ---------------------------------------------------------------------------- what can't be taken out --

# (four equal bytes turn up in these; the cell lists, the collision carriers and the navigation meshes are either
# rebuilt with the object gone or only note what an area lies on)
NOT_NAMES = {ac2data._h(n) for n in ("TextureMap", "Animation", "Mesh", "MeshShape", "Skeleton", "GridCellDataBlock",
                                     "NavMeshManager", "DynamicReferenceFastLoadData")}


def _records(archive):
    from forge import Forge
    with Forge(os.path.abspath(archive)) as f:
        for rec in f.records:
            if rec.name != "GlobalMetaFile":
                d, first = ac2data.decompress_record(f.read(rec))
                if d is not None:
                    yield d, first


def named_by(archive, uids, records=None):
    """{uid (int): {(id of the object that names it, its name)}}: what else of the map refers to these objects. records:
    the map's, decompressed [(data, length of the first chunk)], when they are at hand."""
    from .scenebuild import B_MULTI_INERT
    out = {}
    if not uids:
        return out
    want = np.array(sorted(uids), "<u4")
    top = np.zeros(1 << 24, bool)
    top[want >> 8] = True
    for d, first in records if records is not None else _records(archive):
        found = []
        for o in range(4):
            a = np.frombuffer(d, "<u4", max(0, (len(d) - o) // 4), o)
            i = np.flatnonzero(top[a >> 8])
            i = i[want[np.minimum(np.searchsorted(want, a[i]), len(want) - 1)] == a[i]]
            found += [(4 * int(x) + o, int(a[x])) for x in i]
        if not found:
            continue
        rows = list(templates.raw_objects(d, first))
        starts = np.array([r[3] for r in rows])
        inside = {}
        for at, uid in found:
            k = int(np.searchsorted(starts, at, "right")) - 1
            if k < 0:
                continue
            oid, name, kind, start, size, fields = rows[k]
            if oid == uid or at >= start + size or kind in NOT_NAMES:
                continue
            if kind == ac2data.T_ENTITY and B_MULTI_INERT in d[start:start + size]:
                continue
            if kind == ac2data.T_ENTITY_GROUP:
                if oid not in inside:
                    try:
                        inside[oid] = {u for u, _ in member_objects(decode(bytes(d[fields - 10:start + size])))}
                    except ValueError:
                        inside[oid] = set()
                if uid in inside[oid]:
                    continue
            out.setdefault(uid, set()).add((oid, name))
    return out


def set_cutout(blob, fields_at):
    """A Material object as an alpha-tested one (the pixel cut at 96, both faces drawn)."""
    root = decode(bytes(blob[fields_at - 10:]))
    for k, v in (("AlphaTestValue", 96), ("AlphaTestEnabled", 1), ("TwoSided", 1)):
        if len(root.obj.fields.get(k, b"")) != 1:
            raise ValueError("unknown Material")
        root.obj.fields[k] = bytes([v])
    return bytes(blob[:fields_at - 10]) + codec().encode(root)


# ------------------------------------------------------------------------------------------- the grid --

class World:
    """The streaming cells of a map and where each resource is."""

    def __init__(self, archive, img, plain):
        import native_placement as P
        self.P = P
        self.layout, bounds = P.acr_grid(archive, schema(), want_layout=True)
        self.bounds = {int(n[4:9]): r for n, r in bounds.items()}
        self.plain = plain
        self.rec = {templates.record_name(sf): i for i, sf in enumerate(img.files)}
        self.name = {i: n for n, i in self.rec.items()}
        self.where = {}
        for ri, (_l, d, first, _t) in plain.items():
            for o in templates.raw_objects(d, first):
                if o[2] in RESOURCES:
                    self.where.setdefault(o[0], []).append((ri, o))

    def grid(self):
        size, ox, oy, width = self.layout
        return (float(ox), float(oy), float(size), int(width))

    def cell_at(self, point, home=None):
        """The cell for an Entity whose box is centred at `point`: home while inside, else the same level's, else a
        larger one's (cells are never created: a larger one is loaded too)."""
        P = self.P
        if home in self.bounds and P.within(self.bounds[home], point):
            return home
        side = lambda n: self.bounds[n][2] - self.bounds[n][0]
        size = side(home) if home in self.bounds else 0
        here = [n for n, r in self.bounds.items() if P.within(r, point)]
        up = [n for n in here if side(n) >= size]
        if up:
            return min(up, key=side)
        if here:
            return max(here, key=side)
        if home is not None:
            return home
        raise ValueError("outside the streaming grid of the map")

    def _loaded(self, cell):
        r = self.bounds[cell]
        names = [f"Cell{n:05d}_DataBlock" for n, o in self.bounds.items() if self.P.contains(o, r)]
        return {self.rec[n] for n in names if n in self.rec}

    def _links(self, ri):
        links = self.plain[ri][0]
        return dict(struct.unpack_from("<II", links, 4 + 8 * k) for k in range(struct.unpack_from("<I", links, 0)[0]))

    def closure(self, blob, src_ri, cell):
        """([[id, object]], {link: kind}): what `blob` (from record src_ri) needs that `cell` would not have."""
        loaded = self._loaded(cell)
        have = {}
        for ri in loaded:
            have.update(self._links(ri))
        rows, links, queue = {}, {}, [(blob, src_ri)]
        while queue:
            data, ri = queue.pop()
            src_links = self._links(ri)
            a = np.frombuffer(bytes(data), np.uint8).astype(np.uint32)
            if len(a) < 4:
                continue
            for x in np.unique(a[:-3] | a[1:-2] << 8 | a[2:-1] << 16 | a[3:] << 24).tolist():
                if x in src_links and x not in have:
                    links[x] = src_links[x]
                if x in rows or x not in self.where or x in have or x in src_links:
                    continue
                homes = self.where[x]
                if any(h in loaded for h, _ in homes):
                    continue
                hri, o = next((h for h in homes if h[0] == ri), homes[0])
                # a record of its own (a texture) is linked to, not copied
                if not templates._CELL_RE.match(self.name[hri]):
                    continue
                obj = bytes(self.plain[hri][1][o[3]:o[3] + o[4]])
                rows[x] = [x, obj]
                queue.append((obj, hri))
        return list(rows.values()), links


# --------------------------------------------------------------------------------------------- checks --

def check_objects(src, dest):
    """Every object the build added or changed, decoded with the game's own schema -> [problem]."""
    from forge import Forge
    bad = []
    known = {ac2data._h(n) for n in ("Entity", "EntityGroup", "Mesh", "MeshShape", "Material", "TextureSet",
                                     "TextureMap", "LODSelector", "GridCellDataBlock", "CollisionMaterial")}
    with Forge(os.path.abspath(src)) as a, Forge(os.path.abspath(dest)) as b:
        before = {}
        for r in a.records:
            before.setdefault(r.name, r)
        for r in b.records:
            if r.name == "GlobalMetaFile":
                continue
            raw = b.read(r)
            old = before.get(r.name)
            oraw = a.read(old) if old is not None else None
            if raw == oraw:
                continue
            d, first = ac2data.decompress_record(raw)
            if d is None:
                bad.append(f"{r.name}: unreadable")
                continue
            orig = {}
            if oraw is not None:
                od, of = ac2data.decompress_record(oraw)
                if od is not None:
                    orig = {(o, k): body for o, _n, k, body in ac2data.walk_record(od, of)}
            seen = set()
            for oid, name, kind, body in ac2data.walk_record(d, first):
                if oid in seen and (oid, kind) not in orig:
                    bad.append(f"{r.name}/{name}: id twice")
                seen.add(oid)
                if kind in known and orig.get((oid, kind)) != body:
                    try:
                        decode(body)
                    except ValueError as exc:
                        bad.append(f"{r.name}/{name}: {exc}")
    return bad
