"""The people of a Brotherhood singleplayer map, read to be shown (not changed): its NPC groups and its civilian areas.

Groups: every entity with a GameplayCoordinator whose logic brings people in (SpawningSpecifications, 0x23CC8020):
guard posts, patrols, blocking guards, ambushes, people living their life in the streets (GcLCrowdLife), ... Each
one: where it is, who comes (the characters' records, by their SpawnNPCParams' DynamicReference; of a spec's several,
the commonest), where they stand (a spec's place by the owner, 0x43FE7B5C / 0x62701528), and a patrol's path (its
PatrolPathSelector, 0xCC0ED33B -> a PatrolPath's points, 0x230AA510). Its side ("guards", "factions", "civilians")
comes from its characters: CR_E_ the Borgia's soldiers, CR_G_ the thieves, courtesans, mercenaries...

Civilian areas: the RegionLayouts' RegionCells (rows of their own here, as in Rome), each with the shapes of its ground
seen from above (0xE5178F36 -> MeshShapes, at height 0: the game takes a spot's height from the navigation) and what
lives there (0x14CFAF09 -> a CrowdDutyRegion, by name - "Vatican Street": its Density, its CrowdFractions by weight,
0xAE0BB9A5, each with the characters that come). Drawn by their outline, each corner at the height of the nearest place
where people stand (the groups on the ground: civilians, posts, blocking guards).
"""

import json
import math
import os
import struct
import time
from collections import Counter, defaultdict

import numpy as np

from . import ac2data as D, newmap as N, templates
from forge import Forge

VERSION = 2
SPAWNS, NPCS, REF, CHARACTER = "0x23CC8020", "0xB69F0958", "0xB7FAB88F", "0x80064669"
PLACE, OFFSET = "0x43FE7B5C", "0x62701528"
SELECTOR, POINTS = "0xCC0ED33B", "0x230AA510"
SHAPES, DUTY, FRACTIONS, WEIGHT = "0xE5178F36", "0x14CFAF09", "0x92290968", "0xAE0BB9A5"
T_COORD = D._h("GameplayCoordinatorComponent")
T_SPEC = D._h("SpawningSpecification")
T_BUILDER = 0x971A842E                                  # (the class the civilians' characters are, CR_F_Mid...)
T_LAYOUT, T_DUTY, T_SHAPE = D._h("RegionLayout"), D._h("CrowdDutyRegion"), D._h("MeshShape")
KINDS = {"GcLGuardPost": "post", "GcLPatrol": "patrol", "GcLBlockingGuards": "blocking", "GcLGuardAmbush": "ambush",
         "GcLSocialize": "chat", "GcLVigilantes": "vigilantes", "GcLHarassers": "harassers",
         "GcLGroupManipulation": "hire", "GcLCrowdLife": "life", "GcLCivilianSocialize": "chat",
         "GcLCivilianPatrol": "patrol"}
GROUND = {"life", "post", "blocking", "chat", "harassers", "hire"}    # (where people stand on the street, mostly)


def _many(v):
    """A list field's items (AC2 holds some of Brotherhood's lists as one value: a spawning's one SpawnNPCParams)."""
    return [] if v is None else v if isinstance(v, list) else [v]


def _obj(v):
    return v if hasattr(v, "fields") else N.M._obj(v)


def _uid(v):
    i = getattr(v, "id", None)
    return int.from_bytes(i, "little") if isinstance(i, (bytes, bytearray)) and len(i) == 4 else 0


def _objects(o):
    yield o
    for v in o.fields.values():
        for x in (v if isinstance(v, list) else [v]):
            y = _obj(x)
            if y is not None and hasattr(y, "fields"):
                yield from _objects(y)


def _rows(forge):
    """(record, decompressed data, its rows) for every record."""
    for rec in forge.records:
        if rec.name == "GlobalMetaFile":
            continue
        d, first = D.decompress_record(forge.read(rec))
        if d is not None:
            yield rec, d, list(templates.raw_objects(d, first))


