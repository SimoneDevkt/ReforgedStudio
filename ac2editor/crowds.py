"""Civilian zones and routes for new Brotherhood maps."""

import math
import re
import struct
from collections import defaultdict
from dataclasses import dataclass
from itertools import count

import numpy as np

from . import crowd_routes, newmap as N
from ac3codec.codec import Obj, clone
from ac3editor import duplicate, mopp, navgen


LAYOUT = 0xB14B6F02
SHAPE = 0xB14B6F09
DUTY = 0xB14B6F07
CHARACTERS = {0x50BD5C5B, 0x50BD5DF4, 0x50BD674D, 0x50BD692C}
BUILDER = 0x98970B21
FOLEY = 0xA390811B
CHARACTER_SETS = {"mixed": CHARACTERS, "women": {0x50BD5C5B, 0x50BD5DF4},
                  "men": {0x50BD674D, 0x50BD692C}}
# Who lives in a zone, beyond the VR room's pilgrims (CHARACTER_SETS): the room's own EntityBuilders - a crowd kind,
# its characters by weight, as Rome's districts have them (Rennaissance Avenue: rich, middle, poor) - or a character
# record of its own (the monk). residents name: [(the block it is in, or None: a record, its id, weight)]. Each is a
# CrowdFraction of the zone's CrowdDutyRegion (0x92290968, weight 0xAE0BB9A5), its SpawnNPCParams' DynamicReference
# naming it (0x5C815D26, extra 0: an object - copied into HOME with what it uses -, 1: a record).
PRESETS = {
    "farmers": [("Cell00321_DataBlock", 0x580C8742, 1.0)],          # CR_C_Farmer
    "townsfolk": [("Cell00162_DataBlock", 0x32526061, 1.0)],        # CR_C_Mid: farmers and townsfolk
    "middle": [("Cell00021_DataBlock", 0x451CF91E, 1.0)],           # CR_F_Mid
    "rich": [("Cell00321_DataBlock", 0x7BBE6222, 1.0)],             # CR_F_Rich
    "poor": [("Cell00180_DataBlock", 0x1153DC6A, 1.0)],             # CR_S_Poor
    "monks": [(None, 0xDED1080D, 1.0)],                             # CR_R_Monk_m_A
    "cardinals": [(None, 0x8D041185, 1.0)],                         # CR_Vt_Cardinal: Rome's archive's (rome.py)
    "vatican": [(None, 0x8D041185, 0.75), ("Cell00321_DataBlock", 0x7BBE6222, 0.25)],     # as Rome's Vatican Avenue
    "city": [("Cell00321_DataBlock", 0x7BBE6222, 0.3), ("Cell00021_DataBlock", 0x451CF91E, 0.35),
             ("Cell00180_DataBlock", 0x1153DC6A, 0.35)],
}
FRACTIONS, WEIGHT, DYNREF, DYNID = "0x92290968", "0xAE0BB9A5", "0x5C815D26", "0x80064669"
FLOW_DONOR = "DataBlock_VRT_Nav_Basic"
FLOW_TEMPLATE = 0xDA27F93D
LAYOUT_LIST = "0x6DDA406F"
T_NAV = N.ac2data._h("NavMeshManager")


@dataclass
class Zone:
    lo: np.ndarray
    hi: np.ndarray
    density: float
    path: np.ndarray
    width: float
    closed: bool
    bidir: bool
    residents: str
    rebuild: bool
    spawn_only: bool

    def cells(self):
        x0, y0 = np.floor((self.lo - crowd_routes.ORIGIN) / crowd_routes.SIZE).astype(int)
        x1, y1 = np.ceil((self.hi - crowd_routes.ORIGIN) / crowd_routes.SIZE).astype(int)
        return {y * crowd_routes.WIDTH + x for y in range(y0, y1) for x in range(x0, x1)}


def settings(spec):
    """Validate editor inputs, including the original single-zone project format."""
    zones = []
    levels = spec if isinstance(spec, list) else [spec]
    if levels and all(isinstance(z, Zone) for z in levels):
        return levels
    for edit in levels:
        try:
            bounds = np.asarray(edit["bounds"], dtype=np.float64)
            path = np.asarray([(*p, 0) if len(p) == 2 else p for p in edit["path"]], dtype=np.float64)
            density = float(edit["density"])
            width = float(edit.get("width", 2.5))
            closed = edit.get("closed", True)
            bidir = edit.get("bidirectional", True)
            residents = edit.get("residents", "mixed")
            rebuild = edit.get("rebuild", False)
            spawn_only = edit.get("spawn_only", False)
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError("Each civilian zone needs bounds, a density and a route.") from exc
        if bounds.shape != (4,) or not np.isfinite(bounds).all():
            raise ValueError("Enter four finite crowd zone bounds.")
        if path.ndim != 2 or path.shape[1] != 3 or len(path) < (3 if closed else 2) or not np.isfinite(path).all():
            raise ValueError("Enter finite XYZ points: at least three for a loop, or two for an open route.")
        lo, hi = bounds[:2], bounds[2:]
        if np.any(lo < -256) or np.any(hi > 256) or np.any(hi - lo < 3):
            raise ValueError("Keep the crowd zone inside the map's 512 m streaming grid and at least 3 m wide.")
        if np.any(path[:, :2] < lo) or np.any(path[:, :2] > hi):
            raise ValueError("Put every crowd waypoint inside its zone.")
        if not math.isfinite(density) or not 0 <= density <= 0.5:
            raise ValueError("Crowd density must be between 0 and 0.5.")
        if not math.isfinite(width) or not 1 <= width <= 8:
            raise ValueError("Crowd path width must be between 1 and 8 m.")
        if residents not in CHARACTER_SETS and residents not in PRESETS or not all(isinstance(v, bool) for v in (closed, bidir, rebuild, spawn_only)):
            raise ValueError("Invalid crowd population or route option.")
        zones.append(Zone(lo, hi, density, path, width, closed, bidir, residents, rebuild, spawn_only))
    return zones


