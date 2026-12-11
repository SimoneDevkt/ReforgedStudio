"""Brand-new Brotherhood maps: an empty floor under Rome's sky, its name one the game's map menu already lists.

    slots()             -> {name: world id}: the menu's names without a map
    create(name, log)   -> the new map's archive, in <workspace>/originals/ACB

DataPC.forge lists every world the developers had (their map menu: ~200), and most have no file. A forge whose World has
the id of one of those loads from the menu with nothing else changed. The base is the VR training room (16 x 16 cells of
32 m, a floor 500 m wide, Ezio at 0, 0), emptied:
  - the World: its id and name; the player as in Spain's (the VR Room's locks him until its missions start him), without
    missions, crowd regions or the 36 m past which nothing is drawn; Rome's sky and hours;
  - the cells: new ids (two maps must not share them), their content out: characters to get ready, which stop the game's
    loading thread. But for the one around the others (Cell00340): without it Ezio isn't made;
  - the floor: an ordinary material (its own builds and unbuilds it around the player);
  - the files nothing uses any more: out.
"""
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for _p in (REPO, os.path.join(REPO, "forgelib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np  # noqa: E402
import datafile  # noqa: E402
import forge_write  # noqa: E402
from forge import Forge  # noqa: E402
from ac3editor import games, mapdata as M  # noqa: E402
from . import ac2data, ac2install, templates  # noqa: E402

BASE, PLAYER, SKY = "ACR_VR_Room", "ACR_Spain", "ACR_Rome"
GRID = (-256.0, -256.0, 32.0, 16)       # the base's cells: corner, side, how many a row
HOME = "Cell00340_DataBlock"            # the cell around all the others
IDS = range(0x7AE0, 0x7BC0)             # high halves of the new maps' own ids, one each (0x7AC4: a build's objects)
WORLD_FILENAME_LIMIT = 19               # vanilla keeps the full name inside the archive
BULK = {ac2data._h(n) for n in ("TextureMap", "Mesh", "MeshShape", "Animation")}
THINGS = (ac2data.T_ENTITY, ac2data.T_ENTITY_GROUP)
STAY = {ac2data._h(n) for n in ("NavMeshManager", "ProxyTextures", "AssassinReverbRegionCellData",
                                "AssassinAmbienceRegionCellData", "SoundAmbienceSet")}
FASTLOAD = 0xE6051A9E                   # DynamicReferenceFastLoadData: characters to get ready
SCRIPTS = re.compile("^(Scene_|SceneSpawner|VRT_|VRC_|VR_Progress)")      # the VR Room's challenges
CROWD = re.compile("^(Crowd|City)")     # the World's region layouts for them
T_WORLD = ac2data._h("World")
FLOOR_TEX = 0x05492C39                  # VRR_VirtualLines_01A_DiffuseMap, the one picture the floor's cell loads


# --------------------------------------------------------------------------------------- what there is --

def _game():
    return ac2install.live_dir("ACB")


def _stock(world):
    kept = ac2install.original_of(f"DataPC_{world}.forge", "ACB")
    return kept if os.path.exists(kept) else os.path.join(_game(), f"DataPC_{world}.forge")


def _list():
    return ac2install.original_of("new_maps.json", "ACB")


def names():
    """The new maps made here."""
    try:
        with open(_list(), encoding="utf-8") as fh:
            return [n for n in json.load(fh) if os.path.exists(path_of(n))]
    except (OSError, ValueError):
        return []


def archive_filename(name):
    return f"DataPC_{name[:WORLD_FILENAME_LIMIT]}.forge"


def path_of(name):
    path = ac2install.original_of(archive_filename(name), "ACB")
    legacy = ac2install.original_of(f"DataPC_{name}.forge", "ACB")
    return legacy if not os.path.exists(path) and os.path.exists(legacy) else path


def _forges():
    prof = games.profile("ACB", "SP")
    return [p for d in (_game(), ac2install.originals_dir("ACB")) for p in prof.map_files(d)]


def base_of(img):
    """The high half of a new map's own ids; None for any other map."""
    for sf in img.files:
        if templates.record_name(sf) == HOME:
            hi = templates.record_key(sf) >> 16
            return hi if hi in IDS else None
    return None


def is_new_archive(path):
    """The reserved cell ID range identifies Studio's new Brotherhood maps."""
    with Forge(path) as forge:
        rec = next((r for r in forge.records if r.name == HOME), None)
        if rec is None:
            return False
        forge._fh.seek(rec.offset + 391)
        return int.from_bytes(forge._fh.read(4), "little") >> 16 in IDS


def _free_ids():
    """The high halves no new map has."""
    used = set()
    for p in _forges():
        with Forge(p) as f:
            r = next((r for r in f.records if r.name == HOME), None)
            if r is not None:
                f._fh.seek(r.offset + 391)
                used.add(struct.unpack("<I", f._fh.read(4))[0] >> 16)
    return [hi for hi in IDS if hi not in used]


def _listed():
    """{name: id} of every world the map menu lists."""
    with Forge(os.path.join(_game(), "DataPC.forge")) as f:
        rec = next(r for r in f.records if "Bootstrap" in r.name)
        d, first = ac2data.decompress_record(f.read(rec))
    out = {}
    for _o, _n, _k, b in ac2data.walk_record(d, first):
        for m in re.finditer(re.escape(bytes.fromhex("c0780b83")), b):
            n = struct.unpack_from("<I", b, m.end())[0]
            p = m.end() + 4 + n
            if n < 90 and struct.unpack_from("<I", b, p + 5)[0] == T_WORLD:
                out.setdefault(b[m.end() + 4:p].decode("latin1"), struct.unpack_from("<I", b, p + 1)[0])
    return out


def _start(worlds, tree):
    o = worlds.parts(tree)["GameplayCoordinatorWorldComponent"]
    for key in ("0x812FC702", "0x75A2E7D0", "0x41A315F0", "0x43FE7B5C"):
        o = M._obj(o.fields[key])
    if worlds.schema.name_of(o.type_hash) != "SpawnPositionStaticParams":
        raise ValueError("The map's World has an unknown kind of player start.")
    return o


def player_start(path):
    """Where Ezio appears."""
    worlds = _Worlds()
    return struct.unpack("<4f", _start(worlds, worlds.read(path)).fields["0x62701528"])[:3]


def set_player_start(img, at):
    """Where Ezio appears: the spawn position in the World."""
    from . import crowds
    worlds = _Worlds()
    for i, sf in enumerate(img.files):
        links, pay, tail = templates.split_links(bytes(sf.payload))
        if pay is None:
            continue
        data, first = datafile.decompress(pay), datafile.first_chunk_raw_size(pay)
        row = next((r for r in templates.raw_objects(data, first) if r[2] == T_WORLD), None)
        if row is None:
            continue
        tree = worlds.codec.decode(crowds.body(data, row))
        _start(worlds, tree).fields["0x62701528"] = struct.pack("<4f", *at, 0)
        data = crowds.replace(data, first, row, worlds.codec.encode(tree))
        forge_write.set_payload(img, i, crowds.packed((links, data, first, tail)))
        return
    raise ValueError("The map's World wasn't found: Ezio's start can't be set.")


def slots():
    have = {os.path.basename(p)[7:-6].lower()[:WORLD_FILENAME_LIMIT] for p in _forges()} | {"titlescreen"}
    return {n: i for n, i in sorted(_listed().items(), key=lambda x: x[0].lower())
            if re.fullmatch(r"\w+", n) and n.lower()[:WORLD_FILENAME_LIMIT] not in have}


# ------------------------------------------------------------------------------------------- the world --

def _ids(data):
    """Every 4 bytes of it, at any offset."""
    a = np.frombuffer(bytes(data), np.uint8).astype(np.uint32)
    return set(np.unique(a[:-3] | a[1:-2] << 8 | a[2:-1] << 16 | a[3:] << 24).tolist()) if len(a) > 3 else set()


def _object(old, fields, body):
    """An object with another body (and its length)."""
    obj = bytearray(old[:fields]) + body
    struct.pack_into("<I", obj, 4, len(obj) - struct.unpack_from("<I", obj, 8)[0] - 13)
    return bytes(obj)


def _put(d, f0, oid, obj):
    """The record with object `oid` written anew."""
    k, o = next((k, o) for k, o in enumerate(templates.raw_objects(d, f0)) if o[0] == oid)
    head = bytearray(d[:o[3]])
    struct.pack_into("<I", head, 2 + 10 * k + 4, len(obj))
    return bytes(head) + obj + d[o[3] + o[4]:]


def _grab(d, f0, name, kind):
    return next((o, d[o[3]:o[3] + o[4]]) for o in templates.raw_objects(d, f0) if o[1] == name and o[2] == ac2data._h(kind))


class _Worlds:
    """World objects, typed by the classes the game's program holds."""

    def __init__(self):
        self.schema = M.schema_of(os.path.join(_game(), "ACBSP.exe"), "ACBSP")
        self.codec = M.Codec(self.schema)

    def read(self, path):
        with Forge(path) as f:
            for r in f.records[:4]:
                d, first = ac2data.decompress_record(f.read(r)) if r.name != "GlobalMetaFile" else (None, 0)
                for o in templates.raw_objects(d, first) if d is not None else ():
                    if o[2] == T_WORLD:
                        return self.codec.decode(d[o[5] - 10:o[3] + o[4]])
        raise ValueError(f"{os.path.basename(path)} has no World")

    def parts(self, root):
        return {self.schema.name_of(x.type_hash): x for x in map(M._obj, root.obj.fields["Components"])}

    def emptied(self, body, crowd):
        """The base's World with Spain's player, Rome's sky and hours, and none of its missions and crowds (`crowd`: the
        region layouts to take out)."""
        r, spain, rome = self.codec.decode(body), self.read(_stock(PLAYER)), self.read(_stock(SKY))
        mine, his, sky = self.parts(r), self.parts(spain), self.parts(rome)
        mine["SpawnSettings"].fields["0x57133022"] = his["SpawnSettings"].fields["0x57133022"]      # (his apparition)

        def gear(p):
            x = p["GameplayCoordinatorWorldComponent"]
            for k in ("0x812FC702", "0x75A2E7D0", "0x41A315F0"):
                x = M._obj(x.fields[k])
            return M._obj(M._obj(x.fields["0xB69F0958"][0]).fields["0x6FE4800B"]).fields
        gear(mine)["0x4C722EA0"] = gear(his)["0x4C722EA0"]
        mine["MissionIntroActivatorRepository"].fields["List"] = []
        M._obj(r.obj.fields["WorldDataLayerManager"]).fields["0xC0ECFAD0"] = []
        a, b = (M._obj(x.obj.fields["WorldGraphicData"]).fields for x in (r, rome))
        for k in b:
            if k not in ("WorldParticleSystems", "AmbientGrid", "WorldLightMapSettings", "AOSettings"):
                a[k] = b[k]
        mine["TimeOfDayManager"].fields["0xA29F36B7"] = sky["TimeOfDayManager"].fields["0xA29F36B7"]
        regions = M._obj(r.obj.fields["RegionLayoutManager"]).fields
        regions["0x6DDA406F"] = [x for x in regions["0x6DDA406F"] if struct.unpack("<I", x.id)[0] not in crowd]
        out = self.codec.encode(r)
        if self.codec.encode(self.codec.decode(out)) != out:
            raise RuntimeError("the new World doesn't read back")
        return out


def _add_sky(img, plain, home):
    """Rome's sky into the World's record: its ambiance, the dome with sun, moon, clouds and stars. Its hours (light and
    fog) are in DataPC.forge, loaded in any world."""
    with Forge(_stock(SKY)) as f:
        recs = {r.name: r for r in f.records}
        _l, pay, _t = templates.split_links(f.read(recs[SKY]))
        d, f0 = datafile.decompress(pay), datafile.first_chunk_raw_size(pay)
        by = {o[0]: o for o in templates.raw_objects(d, f0)}
        have = {o[0] for o in templates.raw_objects(*plain[home][1:3])}
        todo, take, refs = [x for x, o in by.items() if o[2] == ac2data._h("WorldAmbiance")], [], set()
        while todo:
            x = todo.pop()
            if x in take or x in have:
                continue
            take.append(x)
            if by[x][2] not in BULK:
                more = _ids(d[by[x][5]:by[x][3] + by[x][4]])
                refs |= more
                todo += [y for y in more if y in by and by[y][2] != T_WORLD]
        links, e, e0, tail = plain[home]
        n = struct.unpack_from("<H", e)[0]
        blobs = [bytes(d[by[x][3]:by[x][3] + by[x][4]]) for x in take]
        table = b"".join(struct.pack("<IIH", x, len(b), 0xFFFF) for x, b in zip(take, blobs))
        e = struct.pack("<H", n + len(take)) + e[2:2 + 10 * n] + table + e[2 + 10 * n:] + b"".join(blobs)
        plain[home] = links, e, e0 + len(table), tail
        like = next(i for i, sf in enumerate(img.files) if templates.record_name(sf) == "VR_SkyCloud_Layer1")
        for name in ("RMA_SkyDome_Layer0", "GEN_Stars_01"):
            pay = bytes(f.read(recs[name]))
            body = templates.split_links(pay)[1]
            x = next(templates.raw_objects(datafile.decompress(body), datafile.first_chunk_raw_size(body)))[0]
            if x not in refs:
                raise RuntimeError(f"Rome's sky doesn't use {name}")
            forge_write.add_file(img, name, pay, x << 24 | 0x5A, template_index=like, entry_key=x)


# ----------------------------------------------------------------------------------------- the cells --

def _empty(links, d, f0, all_of_it):
    """A cell's record without its objects (STAY stays), or (not `all_of_it`) without the characters to get ready and the
    challenges' scripts; and without the links only those used. What is left over would be loaded all the same."""
    rows = list(templates.raw_objects(d, f0))
    if not rows or rows[0][2] != templates.T_GRID_CELL:
        return links, d, f0
    by = {o[0]: o for o in rows}
    blob = {o[0]: d[o[3]:o[3] + o[4]] for o in rows}

    def stays(x):
        if all_of_it:
            return x in by and by[x][2] in STAY
        return x not in by or by[x][2] != FASTLOAD and not (by[x][2] in THINGS and SCRIPTS.match(by[x][1]))
    n = struct.unpack_from("<H", d)[0]
    flags = {x[0]: x[2] for x in (struct.unpack_from("<IIH", d, 2 + 10 * k) for k in range(n))}
    cell = rows[0][0]
    obj, at = blob[cell], rows[0][5] - rows[0][3]
    m = struct.unpack_from("<I", obj, at)[0]
    listed = [struct.unpack_from("<HI", obj, at + 4 + 6 * k) for k in range(m)]
    end = at + 4 + 6 * m
    first = struct.unpack_from("<I", obj, end)[0]
    listed, first = [x for x in listed if stays(x[1])], sum(stays(x) for _f, x in listed[:first])
    obj = _object(obj, at, struct.pack("<I", len(listed)) + b"".join(struct.pack("<HI", *x) for x in listed)
                  + struct.pack("<I", first) + obj[end + 4:])
    if all_of_it:                               # (with what the rest uses)
        kept, todo = {cell}, [x for _f, x in listed]
        while todo:
            x = todo.pop()
            if x not in kept and x in blob:
                kept.add(x)
                todo += [y for y in _ids(blob[x]) if y in by and by[y][2] not in THINGS]
    else:
        kept = {o[0] for o in rows if stays(o[0])}
    keep = [(cell, obj)] + [(o[0], blob[o[0]]) for o in rows[1:] if o[0] in kept]
    used = set().union(*(_ids(b) for _i, b in keep))
    gone = set().union(*(_ids(blob[o[0]]) for o in rows if o[0] not in kept))
    left = [struct.unpack_from("<II", links, 4 + 8 * k) for k in range(struct.unpack_from("<I", links)[0])]
    left = [x for x in left if x[0] in used or not all_of_it and x[0] not in gone]
    links = struct.pack("<I", len(left)) + b"".join(struct.pack("<II", *x) for x in left)
    head = struct.pack("<H", len(keep)) + b"".join(struct.pack("<IIH", i, len(b), flags[i]) for i, b in keep) + d[2 + 10 * n:f0]
    return links, head + b"".join(b for _i, b in keep), len(head)


def _paving(n=1024):
    """The floor's picture, 20 m a side: grey slabs of 5 m. -> RGBA"""
    rng = np.random.default_rng(7)
    q = np.hypot(np.fft.fftfreq(n)[:, None], np.fft.fftfreq(n)[None])
    q[0, 0] = 1
    v = np.real(np.fft.ifft2(np.fft.fft2(rng.standard_normal((n, n))) / q ** 0.9))
    s = n // 4
    v = 128 + 13 * (v - v.mean()) / v.std() + np.repeat(np.repeat(rng.uniform(-9, 9, (4, 4)), s, 0), s, 1)
    y, x = np.mgrid[:n, :n] % s
    v[(np.minimum(x, s - 1 - x) < 3) | (np.minimum(y, s - 1 - y) < 3)] -= 50
    out = np.full((n, n, 4), 255, np.uint8)
    out[:, :, :3] = np.clip(v[..., None] * np.array([1.0, 0.97, 0.92]), 0, 255)
    return out


def _pave(img, plain):
    """The floor in an ordinary material (the far houses'), with a picture of its own."""
    from . import scenebuild
    cell = next(i for i in plain if templates.record_name(img.files[i]) == HOME)
    links, d, f0, tail = plain[cell]
    o, old = _grab(d, f0, "VRR_Grey_01A", "Material")
    p, like = _grab(d, f0, "VRR_Proxy", "Material")
    body, ref = bytes(like[p[5] - p[3]:]), bytes.fromhex("0100b18254ac")
    if body.count(ref) != 1:
        raise RuntimeError("the VR Room's floor isn't the known one")
    body = body.replace(ref, bytes((1, 2)) + struct.pack("<I", FLOOR_TEX))
    at = o[5] - o[3] + 6                        # (its set of pictures stays its own)
    body = body[:6] + bytes(old[at:at + 6]) + body[6 + 6:]
    plain[cell] = links, _put(d, f0, o[0], _object(old, o[5] - o[3], body)), f0, tail
    rec = next(i for i in plain if templates.record_key(img.files[i]) == FLOOR_TEX)
    links, d, f0, tail = plain[rec]
    o = next(templates.raw_objects(d, f0))
    w, h, mips, px = scenebuild._rgba_chain(_paving(), 3)
    obj, at = d[o[3]:o[3] + o[4]], o[5] - o[3]
    c = obj.find(ac2data.B_COMPILED_TEX, at)
    n = struct.unpack_from("<I", obj, c + 4)[0]
    head, rest = bytearray(obj[at:c + 4]), bytearray(obj[c + 8 + n:])
    for buf, where in ((head, (0, 4, 24)), (rest, (8, 12, 20))):
        for q, x in zip(where, (w, h, mips)):
            struct.pack_into("<I", buf, q, x)
    plain[rec] = links, _put(d, f0, o[0], _object(obj, at, head + struct.pack("<I", len(px)) + px + rest)), f0, tail


def _drop_unused(img):
    """The files nothing reaches from the World and its cells, out (the pictures stay: builds copy their format)."""
    key = {templates.record_key(sf): i for i, sf in enumerate(img.files)}
    name = [templates.record_name(sf) for sf in img.files]
    known, keep = set(key), set()
    todo = [i for i, n in enumerate(name) if i < 2 or templates._CELL_RE.match(n) or n.endswith("Map")]
    while todo:
        i = todo.pop()
        if i in keep:
            continue
        keep.add(i)
        links, pay, _t = templates.split_links(bytes(img.files[i].payload))
        if pay is None:
            continue
        d, f0 = datafile.decompress(pay), datafile.first_chunk_raw_size(pay)
        refs = _ids(links)
        for o in templates.raw_objects(d, f0):
            if o[2] not in BULK:
                refs |= _ids(d[o[3]:o[3] + o[4]])
        todo += [key[x] for x in refs & known]
    new = {i: k for k, i in enumerate(sorted(keep))}
    files = []
    for i, k in new.items():
        m = bytearray(img.files[i].meta)
        struct.pack_into("<II", m, 28, k + 1 if k + 1 < len(new) else 0xFFFFFFFF, k - 1 if k else 0xFFFFFFFF)
        files.append(img.files[i]._replace(meta=m))
    struct.pack_into("<I", img.third, 0, struct.unpack_from("<I", img.third, 0)[0] - (len(img.files) - len(files)))
    img.order[:] = [new[i] for i in img.order if i in new]
    img.files[:] = files
    img.gaps[:] = [b""] * (len(files) - 1)
    img.gap_starts[:] = []
    img.dirty = set(range(len(files)))
    img.tail = b""


# ------------------------------------------------------------------------------------------------ all --

def create(name, log=print):
    """A new, empty map under one of slots() -> its archive."""
    free = slots()
    if name not in free:
        raise ValueError(f"{name} isn't a free name of the game's map menu")
    dest = ac2install.original_of(archive_filename(name), "ACB")
    write(name, free[name], dest, log)
    with open(_list(), "w", encoding="utf-8") as fh:
        json.dump(sorted({*names(), name}), fh, indent=1)
    return dest


def write(name, world_id, dest, log=print):
    for w in (BASE, PLAYER, SKY):
        if not os.path.exists(_stock(w)):
            raise FileNotFoundError(f"a new map is made from the game's {w}, which isn't there: {_stock(w)}")
    log(f"new map {name}: emptying the VR training room...")
    img = forge_write.ArchiveImage.read(_stock(BASE))
    plain = {}
    for i, sf in enumerate(img.files):
        links, pay, tail = templates.split_links(bytes(sf.payload))
        if pay is not None:
            plain[i] = (links, datafile.decompress(pay), datafile.first_chunk_raw_size(pay), tail)
    home, world = next((i, o) for i, p in plain.items() for o in templates.raw_objects(p[1], p[2]) if o[2] == T_WORLD)
    cells = {i for i, sf in enumerate(img.files) if templates._CELL_RE.match(templates.record_name(sf))}
    if len(cells) < 256:
        raise RuntimeError("the game's VR training room isn't the original")

    everything = b"".join(p[1] for p in plain.values())
    own = sorted({templates.record_key(img.files[i]) for i in cells} | {FLOOR_TEX})
    for hi in _free_ids():                      # (ids found nowhere in it)
        lows = {struct.unpack("<H", everything[m.start() - 2:m.start()])[0]
                for m in re.finditer(re.escape(struct.pack("<H", hi)), everything) if m.start() > 1}
        free = [v for v in range(1, 0x1000) if v not in lows][:len(own)]
        if len(free) == len(own):
            break
    else:
        raise RuntimeError("no ids left for another new map")
    new_id = {k: hi << 16 | v for k, v in zip(own, free)}
    new_id[world[0]] = world_id
    want = np.array(sorted(new_id), "<u4")
    to = np.array([new_id[int(x)] for x in want], "<u4")

    def renumber(data, spare=()):
        """The ids replaced at any offset but inside `spare` [(from, to)]."""
        out = bytearray(data)
        for o in range(4):
            u = np.frombuffer(data, "<u4", max(0, (len(data) - o) // 4), o)
            k = np.minimum(np.searchsorted(want, u), len(want) - 1)
            for i in np.flatnonzero(want[k] == u):
                at = int(i) * 4 + o
                if not any(x <= at < y for x, y in spare):
                    struct.pack_into("<I", out, at, int(to[k[i]]))
        return bytes(out)

    _pave(img, plain)
    _add_sky(img, plain, home)
    worlds = _Worlds()
    for i, (links, d, f0, tail) in plain.items():
        rec = templates.record_name(img.files[i])
        if rec.startswith("DataBlock_"):        # (the challenges)
            continue
        before = links, d
        if i in cells:
            links, d, f0 = _empty(links, d, f0, rec != HOME)
        rows = list(templates.raw_objects(d, f0))
        d = renumber(d, [(o[5], o[3] + o[4]) for o in rows if o[2] in BULK])
        links = renumber(links)
        if i == home:
            o = next(o for o in rows if o[2] == T_WORLD)
            body = worlds.emptied(d[o[5] - 10:o[3] + o[4]], {r[0] for r in rows if r[2] == ac2data._h("RegionLayout")
                                                             and CROWD.match(r[1])})
            nm = name.encode("latin1")
            d = _put(d, f0, world_id, d[o[3]:o[3] + 4] + struct.pack("<II", len(body) - 1, len(nm)) + nm + body)
        if i in cells or (links, d) != before or i == home or templates.record_key(img.files[i]) == FLOOR_TEX:
            n = struct.unpack_from("<I", links)[0]
            links = links[:4] + b"".join(sorted((links[4 + 8 * k:12 + 8 * k] for k in range(n)),
                                                key=lambda x: struct.unpack_from("<I", x)[0]))
            forge_write.set_payload(img, i, links + datafile.compress(d, first_chunk=f0, pack=True)[4:] + tail)
    for i, sf in enumerate(img.files):
        if templates.record_key(sf) in new_id:
            forge_write.set_entry_key(img, i, new_id[templates.record_key(sf)])
    sf = img.files[home]
    m, h = bytearray(sf.meta), bytearray(sf.header)
    m[44:160] = name.encode("latin1").ljust(116, b"\0")
    h[8:136] = name.encode("latin1").ljust(128, b"\0")
    img.files[home] = sf._replace(meta=m, header=bytes(h))
    _drop_unused(img)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    forge_write.write(dest + ".part", img)
    os.replace(dest + ".part", dest)
    log(f"new map {name}: {dest} ({os.path.getsize(dest) / 2**20:.0f} MB)")