def _keys(forge):
    """Record names by their key (the index entry's, what handles name)."""
    import forge as F
    out, fh, at = {}, forge._fh, forge.index_offset + F.DESCRIPTOR_OFFSET
    while at not in (0, 0xFFFFFFFFFFFFFFFF):
        fh.seek(at)
        d = fh.read(F.DESCRIPTOR_SIZE)
        count, entries, nxt, _, metas = struct.unpack_from("<I4xQQI4xQ", d)
        fh.seek(entries)
        e = fh.read(count * F.ENTRY_SIZE)
        fh.seek(metas)
        m = fh.read(count * F.META_SIZE)
        for i in range(count):
            key = struct.unpack_from("<I", e, i * F.ENTRY_SIZE + 8)[0]
            out[key] = m[i * F.META_SIZE + 44:i * F.META_SIZE + 160].split(b"\0")[0].decode("latin-1")
        at = nxt
    return out


def _body(d, r):
    return d[r[5] - 10:r[3] + r[4]]


def _r(v):
    return [round(float(x), 2) for x in v]


def _characters(o):
    """The characters an object's SpawnNPCParams name -> Counter of record keys."""
    found = Counter()
    for x in _objects(o):
        ref = _obj(x.fields.get(REF)) if REF in x.fields and "0x6FE4800B" in x.fields else None
        if ref is not None and _uid(ref.fields.get(CHARACTER)):
            found[_uid(ref.fields[CHARACTER])] += 1
        elif "EntityBuilder" in x.fields and _uid(x.fields["EntityBuilder"]):    # (AC2's: a Ref to the character)
            found[_uid(x.fields["EntityBuilder"])] += 1
    return found


def _group(e, name, schema):
    """A coordinator entity -> its group, or None (no one comes)."""
    logic = None
    for c in e.fields.get("Components", []):
        c = _obj(c)
        if c is not None and "Coordinator" in c.fields:
            g = _obj(c.fields["Coordinator"])
            logic = _obj(g.fields.get("0x75A2E7D0")) if g is not None else None
    m = e.fields.get("GlobalMatrix")
    if logic is None or not isinstance(m, (bytes, bytearray)) or len(m) != 64:
        return None
    # its spawnings: Brotherhood's in a list (0x23CC8020); AC2's often one (0x8200F4C0) - so all those inside it
    specs = _many(logic.fields.get(SPAWNS)) or [x for x in _objects(logic) if x is not logic and x.type_hash == T_SPEC]
    if not specs:
        return None
    m = struct.unpack("<16f", m)
    people, places = Counter(), []
    for s in specs:
        s = _obj(s)
        if s is None:
            continue
        chars = Counter()
        for n in _many(s.fields.get(NPCS)):
            chars += _characters(_obj(n)) if _obj(n) is not None else Counter()
        if chars:
            people[chars.most_common(1)[0][0]] += 1
        place = _obj(s.fields.get(PLACE))
        off = place.fields.get(OFFSET) if place is not None else None
        if isinstance(off, (bytes, bytearray)) and len(off) >= 12:
            x, y, z = struct.unpack("<3f", off[:12])
            places.append(_r([m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13],
                              m[2] * x + m[6] * y + m[10] * z + m[14]]))
    if not people:
        return None
    logic_name = schema.name_of(logic.type_hash) or f"{logic.type_hash:08X}"
    g = dict(name=name, logic=logic_name, kind=KINDS.get(logic_name, "other"), at=_r(m[12:15]),
             facing=round(math.degrees(math.atan2(-m[4], m[5])), 1), count=sum(people.values()),
             people=people, places=places)
    sel = _obj(logic.fields.get("PatrolPathSelector"))
    if sel is not None and _uid(sel.fields.get(SELECTOR)):
        g["path_id"] = _uid(sel.fields[SELECTOR])
    return g


def _side(people):
    n = Counter()
    for who, k in people.items():
        n["guards" if who.startswith("CR_E_") else "factions" if who.startswith("CR_G_") else "civilians"] += k
    return n.most_common(1)[0][0] if n else "civilians"