def clip_polygon(poly, axis, limit, sense):
    result = []
    for a, b in zip(poly, np.roll(poly, -1, axis=0)):
        inside, after = sense * (a[axis] - limit) >= 0, sense * (b[axis] - limit) >= 0
        if inside:
            result.append(a)
        if inside != after:
            result.append(a + (b - a) * ((limit - a[axis]) / (b[axis] - a[axis])))
    return np.asarray(result)


def holes_of(zone, zones):
    """The smaller zones (of two as large, the earlier) over this one: their ground is theirs."""
    rank = {id(z): (float(np.prod(z.hi - z.lo)), i) for i, z in enumerate(zones)}
    return [z for z in zones if rank[id(z)] < rank[id(zone)] and np.all(np.maximum(z.lo, zone.lo) < np.minimum(z.hi, zone.hi))]


def without(polygon, holes):
    """A polygon cut along each hole's four lines (right across, so that neighbours still share whole edges), less
    what is inside a hole."""
    parts = [polygon]
    for hole in holes:
        for axis, limit in ((0, hole.lo[0]), (0, hole.hi[0]), (1, hole.lo[1]), (1, hole.hi[1])):
            parts = [q for p in parts for q in (clip_polygon(p, axis, limit, 1), clip_polygon(p, axis, limit, -1))
                     if len(q) >= 3 and np.any(np.ptp(q[:, :2], axis=0) > 1e-6)]
        parts = [p for p in parts if not (np.all(p[:, :2].mean(0) > hole.lo) and np.all(p[:, :2].mean(0) < hole.hi))]
    return parts


def geometry(zone, index, holes=()):
    """The zone's walkable ground (at its route's height), seen from above, with its holes."""
    axes = [(0, zone.lo[0], 1), (0, zone.hi[0], -1), (1, zone.lo[1], 1), (1, zone.hi[1], -1)]
    segments = list(crowd_routes.split_path(zone.path, zone.closed))
    starts = np.asarray([a for a, _ in segments])
    spans = np.asarray([b - a for a, b in segments])
    length2 = np.sum(spans[:, :2] ** 2, axis=1)
    vertices, indices = {}, []
    for _, triangle in index.tris:
        if np.any(triangle[:, :2].max(0) <= zone.lo) or np.any(triangle[:, :2].min(0) >= zone.hi):
            continue
        center = triangle.mean(0)
        t = np.clip(np.sum((center[:2] - starts[:, :2]) * spans[:, :2], axis=1) / length2, 0, 1)
        closest = starts + spans * t[:, None]
        best = np.argmin(np.sum((closest[:, :2] - center[:2]) ** 2, axis=1))
        if abs(closest[best, 2] - center[2]) > 1.5:
            continue
        polygon = triangle
        for axis, limit, sense in axes:
            polygon = clip_polygon(polygon, axis, limit, sense)
            if len(polygon) < 3:
                break
        for v in (part[[0, j, j + 1]] for part in without(polygon, holes) for j in range(1, len(part) - 1)):
            cross = np.linalg.det(v[1:, :2] - v[0, :2])
            if abs(cross) < 1e-5:
                continue
            if cross < 0:
                v = v[[0, 2, 1]]
            ids = tuple(vertices.setdefault(tuple(np.round(p, 4)), len(vertices)) for p in v)
            if len(set(ids)) == 3:
                indices.append(ids)
    if not indices:
        raise ValueError("The civilian zone has no walkable surface at the route's height.")
    if len(vertices) > 65535 or len(indices) >= 32768:
        raise ValueError("The civilian zone has too many triangles for Brotherhood; use smaller zones.")
    adjacent = np.full((len(indices), 3), -32, dtype="<i2")
    edges = {}
    for i, triangle in enumerate(indices):
        for slot, (a, b) in enumerate(zip(triangle, triangle[1:] + triangle[:1])):
            previous = edges.pop((b, a), None)
            if previous is None:
                edges[a, b] = (i, slot)
            else:
                adjacent[previous] = i
                adjacent[i, slot] = previous[0]
    flat = np.array(list(vertices), dtype="<f4")
    flat[:, 2] = 0              # every stock map's regions lie at height 0, Rome's hills too: the game takes a
    #                             spot's height from the navigation, and fills no region that isn't there
    return flat, np.array(indices, dtype="<u2"), adjacent


def unpack(raw):
    links, packed, tail = N.templates.split_links(raw)
    return links, N.datafile.decompress(packed), N.datafile.first_chunk_raw_size(packed), tail


def packed(record):
    links, data, first, tail = record
    return links + N.datafile.compress(data, first_chunk=first, pack=True)[4:] + tail


def body(data, row):
    return data[row[5] - 10:row[3] + row[4]]


def uid(ref):
    return int.from_bytes(ref.id, "little")


def replace(data, first, row, encoded, declared_size=None):
    _, _, _, start, size, fields = row
    header = bytearray(data[start:fields - 10])
    struct.pack_into("<I", header, 4, len(encoded) - 1 if declared_size is None else declared_size)
    return N._put(data, first, row[0], bytes(header) + encoded)


