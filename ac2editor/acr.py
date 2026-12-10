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
    other = sorted(set(names) - PLAIN)
    if other:
        return "has " + ", ".join(other)
    if not any(n in ("Visual", "InertComponent") for n in names):
        return "nothing to see or touch"
    return None


def eligible(archive):
    """{uid: (record, name, is solid)} of the Entities of the map's cells that can be copied and moved."""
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