class _Nearest:
    """The nearest of some points on the plane, for many questions (a grid of 16 m: numpy only, no scipy in Studio's
    Python)."""

    SIZE = 16.0

    def __init__(self, pts):
        self.pts = np.asarray(pts, dtype=np.float64)
        cells = np.floor(self.pts / self.SIZE).astype(np.int64)
        self.grid = defaultdict(list)
        for i, (x, y) in enumerate(cells):
            self.grid[x, y].append(i)
        self.grid = {k: np.array(v) for k, v in self.grid.items()}

    def __call__(self, q):
        out = np.empty(len(q), dtype=np.int64)
        for n, p in enumerate(np.asarray(q, dtype=np.float64)):
            cx, cy = np.floor(p / self.SIZE).astype(np.int64)
            best, found, ring = -1, np.inf, 0
            while ring < 64:
                cand = [self.grid[k] for k in ((cx + i, cy + j) for i in range(-ring, ring + 1)
                                               for j in range(-ring, ring + 1) if max(abs(i), abs(j)) == ring)
                        if k in self.grid]
                if cand:
                    c = np.concatenate(cand)
                    d = ((self.pts[c] - p) ** 2).sum(1)
                    if d.min() < found:
                        found, best = d.min(), int(c[d.argmin()])
                if best >= 0 and (ring * self.SIZE) ** 2 >= found:          # (nothing nearer further out)
                    break
                ring += 1
            out[n] = best if best >= 0 else int((((self.pts - p) ** 2).sum(1)).argmin())
        return out


def _outline(tris):
    """The edges of a set of triangles that only one of them has."""
    edges = Counter()
    for t in tris:
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edges[(a, b) if a <= b else (b, a)] += 1
    return [e for e, k in edges.items() if k == 1]