def replace_world(record, codec, layout_ref, zones, fresh):
    links, data, first, tail = record
    world = next(row for row in N.templates.raw_objects(data, first) if row[2] == N.T_WORLD)
    tree = codec.decode(body(data, world))
    refs = N.M._obj(tree.obj.fields["RegionLayoutManager"]).fields[LAYOUT_LIST]
    if any(uid(ref) == LAYOUT for ref in refs):
        raise ValueError("Build the crowd from the original empty Studio map.")
    refs.insert(0, layout_ref)
    data = replace(data, first, world, codec.encode(tree))

    layout = next(row for row in N.templates.raw_objects(data, first) if row[0] == LAYOUT)
    tree = codec.decode(body(data, layout))
    fields = tree.obj.fields
    proto = fields["Cell"][0]
    if uid(proto.fields["0x14CFAF09"]) != DUTY:
        raise ValueError("Unsupported VR Room crowd template.")
    loading = N.M._obj(fields["0x371E1DF7"]).fields
    shape_ref = next(ref for ref in loading["0xFCD6821B"] if uid(ref) == SHAPE)
    fields["Cell"], loading["0xFCD6821B"] = [], []
    fields["DataLayerFilter"].fields["LayerActions"] = []
    for cell_id, duty, shape, (vertices, indices, adjacent) in zones:
        cell = clone(proto)
        # A cloned RegionCell owns its adjacency object. Reusing the donor's
        # nested IDs would let several regions publish the same objects.
        ids = {i: id_bytes(fresh()) for i in dict.fromkeys(duplicate.object_ids(cell)) if i != cell.id}
        ids[cell.id] = id_bytes(cell_id)
        renew_objects(cell, ids)
        values = cell.fields
        values["0x14CFAF09"].id = id_bytes(duty)
        shape_handle = clone(shape_ref)
        shape_handle.id = id_bytes(shape)
        values["0xE5178F36"] = [shape_handle]
        loading["0xFCD6821B"].append(clone(shape_handle))
        lo, hi = vertices.min(axis=0), vertices.max(axis=0)
        values["0xA812E4CB"] = struct.pack("<4f", *lo, 0)
        values["0x941FDB92"] = struct.pack("<4f", *hi, 0)
        points = vertices[indices]
        area = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])[:, 2].sum() / 2
        values["0x11D34902"] = struct.pack("<f", area)
        tris = values["0xC9C05CCD"].fields["Triangles"]
        triangle = tris[0]
        tris[:] = []
        for neighbours in adjacent:
            tri = clone(triangle)
            tri.fields["0xB389946D"] = [i.tobytes() for i in neighbours]
            tris.append(tri)
        fields["Cell"].append(cell)
    return links, replace(data, first, layout, codec.encode(tree)), first, tail


def id_bytes(id_):
    return struct.pack("<I", id_)


def new_shape(record, codec, shape, vertices, triangles):
    links, data, first, tail = record
    row = next(row for row in N.templates.raw_objects(data, first) if row[0] == SHAPE)
    tree = codec.decode(body(data, row))
    tree.obj.id = id_bytes(shape)
    values = tree.obj.fields
    code, origin = mopp.build(vertices, triangles)
    values["Vertices"] = [v.tobytes() for v in vertices]
    values["IndicesTriangles"] = [i.tobytes() for i in triangles.flat]
    values["MoppCode"] = [bytes((i,)) for i in code]
    values["MoppOffsetAndScale"] = struct.pack("<4f", *origin)
    values["MinLocalAABBox"] = struct.pack("<4f", *vertices.min(axis=0), 1)
    values["MaxLocalAABBox"] = struct.pack("<4f", *vertices.max(axis=0), 1)
    data = bytearray(replace(data, first, row, codec.encode(tree)))
    struct.pack_into("<I", data, 2, shape)
    return links, bytes(data), first, tail


def row_bytes(data, first):
    flags = {i: flag for i, _size, flag in struct.iter_unpack("<IIH", data[2:2 + 10 * struct.unpack_from("<H", data)[0]])}
    return {i: (data[start:start + size], flags[i])
            for i, _, _, start, size, _ in N.templates.raw_objects(data, first)}


def add_rows(record, added, activate, resource_links=()):
    links, data, first, tail = record
    rows = row_bytes(data, first)
    if rows.keys() & added.keys():
        raise ValueError("A crowd object already exists in this cell.")
    cell = next(N.templates.raw_objects(data, first))
    count = struct.unpack_from("<I", data, cell[5])[0]
    end = cell[5] + 4 + 6 * count
    before = struct.unpack_from("<I", data, end)[0]
    at = cell[5] + 4 + 6 * before
    fields = (struct.pack("<I", count + len(activate)) + data[cell[5] + 4:at]
              + b"".join(struct.pack("<HI", 1, i) for i in activate) + data[at:end]
              + struct.pack("<I", before + len(activate)) + data[end + 4:cell[3] + cell[4]])
    blob, flag = rows[cell[0]]
    rows[cell[0]] = N._object(blob, cell[5] - cell[3], fields), flag
    extension = data[2 + 10 * len(rows):first]
    rows.update(added)
    head = (struct.pack("<H", len(rows)) + b"".join(struct.pack("<IIH", i, len(b), flag)
            for i, (b, flag) in rows.items()) + extension)
    link_map = dict(struct.iter_unpack("<II", links[4:]))
    link_map.update(resource_links)
    prefix = struct.pack("<I", len(link_map)) + b"".join(struct.pack("<II", *pair) for pair in sorted(link_map.items()))
    return prefix, head + b"".join(b for b, _ in rows.values()), len(head), tail


def drop_rows(record, gone):
    """A cell's record without the objects of these ids (add_rows undone)."""
    links, data, first, tail = record
    rows = row_bytes(data, first)
    if not rows.keys() & gone:
        return record
    cell = next(N.templates.raw_objects(data, first))
    count = struct.unpack_from("<I", data, cell[5])[0]
    end = cell[5] + 4 + 6 * count
    before = struct.unpack_from("<I", data, end)[0]
    entries = [data[cell[5] + 4 + 6 * k:cell[5] + 10 + 6 * k] for k in range(count)]
    stays = [struct.unpack("<HI", e)[1] not in gone for e in entries]
    fields = (struct.pack("<I", sum(stays)) + b"".join(e for e, ok in zip(entries, stays) if ok)
              + struct.pack("<I", sum(stays[:before])) + data[end + 4:cell[3] + cell[4]])
    blob, flag = rows[cell[0]]
    rows[cell[0]] = N._object(blob, cell[5] - cell[3], fields), flag
    extension = data[2 + 10 * len(rows):first]
    rows = {i: v for i, v in rows.items() if i not in gone}
    head = (struct.pack("<H", len(rows)) + b"".join(struct.pack("<IIH", i, len(b), flag)
            for i, (b, flag) in rows.items()) + extension)
    return links, head + b"".join(b for b, _ in rows.values()), len(head), tail


def clear(image, stock, worlds, pristine=None):
    """Take the civilians of an earlier build out of a map (one opened from the game, built before), for new ones.
    `pristine`: the empty map it was made from, if there is one, whose navigation comes back. -> there were any"""
    codec = worlds.codec

    def records(img):
        for i, sf in enumerate(img.files):
            links, payload, tail = N.templates.split_links(bytes(sf.payload))
            if payload is not None:
                yield i, N.templates.record_name(sf) or "", (
                    links, N.datafile.decompress(payload), N.datafile.first_chunk_raw_size(payload), tail)

    def world_of(img):
        return next((i, rec, row) for i, _, rec in records(img)
                    for row in N.templates.raw_objects(rec[1], rec[2]) if row[2] == N.T_WORLD)

    i, (links, data, first, tail), row = world_of(image)
    tree = codec.decode(body(data, row))
    layouts = N.M._obj(tree.obj.fields["RegionLayoutManager"]).fields
    if not any(uid(ref) == LAYOUT for ref in layouts[LAYOUT_LIST]):
        return False
    layouts[LAYOUT_LIST] = [ref for ref in layouts[LAYOUT_LIST] if uid(ref) != LAYOUT]
    data = replace(data, first, row, codec.encode(tree))
    _, (_, theirs, their_first, _), _ = world_of(stock)
    r = next(x for x in N.templates.raw_objects(theirs, their_first) if x[0] == LAYOUT)
    data = N._put(data, first, LAYOUT, theirs[r[3]:r[3] + r[4]])
    N.forge_write.set_payload(image, i, packed((links, data, first, tail)))

    navs = None
    if pristine is not None:
        navs = {}
        for _, name, (_, d, f, _) in records(pristine):
            if N.templates._CELL_RE.match(name):
                row = next((x for x in N.templates.raw_objects(d, f) if x[2] == T_NAV), None)
                navs[name] = None if row is None else (row, body(d, row))
    for i, name, record in list(records(image)):
        if not N.templates._CELL_RE.match(name):
            continue
        changed, gone = record, set()
        for row in N.templates.raw_objects(record[1], record[2]):
            if (row[1] or "").startswith("CF_Studio_Crowd_") or row[1] in ("StudioCrowdResidents", "StudioCrowdPopulation"):
                gone.add(row[0])
            elif row[0] == FOLEY and name == N.HOME:
                gone.add(row[0])
            elif row[2] == T_NAV and navs is not None:
                if navs.get(name) is None:
                    gone.add(row[0])
                elif body(record[1], row) != navs[name][1]:
                    old = navs[name][1]
                    changed = (record[0], replace(record[1], record[2], row, old, crowd_routes.manager_declared_size(old)),
                               record[2], record[3])
        changed = drop_rows(changed, gone)
        if changed is not record:
            N.forge_write.set_payload(image, i, packed(changed))
    return True


def root_bytes(kind, name, encoded, declared_size=None):
    text = name.encode("ascii")
    size = len(encoded) - 1 if declared_size is None else declared_size
    return struct.pack("<III", kind, size, len(text)) + text + encoded


def renew_objects(tree, remap):
    def relink(obj):
        if getattr(obj, "id", None) in remap:
            obj.id = remap[obj.id]
        if getattr(obj, "link", None) in remap:
            obj.link = remap[obj.link]
    duplicate.walk_values(tree, relink)


def _needs(block, start):
    """An object of an unpacked record and all it uses there -> ({id: row bytes}, {(record id, kind) it links to})."""
    links, data, first, _ = block
    rows = {r[0]: r for r in N.templates.raw_objects(data, first)}
    links = dict(struct.iter_unpack("<II", links[4:]))
    todo, got, outside = [start], {}, set()
    while todo:
        i = todo.pop()
        if i in got:
            continue
        if i not in rows:
            if i in links:
                outside.add((i, links[i]))
            continue
        r = rows[i]
        got[i] = data[r[3]:r[3] + r[4]]
        todo += [j for j in N._ids(got[i]) if j != i and (j in rows or j in links)]
    return got, outside


def _preset(zone, duty, source, codec, fresh, blocks):
    """A zone's CrowdDutyRegion with its PRESETS' fractions -> (its rows, the records they name)."""
    links, data, first, _ = source
    donor = {r[0]: r for r in N.templates.raw_objects(data, first)}
    area = codec.decode(body(data, donor[DUTY]))
    model = area.obj.fields[FRACTIONS][0]
    ids = {i: id_bytes(fresh()) for i in dict.fromkeys(duplicate.object_ids(area.obj)) if i != area.obj.id}
    ids[area.obj.id] = id_bytes(duty)
    rows, outside, fractions = {}, set(), []
    for block, who, weight in PRESETS[zone.residents]:
        f = clone(model)
        renew_objects(f, {i: id_bytes(fresh()) for i in dict.fromkeys(duplicate.object_ids(f))})
        f.fields[WEIGHT] = struct.pack("<f", 100 * weight)

        def name(o):
            if isinstance(o, Obj) and DYNREF in o.fields and DYNID in o.fields:
                o.fields[DYNREF].id = o.fields[DYNID].id = id_bytes(who)
                o.fields[DYNREF].extra = 0 if block else 1
        duplicate.walk_values(f, name)
        fractions.append(f)
        if block:
            got, more = _needs(blocks(block), who)
            rows.update({i: (b, 0xFFFF) for i, b in got.items()})
            outside |= more
        else:
            kind = next((k for i, k in struct.iter_unpack("<II", links[4:]) if i == who), None)
            if kind is None:                                # (Rome's: as Rome's cells link it)
                from . import rome
                with rome.Donor() as r:
                    kind = r.link_kind(who)
            if kind is None:
                raise ValueError(f"The civilians' character {who:08X} is linked nowhere.")
            outside.add((who, kind))
    area.obj.fields[FRACTIONS] = []
    renew_objects(area.obj, ids)
    area.obj.fields[FRACTIONS] = fractions
    for key in ("Density", "0xE7FD25FB"):
        area.obj.fields[key] = struct.pack("<f", zone.density)
    rows[duty] = (root_bytes(donor[DUTY][2], f"StudioCrowdPopulation_{zone.residents}", codec.encode(area)), 0xFFFF)
    return rows, outside