def read(path, log=print):
    """The map's groups and civilian areas -> {"groups": [...], "areas": [...]} (see the module's docstring)."""
    from . import gameread
    worlds = gameread.worlds_for(path)              # (Brotherhood's, or Revelations' with Brotherhood's field names)
    codec, schema = worlds.codec, worlds.schema
    t0 = time.time()
    names = {}
    groups, paths, cells, duties, inner = [], defaultdict(list), [], {}, {}
    coord, spec = struct.pack("<I", T_COORD), struct.pack("<I", T_SPEC)
    with Forge(path) as forge:
        names.update(_keys(forge))
        for rec, d, rows in _rows(forge):                       # (1: the groups, the areas, what lives in them)
            for r in rows:
                if r[2] == T_BUILDER:                           # (a character made of parts: CR_F_Rich...)
                    names.setdefault(r[0], r[1])
                if r[2] in (D.T_ENTITY, D.T_ENTITY_GROUP):
                    b = d[r[3]:r[3] + r[4]]
                    if coord not in b or spec not in b:
                        continue
                    try:
                        tree = codec.decode(_body(d, r))
                    except Exception:  # noqa: BLE001
                        continue
                    found = [(tree.obj, r[1])] if r[2] == D.T_ENTITY else [
                        (o, f"{r[1]}/{k}") for k, o in enumerate(x for x in _objects(tree.obj)
                                                                 if schema.name_of(x.type_hash) == "Entity")]
                    for e, name in found:
                        g = _group(e, name, schema)
                        if g is not None:
                            groups.append(g)
                            if "path_id" in g:
                                paths[g.pop("path_id")].append(g)
                elif r[2] == T_LAYOUT:
                    try:
                        lay = codec.decode(_body(d, r)).obj
                    except Exception:  # noqa: BLE001
                        continue
                    cells += _many(lay.fields.get("Cell"))
                    for o in _objects(lay):                     # (AC2's shapes are inside the layout, not rows)
                        if o.type_hash == T_SHAPE and len(o.id or b"") == 4:
                            inner[struct.unpack("<I", o.id)[0]] = o
                elif r[2] == T_DUTY:
                    try:
                        duties[r[0]] = (r[1], codec.decode(_body(d, r)).obj)
                    except Exception:  # noqa: BLE001
                        pass
        def flat(o):
            vs = [struct.unpack("<2f", v[:8]) for v in _many(o.fields.get("Vertices"))]
            ix = [struct.unpack("<H", i)[0] for i in _many(o.fields.get("IndicesTriangles"))]
            return [tuple(_r(vs[ix[k + j]])) for k in range(0, len(ix) - 2, 3) for j in range(3)
                    if all(ix[k + q] < len(vs) for q in range(3))]

        shapes = {_uid(s): None for c in cells for s in _many(_obj(c).fields.get(SHAPES))}
        for k in shapes:
            if k in inner:
                shapes[k] = flat(inner[k])
        missing = any(v is None for v in shapes.values())
        for rec, d, rows in _rows(forge) if (paths or missing) else ():     # (2: their shapes and paths)
            for r in rows:
                if r[0] in shapes and r[2] == T_SHAPE and shapes[r[0]] is None:
                    shapes[r[0]] = flat(codec.decode(_body(d, r)).obj)
                elif r[0] in paths:
                    try:
                        o = codec.decode(_body(d, r)).obj
                    except Exception:  # noqa: BLE001
                        continue
                    pts = []
                    for p in _many(o.fields.get(POINTS)):
                        at = _obj(p).fields.get("GlobalPosition") if _obj(p) is not None else None
                        if isinstance(at, (bytes, bytearray)) and len(at) >= 12:
                            pts.append(_r(struct.unpack("<3f", at[:12])))
                    for g in paths.pop(r[0]):
                        g["path"] = pts

    def name_of(k):
        return names.get(k, f"{k:08X}")

    for g in groups:
        g["people"] = {name_of(k): n for k, n in g["people"].items()}
        g["side"] = _side(g["people"])
    standing = np.array([g["at"] for g in groups if g["kind"] in GROUND] or [[0, 0, 0]], dtype=np.float64)
    nearest = _Nearest(standing[:, :2])
    areas = []
    for c in cells:
        c = _obj(c)
        name, duty = duties.get(_uid(c.fields.get(DUTY)), ("", None))
        flat = [p for s in _many(c.fields.get(SHAPES)) for p in (shapes.get(_uid(s)) or [])]
        tris = [flat[k:k + 3] for k in range(0, len(flat) - 2, 3)]
        edges = _outline(tris)
        if not edges:
            continue
        ends = np.array([p for e in edges for p in e], dtype=np.float64)      # (each corner at the nearest standing height)
        near = standing[nearest(ends[:, :2]), 2]
        seg = [round(float(v), 2) for k, e in enumerate(edges)
               for v in (*e[0], near[2 * k], *e[1], near[2 * k + 1])]
        area = dict(name=name, density=None, people=[], lines=seg)
        if duty is not None:
            dens = duty.fields.get("Density")
            if isinstance(dens, (bytes, bytearray)) and len(dens) == 4:
                area["density"] = round(struct.unpack("<f", dens)[0], 3)
            who = Counter()
            for f in _many(duty.fields.get(FRACTIONS)):
                f = _obj(f)
                w = f.fields.get(WEIGHT)
                w = struct.unpack("<f", w)[0] if isinstance(w, (bytes, bytearray)) and len(w) == 4 else 1.0
                chars = _characters(f)
                for k, n in chars.items():
                    who[name_of(k)] += w * n / sum(chars.values())
            total = sum(who.values()) or 1
            area["people"] = [[n, round(w / total, 3)] for n, w in who.most_common()]
        areas.append(area)
    log(f"people of {os.path.basename(path)}: {len(groups)} groups, {len(areas)} civilian areas "
        f"({time.time() - t0:.0f} s)")
    return dict(version=VERSION, groups=groups, areas=areas)


def cached(path, log=print):
    """read(), kept in the workspace's cache by the file's size and time."""
    from ac3editor.mapdata import CACHE
    st = os.stat(path)
    cp = os.path.join(CACHE, f"{os.path.basename(path)}_{st.st_size}_{int(st.st_mtime)}_people_v{VERSION}.json")
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as fh:
            return json.load(fh)
    out = read(path, log=log)
    os.makedirs(CACHE, exist_ok=True)
    with open(cp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(cp + ".tmp", cp)
    return out


if __name__ == "__main__":
    import sys
    res = read(sys.argv[1])
    print(Counter((g["side"], g["kind"]) for g in res["groups"]).most_common())
    print(Counter(p for g in res["groups"] for p in g["people"]).most_common(25))
    for g in [g for g in res["groups"] if g["kind"] == "patrol"][:2]:
        print(g)
    for a in res["areas"][:8]:
        print(a["name"], a["density"], len(a["lines"]) // 6, a["people"][:5])
    if len(sys.argv) > 2:
        json.dump(res, open(sys.argv[2], "w"))