def civilian_rows(source, codec, populations, fresh, blocks=None):
    links, data, first, _ = source
    donor = {r[0]: r for r in N.templates.raw_objects(data, first)}
    foley = donor[FOLEY]
    rows = {FOLEY: (data[foley[3]:foley[3] + foley[4]], 0xFFFF)}
    residents, more = set(), set()
    for zone, duty in populations:
        if zone.residents in PRESETS:
            got, outside = _preset(zone, duty, source, codec, fresh, blocks)
            rows.update(got)
            more |= outside
            continue
        ids = CHARACTER_SETS[zone.residents]
        residents |= ids
        table = codec.decode(body(data, donor[BUILDER]))
        selected = [row for row in table.obj.fields["Rows"] if uid(row.dyn[0][3]) in ids]
        if len(selected) != len(ids):
            raise ValueError("The chosen civilian models are missing from the original builder.")
        if zone.residents != "mixed":
            weights = [struct.unpack("<f", row.fields["Weight"])[0] for row in selected]
            for row, weight in zip(selected, weights):
                row.fields["Weight"] = struct.pack("<f", weight / sum(weights))
        table.obj.fields["Rows"] = selected
        old_ids = dict.fromkeys(duplicate.object_ids(table.obj))
        new_ids = {i: id_bytes(fresh()) for i in old_ids}
        renew_objects(table.obj, new_ids)
        builder = uid(table.obj)
        rows[builder] = (root_bytes(donor[BUILDER][2], "StudioCrowdResidents", codec.encode(table)), 0xFFFF)
        area = codec.decode(body(data, donor[DUTY]))
        area_ids = {i: id_bytes(fresh()) for i in dict.fromkeys(duplicate.object_ids(area.obj)) if i != area.obj.id}
        area_ids.update({area.obj.id: id_bytes(duty), id_bytes(BUILDER): id_bytes(builder)})
        renew_objects(area.obj, area_ids)
        for key in ("Density", "0xE7FD25FB"):
            area.obj.fields[key] = struct.pack("<f", zone.density)

        rows[duty] = (root_bytes(donor[DUTY][2], "StudioCrowdPopulation", codec.encode(area)), 0xFFFF)
    external = [(i, kind) for i, kind in struct.iter_unpack("<II", links[4:]) if i in residents]
    if {i for i, _ in external} != residents:
        raise ValueError("The original crowd character resources are incomplete.")
    return rows, sorted(set(external) | more)


def with_routes(record, manager, body, paths):
    links, data, first, tail = record
    nav_row = next((r for r in N.templates.raw_objects(data, first) if r[2] == T_NAV), None)
    if body is not None and nav_row is not None:
        data = replace(data, first, nav_row, body, crowd_routes.manager_declared_size(body))
    rows = {flow.uid: (root_bytes(N.ac2data.T_ENTITY, flow.name, encoded), 0xFFFF) for flow, encoded in paths}
    activate = list(rows)
    if body is not None and nav_row is None:
        rows[manager.uid] = (root_bytes(T_NAV, f"NavMeshManager_{manager.cell:05d}", body,
                                        crowd_routes.manager_declared_size(body)), 0xFFFF)
        activate.insert(0, manager.uid)
    if not rows:
        return links, data, first, tail
    return add_rows((links, data, first, tail), rows, activate)


def collision_map(plain):
    """Read only the collision geometry from the already edited records."""
    md = N.M.MapData("")
    for links, data, first, tail in plain.values():
        for i, name, kind, start, size, fields in N.templates.raw_objects(data, first):
            if kind not in (N.ac2data.T_ENTITY, N.ac2data.T_ENTITY_GROUP, N.ac2data.T_MESH_SHAPE):
                continue
            if kind != N.ac2data.T_MESH_SHAPE and N.ac2data.VR_MADE.match(name):
                continue                    # (what the VR Room's scripts make: at 0, 0 in the file, nowhere in the game)
            b = body(data, (i, name, kind, start, size, fields))
            if kind == N.ac2data.T_MESH_SHAPE:
                shape = N.ac2data._parse_shape(b)
                if shape is not None:
                    md.shapes[id_bytes(i)] = (name, shape[0], shape[1])
                    md.shape_layer[id_bytes(i)] = shape[2]
            elif kind == N.ac2data.T_ENTITY:
                entity = N.ac2data._parse_entity(i, name, b, "", mat_off=11)
                if entity is not None:
                    md.entities.append(entity)
            else:
                md.entities.extend(N.ac2data._parse_entity_group(i, name, b, "", mat_off=11) or [])
    return md


FLOOR = "VRR_Ground_Floor"
KEEP_AREA = 800                         # squares of 0.5 m: 200 m2, a floor rather than a roof


def solid_below(image, at, reach=3.0):
    """Whether something solid is under a point, within `reach` m."""
    plain = {}
    for i, sf in enumerate(image.files):
        links, payload, tail = N.templates.split_links(sf.payload)
        if payload is not None:
            plain[i] = (links, N.datafile.decompress(payload), N.datafile.first_chunk_raw_size(payload), tail)
    tris = navgen.collision(collision_map(plain), -1e9)[0]
    x, y, z = at
    near = np.all(tris[:, :, :2].min(1) <= (x, y), axis=1) & np.all(tris[:, :, :2].max(1) >= (x, y), axis=1)
    for a, b, c in tris[near]:
        u, v = b - a, c - a
        den = u[0] * v[1] - v[0] * u[1]
        if abs(den) < 1e-9:
            continue
        s = ((x - a[0]) * v[1] - v[0] * (y - a[1])) / den
        t = (u[0] * (y - a[1]) - (x - a[0]) * u[1]) / den
        if s >= -1e-6 and t >= -1e-6 and s + t <= 1 + 1e-6 and z - reach <= a[2] + s * u[2] + t * v[2] <= z + 0.5:
            return True
    return False


def copy_character_resources(image, stock, characters):
    """Copy the VR Room's original character records and their archive-local references -> the ones `stock` hasn't
    (Rome's only: rome.copy)."""
    donors = {N.templates.record_key(sf): sf for sf in stock.files}
    have = {N.templates.record_key(sf) for sf in image.files}
    todo, missing = list(sorted(characters - have, reverse=True)), set()
    while todo:
        key = todo.pop()
        if key in have:
            continue
        donor = donors.get(key)
        if donor is None:
            missing.add(key)
            continue
        links, data, first, _ = unpack(bytes(donor.payload))
        children = N._ids(links)
        for row in N.templates.raw_objects(data, first):
            if row[2] not in N.BULK:
                children |= N._ids(body(data, row))
        todo.extend(sorted((children & donors.keys()) - have, reverse=True))
        resource_uid = struct.unpack_from("<Q", donor.meta, 4)[0]
        index = N.forge_write.add_file(image, N.templates.record_name(donor), donor.payload, resource_uid, entry_key=key)
        added = image.files[index]
        meta = bytearray(donor.meta)
        meta[28:36] = added.meta[28:36]
        image.files[index] = added._replace(meta=meta, header=donor.header)
        have.add(key)
    return missing


def apply(image, base, spec, taken, log=print, rebuild_all=False, notes=None, pristine=None, keep=()):
    """Build the civilian definitions after ordinary scene placement and collision edits. `rebuild_all`: the
    navigation of every zone's cells made from the collision. Routes that hit something go round it (the zones given as
    Zone objects are changed, for verify). `notes`: gets what was changed. `keep`: more points (guards, targets...)
    whose walkable part stays in the rebuilt navigation even on a roof (navgen drops those otherwise)."""
    zones = settings(spec or [])
    if not zones:
        return 0
    stock = N.forge_write.ArchiveImage.read(N._stock(N.BASE))
    if clear(image, stock, N._Worlds(), pristine):
        log("the civilians of the earlier build taken out")
    stock_by_name = {N.templates.record_name(sf): sf for sf in stock.files if N.templates.record_name(sf)}
    by_name = {N.templates.record_name(sf): i for i, sf in enumerate(image.files)}
    plain = {}
    for i, sf in enumerate(image.files):
        links, payload, tail = N.templates.split_links(sf.payload)
        if payload is not None:
            plain[i] = (links, N.datafile.decompress(payload), N.datafile.first_chunk_raw_size(payload), tail)
    stock_world = N._Worlds()
    codec = stock_world.codec
    root = stock_world.read(N._stock(N.BASE))
    refs = N.M._obj(root.obj.fields["RegionLayoutManager"]).fields[LAYOUT_LIST]
    layout_ref = next(ref for ref in refs if uid(ref) == LAYOUT)

    used = set(taken)
    prefix = re.escape(struct.pack("<H", base))
    for _, data, _, _ in plain.values():
        used.update(base << 16 | struct.unpack_from("<H", data, m.start() - 2)[0]
                    for m in re.finditer(prefix, data) if m.start() >= 2)
    # Ordinary scene edits and native navigation share the same per-map namespace.
    candidates = (i for i in count(base << 16 | 0x6000) if i not in used)

    def fresh():
        i = next(candidates)
        if i >= ((base + 1) << 16):
            raise ValueError("The map is out of IDs for civilian and navigation data.")
        return i

    world = next(i for i, p in plain.items() if any(r[2] == N.T_WORLD for r in N.templates.raw_objects(p[1], p[2])))
    shape = next(i for i in plain if N.templates.record_key(image.files[i]) == SHAPE)
    _, donor, first, _ = unpack(bytes(stock_by_name[FLOW_DONOR].payload))
    template = body(donor, next(r for r in N.templates.raw_objects(donor, first) if r[0] == FLOW_TEMPLATE))
    nav = {}
    for name, i in by_name.items():
        if not N.templates._CELL_RE.match(name) or i not in plain:
            continue
        _, data, first, _ = plain[i]
        row = next(((pos, row) for pos, row in enumerate(N.templates.raw_objects(data, first)) if row[2] == T_NAV), None)
        if row:
            nav[name] = (row[0], body(data, row[1]))
    rebuild = {c for z in zones if z.rebuild for c in z.cells()}
    if rebuild_all:
        rebuild |= {c for z in zones for c in z.cells()}
    if rebuild:
        log(f"navigation: making {len(rebuild)} cell(s) of 32 m, where the civilians are, from the collision...")
    md = collision_map(plain) if rebuild else None
    if md is not None and all(z.path[:, 2].min() > 1.0 for z in zones):
        # everyone is on ground built over the map's floor: nobody should appear under it
        md.entities = [e for e in md.entities if e.name != FLOOR]
    graph = crowd_routes.World("Brotherhood", nav, template, stock_world, fresh, create=rebuild)
    generator = None
    if rebuild:
        held = [tuple(p) for z in zones if z.rebuild or rebuild_all for p in z.path] + [tuple(p) for p in keep]
        generator = graph.regenerate(md, rebuild, held, log, KEEP_AREA if rebuild_all else 0)
    index = graph.mesh_index()
    ours = [zone.cells() <= rebuild for zone in zones]
    for number, zone in enumerate(zones, 1):
        if zone.spawn_only or not ours[number - 1]:
            continue
        try:
            said = crowd_routes.go_round(zone, index, generator)
        except ValueError as exc:
            raise ValueError(f"Civilian group {number}: {exc}") from exc
        if said:
            log(f"civilian group {number}: {said}")
            if notes is not None:
                notes.append(f"civilian group {number}: {said}")
    definitions, populations = [], []
    for number, zone in enumerate(zones, 1):
        try:
            surface = geometry(zone, index, holes_of(zone, zones))
            if not zone.spawn_only:
                crowd_routes.add_path(graph, zone, number, index, generator if ours[number - 1] else None)
        except ValueError as exc:
            raise ValueError(f"Civilian group {number}: {exc}") from exc
        shape_id, duty = fresh(), fresh()
        definitions.append((fresh(), duty, shape_id, surface))
        populations.append((zone, duty))
        output = packed(new_shape(plain[shape], codec, shape_id, *surface[:2]))
        N.forge_write.add_file(image, f"StudioCrowdZone_{number}", output, (shape_id << 24) | 0x5A,
                               template_index=shape, entry_key=shape_id)
    changed = {world: replace_world(plain[world], codec, layout_ref, definitions, fresh)}
    managers, paths = graph.changes(bool(rebuild))
    by_cell = defaultdict(list)
    for u, encoded in paths.items():
        flow = graph.flows[u]
        by_cell[flow.link.mgr.cell].append((flow, encoded))
    for c in managers.keys() | by_cell.keys():
        i = by_name[crowd_routes.cell_name(c)]
        changed[i] = with_routes(plain[i], graph.managers[c], managers.get(c), by_cell[c])

    home = by_name[N.HOME]
    source = unpack(bytes(stock_by_name["Cell00321_DataBlock"].payload))
    blocks = {}

    def block(name):
        if name not in blocks:
            blocks[name] = unpack(bytes(stock_by_name[name].payload))
        return blocks[name]
    rows, links = civilian_rows(source, codec, populations, fresh, block)
    record = changed.get(home, plain[home])                 # (what a crowd kind uses that HOME has already: the
    have = row_bytes(record[1], record[2])                  #  room's own reactions, brought by guards or groups)
    rows = {i: r for i, r in rows.items() if i not in have or i in {d for _, d in populations}}
    changed[home] = add_rows(changed.get(home, plain[home]), rows, tuple(i for _, i in populations), links)
    for i, record in changed.items():
        N.forge_write.set_payload(image, i, packed(record))
    missing = copy_character_resources(image, stock, {i for i, _ in links})
    if missing:                                             # (the cardinals: Rome's)
        from . import rome
        rome.copy(image, missing, log=log)
    return len(paths)


def cells_of(points, reach=4.0):
    """The 32 m cells (crowd_routes' numbering) within `reach` m of points: where people stand (a post's guards stand
    a few metres round it)."""
    out = set()
    for x, y, _ in points:
        for dx in (-reach, 0, reach):
            for dy in (-reach, 0, reach):
                cx = int(np.floor((x + dx - crowd_routes.ORIGIN) / crowd_routes.SIZE))
                cy = int(np.floor((y + dy - crowd_routes.ORIGIN) / crowd_routes.SIZE))
                if 0 <= cx < crowd_routes.WIDTH and 0 <= cy < crowd_routes.WIDTH:
                    out.add(cy * crowd_routes.WIDTH + cx)
    return out


def renavigate(image, base, cells, keep, taken, log=print):
    """The navigation of `cells` made from the collision (as the civilians' cells), keeping the walkable part under
    each of `keep` - so the people a map's guards, targets and groups bring in stand where they were put, on a block or
    a roof too: the game puts them on the navigation under their place (SpawnPositionParams::IsPositionValid takes
    the navmesh triangle there and its height - handoff §35). -> the cells rebuilt"""
    cells = set(cells)
    if not cells:
        return set()
    plain = {}
    for i, sf in enumerate(image.files):
        links, payload, tail = N.templates.split_links(sf.payload)
        if payload is not None:
            plain[i] = (links, N.datafile.decompress(payload), N.datafile.first_chunk_raw_size(payload), tail)
    by_name = {N.templates.record_name(sf): i for i, sf in enumerate(image.files)}
    used = set(taken)
    prefix = re.escape(struct.pack("<H", base))
    for _, data, _, _ in plain.values():
        used.update(base << 16 | struct.unpack_from("<H", data, m.start() - 2)[0]
                    for m in re.finditer(prefix, data) if m.start() >= 2)
    candidates = (i for i in count(base << 16 | 0x6000) if i not in used)

    def fresh():
        i = next(candidates)
        if i >= ((base + 1) << 16):
            raise ValueError("The map is out of IDs for navigation data.")
        return i

    stock = N.forge_write.ArchiveImage.read(N._stock(N.BASE))
    stock_by_name = {N.templates.record_name(sf): sf for sf in stock.files if N.templates.record_name(sf)}
    worlds = N._Worlds()
    _, donor, first, _ = unpack(bytes(stock_by_name[FLOW_DONOR].payload))
    template = body(donor, next(r for r in N.templates.raw_objects(donor, first) if r[0] == FLOW_TEMPLATE))
    nav = {}
    for name, i in by_name.items():
        if not N.templates._CELL_RE.match(name) or i not in plain:
            continue
        _, data, first, _ = plain[i]
        row = next(((pos, row) for pos, row in enumerate(N.templates.raw_objects(data, first)) if row[2] == T_NAV), None)
        if row:
            nav[name] = (row[0], body(data, row[1]))
    log(f"navigation: making {len(cells)} cell(s) of 32 m, where guards and targets stand, from the collision...")
    graph = crowd_routes.World("Brotherhood", nav, template, worlds, fresh, create=cells)
    graph.regenerate(collision_map(plain), cells, [tuple(float(v) for v in p) for p in keep], log)
    managers, _ = graph.changes(True)
    for c in managers:
        i = by_name[crowd_routes.cell_name(c)]
        N.forge_write.set_payload(image, i, packed(with_routes(plain[i], graph.managers[c], managers[c], [])))
    return cells


def verify_navigation(path, cells):
    """Read back the navigation of rebuilt cells: each there, with the length it declares."""
    want = {crowd_routes.cell_name(c) for c in cells}
    found = set()
    with N.Forge(path) as forge:
        for rec in forge.records:
            if rec.name not in want:
                continue
            _, data, first, _ = unpack(forge.read(rec))
            for row in N.templates.raw_objects(data, first):
                if row[2] == T_NAV:
                    b = body(data, row)
                    if struct.unpack_from("<I", data, row[3] + 4)[0] != crowd_routes.manager_declared_size(b):
                        raise ValueError(f"{rec.name}: invalid navigation object length.")
                    crowd_routes.read_manager(b)
                    found.add(rec.name)
    if found != want:
        raise ValueError(f"Navigation missing in {sorted(want - found)}")
    return f"navigation: {len(cells)} cell(s) rebuilt under guards and targets"


def verify(path, spec):
    """Read back zone geometry, population and each linked route in the finished archive."""
    zones = settings(spec)
    if not zones:
        return "verified no civilian zones"
    worlds = N._Worlds()
    codec = worlds.codec
    world = worlds.read(path)
    world_id = uid(world.obj)
    if [uid(ref) for ref in N.M._obj(world.obj.fields["RegionLayoutManager"]).fields[LAYOUT_LIST]].count(LAYOUT) != 1:
        raise ValueError("The crowd layout is missing from the world.")
    files, managers, flows = {}, {}, {}
    with N.Forge(path) as forge:
        for rec in forge.records:
            forge._fh.seek(rec.offset + 391)
            key = int.from_bytes(forge._fh.read(4), "little")
            files[key] = rec
            if not N.templates._CELL_RE.match(rec.name):
                continue
            _, data, first, _ = unpack(forge.read(rec))
            for row in N.templates.raw_objects(data, first):
                object_id, name, kind, start, _, _ = row
                if kind == T_NAV:
                    b = body(data, row)
                    if struct.unpack_from("<I", data, start + 4)[0] != crowd_routes.manager_declared_size(b):
                        raise ValueError(f"{rec.name}: invalid navigation object length.")
                    manager, _ = crowd_routes.read_manager(b)
                    managers[manager.cell] = manager
                if kind == N.ac2data.T_ENTITY and name.startswith("CF_Studio_Crowd_"):
                    encoded = body(data, row)
                    entity = codec.decode(encoded).obj
                    if entity.fields["DataLayerFilter"].fields["LayerActions"]:
                        raise ValueError(f"{name}: still depends on VR challenge layers.")
                    flows[object_id] = (name, encoded)
            if rec.name == N.HOME:
                home = {row[0]: row for row in N.templates.raw_objects(data, first)}
                home_data = data
        _, data, first, _ = unpack(forge.read(files[world_id]))
        row = next(r for r in N.templates.raw_objects(data, first) if r[0] == LAYOUT)
        layout = codec.decode(body(data, row)).obj
        cells = layout.fields["Cell"]
        if len(cells) != len(zones):
            raise ValueError("Crowd build is missing editable zones.")
        ids = duplicate.object_ids(layout)
        if len(set(ids)) != len(ids):
            raise ValueError("Crowd regions reuse inline object IDs.")
        for zone, cell in zip(zones, cells):
            fields = cell.fields
            duty = codec.decode(body(home_data, home[uid(fields["0x14CFAF09"])])).obj.fields
            expected_density = struct.pack("<f", zone.density)
            if duty["Density"] != expected_density or duty["0xE7FD25FB"] != expected_density:
                raise ValueError("Crowd density does not read back.")
            types = set()

            def residents(obj):
                if getattr(obj, "obj", None) is None and hasattr(obj, "id"):
                    i = uid(obj)
                    if i in home and home[i][1] == "StudioCrowdResidents":
                        builder = codec.decode(body(home_data, home[i])).obj
                        types.update(uid(r.dyn[0][3]) for r in builder.fields["Rows"])

            if zone.residents in PRESETS:
                named = set()
                duplicate.walk_values(duty[FRACTIONS], lambda o: named.add(uid(o.fields[DYNID]))
                                      if isinstance(o, Obj) and DYNID in o.fields else None)
                if named != {who for _, who, _ in PRESETS[zone.residents]}:
                    raise ValueError(f"The built crowd isn't the chosen kind ({zone.residents}).")
                if not all((who in home) if block else (who in files) for block, who, _ in PRESETS[zone.residents]):
                    raise ValueError(f"The {zone.residents} crowd's characters are missing from the map.")
                continue
            for value in duty.values():
                duplicate.walk_values(value, residents)
            if types != CHARACTER_SETS[zone.residents] or not types <= files.keys():
                raise ValueError("The built crowd does not match the selected civilian models.")
            shape = uid(fields["0xE5178F36"][0])
            _, data, first, _ = unpack(forge.read(files[shape]))
            row = next(r for r in N.templates.raw_objects(data, first) if r[0] == shape)
            corners, triangles = N.M.decode_shape(codec.decode(body(data, row)).obj.fields)
            if np.ptp(np.asarray(corners)[:, 2]) or np.any(np.asarray(corners)[:, 2]):
                raise ValueError("A crowd region isn't at height 0: nobody would appear.")
            if len(triangles) != len(fields["0xC9C05CCD"].fields["Triangles"]):
                raise ValueError("Crowd region and its surface have different triangle counts.")
    paths = {}
    for object_id, (name, b) in flows.items():
        flow = crowd_routes.NAV.parse_flow(b)
        slot, cell = flow["metalink"]
        link = managers[cell].metalinks[slot]
        if (link.type != 5 or link.nav_object != (0, object_id) or flow["tris"] != [t[1:] for t in link.tris]
                or flow["wps"] != [t[2] for t in link.objwp] or not set(flow["head"] + flow["tail"]) <= flows.keys()):
            raise ValueError(f"{name}: broken crowd route references.")
        for tri, piece, c in flow["tris"]:
            if tri >= len(managers[c].pieces[piece].tris):
                raise ValueError(f"{name}: invalid route anchor.")
        zone_no, segment_no = name.removeprefix("CF_Studio_Crowd_").split("_")
        paths[int(zone_no), int(segment_no)] = (object_id, flow)
    count = 0
    for number, zone in enumerate(zones, 1):
        size = 0 if zone.spawn_only else sum(1 for _ in crowd_routes.split_path(zone.path, zone.closed))
        count += size
        for i in range(1, size + 1):
            _, flow = paths[number, i]
            head = [paths[number, (i - 2) % size + 1][0]] if zone.closed or i > 1 else []
            tail = [paths[number, i % size + 1][0]] if zone.closed or i < size else []
            if (flow["head"] != head or flow["tail"] != tail or bool(flow["bidir"]) != zone.bidir
                    or not math.isclose(flow["width"], zone.width, abs_tol=1e-5)):
                raise ValueError("Crowd path does not match its saved direction, joins or width.")
    if count != len(flows):
        raise ValueError("Crowd build contains an unexpected set of route segments.")
    return f"verified {len(zones)} civilian areas and {len(flows)} linked crowd routes"
