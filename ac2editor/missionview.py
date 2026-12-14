"""A Brotherhood singleplayer map's missions, read to be shown (not changed) - handoff §30.

The missions themselves are global: `Mission` objects (608) in DataPC.forge's record AssassinsCreed2_Rome, each in a
`MissionGroup` (SQ04 the story's fourth sequence, CMA the Assassins' contracts, VRC_Nav_Freerun_Race the VR room's
races...). A mission has a title and a description (UIStrings: ids of the language's phrases, ac2editor.loctext), and
groups of steps (`MissionStepGroup`: "Intro", "Body"...) run one after the other or together (their Scheduler); a step
is a Scene, a coordinator (kill a target, go to a place...), the pigeon coop a contract starts from..., and names it by
a Handle to an entity of the map (0x4D2CE1F6); actions on the way show messages, put markers, give money...

Their pieces in the world are in the map's archive: the entities the steps name and the records ("DataBlock_S04M05_
Body", "DataBlock_CMA03_Body"...) they are in, which hold the rest - Scenes (stages: Checkpoints), coordinators (their
logic, GcL...; those that bring people in, as the people view reads them: ac2editor.npcview._group), zones, map
markers, spawners. A map shows the missions it has pieces of: Rome its story and contracts, the VR room its challenges.
"""

import json
import os
import struct
import time
from collections import Counter

from . import ac2data as D, loctext, newmap as N, npcview as V, templates
from forge import Forge

VERSION = 5
WORLD = "AssassinsCreed2_Rome"                      # (DataPC.forge's record of every mission)
WORLDS = {"ACB": WORLD, "ACR": "AssassinsCreed2_FinalEpisode",   # (Revelations': 585 missions, 69 groups;
          "AC2": "AssassinsCreed2"}                                 #  AC2's: 491)
SLICES = "Game Bootstrap Settings"                  # (... and of what the menus say of them: titles, places, rewards)
SLICE_TITLE, REWARD = "0xEAF7576F", "0x497D7765"
TITLE, ABOUT, LABEL, TARGET, TEXT = "0xFA13F56D", "0xE1E68A24", "0xD812AF76", "0x4D2CE1F6", "0xE24F9AA8"
SCENES, SCENE = "0xD9F63944", "0x02564067"     # (a Scene step: its SceneSpawners; its Scene entity)
SKIP_STEP = {"MissionStepActionPack", "MissionStepSequenceScheduler", "MissionStepConcurrentScheduler",
             "MissionStepSkippableSequenceScheduler"}
SCHEDULERS = {"MissionStepSequenceScheduler": "in order", "MissionStepConcurrentScheduler": "together",
              "MissionStepSkippableSequenceScheduler": "in order (skippable)"}
ROLES = (("Scene", "scene"), ("GameplayCoordinator", "coordinator"), ("SceneSpawner", "spawner"),
         ("MapMarkerComponent", "marker"), ("TriggerZone", "zone"))


def _datapc(archive):
    """The game's DataPC.forge (Brotherhood's or Revelations'): beside the archive, else the game's."""
    here = os.path.join(os.path.dirname(os.path.abspath(archive)), "DataPC.forge")
    if os.path.exists(here):
        return here
    from . import ac2install, gameread
    return os.path.join(ac2install.live_dir(gameread.game_of(archive) or "ACB"), "DataPC.forge")


def _text(o, phrases):
    o = V._obj(o)
    if o is None or TEXT not in o.fields:
        return None
    i = struct.unpack("<I", o.fields[TEXT])[0]
    text = None if i == 0xFFFFFFFF else phrases.get(i) or None
    return text.strip("{}") or None if text else None      # (English has a few in braces: "{GHOSTS}", "{THE APPLE}")


def _working(o):
    """A UIString's own text (0xCAD7F9D2, UTF-16): the developers' working name where there is no phrase."""
    o = V._obj(o)
    b = o.fields.get("0xCAD7F9D2") if o is not None else None
    return bytes(b).decode("utf-16-le", "replace").strip() if isinstance(b, (bytes, bytearray)) and b else ""


def _label(o):
    b = o.fields.get(LABEL)
    return bytes(b).decode("latin-1").strip() if isinstance(b, (bytes, bytearray)) else ""


def _steps(o, schema, phrases, depth=0, out=None):
    """A mission's steps and actions, in order: [(depth, class, label, target uid, texts)]."""
    out = [] if out is None else out
    n = schema.name_of(o.type_hash) or ""
    shown = (n.startswith("MissionStep") and n not in SKIP_STEP) or (n.startswith("MissionAction") and n != "MissionActionPack")
    if shown:
        texts = [t for t in (_text(x, phrases) for x in V._objects(o) if schema.name_of(x.type_hash) == "UIString") if t]
        sched = next((SCHEDULERS[schema.name_of(V._obj(o.fields["Scheduler"]).type_hash)] for _ in [0]
                      if "Scheduler" in o.fields and V._obj(o.fields["Scheduler"]) is not None
                      and schema.name_of(V._obj(o.fields["Scheduler"]).type_hash) in SCHEDULERS), "")
        target = V._uid(o.fields.get(SCENE)) or V._uid(o.fields.get(TARGET))
        if not target:                              # (else its scene spawners, raw uids, in 0xD9F63944)
            ids = [x for x in o.fields.get(SCENES, []) if isinstance(x, (bytes, bytearray)) and len(x) == 4 and any(x)]
            target = int.from_bytes(ids[0], "little") if ids else 0
        out.append((depth, n, _label(o) or sched, target, texts if n.startswith("MissionAction") else []))
        depth += 1
    for k, v in o.fields.items():
        if k in ("Group",):
            continue
        for x in (v if isinstance(v, list) else [v]):
            y = V._obj(x)
            if y is not None and hasattr(y, "fields"):
                _steps(y, schema, phrases, depth, out)
    return out


def _named(o):
    """Every uid an object names (handles, links)."""
    out = set()
    for x in V._objects(o):
        for v in x.fields.values():
            for y in (v if isinstance(v, list) else [v]):
                if isinstance(y, (bytes, bytearray)) and len(y) == 4 and isinstance(v, list) and any(y):
                    out.add(int.from_bytes(y, "little"))    # (a Scene step's raw list of Scene entities)
                for i in (getattr(y, "id", None), getattr(y, "link", None)):
                    if isinstance(i, (bytes, bytearray)) and len(i) == 4 and any(i):
                        out.add(int.from_bytes(i, "little"))
    return out


def missions(datapc, schema, codec, language="Italian", cache=None, world=WORLD):
    """Every mission: [{name, group, title, about, steps: [...], named: {uids}}]."""
    phrases = loctext.phrases(datapc, language, cache=cache)
    with Forge(datapc) as f:
        rec = next(r for r in f.records if r.name == world)
        d, first = D.decompress_record(f.read(rec))
    rows = list(templates.raw_objects(d, first))
    names = {r[0]: r[1] for r in rows}
    slices = _slices(datapc, schema, codec, phrases)
    out = []
    for r in rows:
        if schema.name_of(r[2]) != "Mission":
            continue
        try:
            t = codec.decode(V._body(d, r)).obj
        except Exception:  # noqa: BLE001
            continue
        g = t.fields.get("Group")
        info = slices.get(r[0], {})
        out.append(dict(name=r[1], group=names.get(V._uid(g) or int.from_bytes(getattr(g, "link", None) or bytes(4), "little"), ""),
                        title=_text(t.fields.get(TITLE), phrases) or info.get("title", ""),
                        about=_text(t.fields.get(ABOUT), phrases) or info.get("about", ""),
                        place=info.get("place", ""), reward=info.get("reward", 0), working=_working(t.fields.get(TITLE)),
                        steps=_steps(t, schema, phrases), named=_named(t)))
    return out


def _slices(datapc, schema, codec, phrases):
    """What the game's menus say of a mission (DataPC.forge, "Game Bootstrap Settings": MainSliceInfo for the story's
    memories, CrowdMissionSliceInfo for the others): {mission uid: {title, about, place, reward}}. The story's Missions
    have no title of their own (-1, and a working name: "Tiber Party"); this one is what the game shows."""
    out = {}
    with Forge(datapc) as f:
        rec = next((r for r in f.records if r.name == SLICES), None)
        if rec is None:
            return out
        d, first = D.decompress_record(f.read(rec))
    for r in templates.raw_objects(d, first):
        if schema.name_of(r[2]) not in ("MainSliceInfo", "CrowdMissionSliceInfo"):
            continue
        try:
            o = codec.decode(V._body(d, r)).obj
        except Exception:  # noqa: BLE001
            continue
        uid = V._uid(o.fields.get("Mission"))
        if not uid:
            continue
        reward = V._obj(o.fields.get(REWARD))
        money = reward.fields.get("Money") if reward is not None else None
        info = dict(title=_text(o.fields.get(SLICE_TITLE), phrases) or "", about=_text(o.fields.get("Description"), phrases) or "",
                    place=_text(o.fields.get("Location"), phrases) or "",
                    reward=struct.unpack("<I", money)[0] if isinstance(money, (bytes, bytearray)) and len(money) == 4 else 0)
        if any(info.values()):
            out.setdefault(uid, info)
    return out


ZONE_KIND, SPHERE_R, SPHERE_AT = "0xB2BEBD77", "0xA03FA36F", "0xDF0DFFEF"
BOX_AT, BOX_HALF = "0x4530124B", "0xB52A1080"
SECTOR_R, SECTOR_ANGLE, SECTOR_HALF_H = "0x1F981F05", "0x5053BCFA", "0x98DFA0E4"


def _own(o, schema, top=True):
    """An entity's objects, not those of the entities inside it (an EntityGroup's children)."""
    if not top and schema.name_of(o.type_hash) == "Entity":
        return
    yield o
    for v in o.fields.values():
        for x in (v if isinstance(v, list) else [v]):
            y = V._obj(x)
            if y is not None and hasattr(y, "fields"):
                yield from _own(y, schema, False)


def _vec(b, n=3):
    return struct.unpack_from(f"<{n}f", b) if isinstance(b, (bytes, bytearray)) and len(b) >= 4 * n else (0.0,) * n


def _zones(e, m, schema):
    """An entity's TriggerZones drawn as lines, in the world: [x, y, z, x, y, z, ...] (pairs of ends). The kind
    (0xB2BEBD77): 1 a sphere (radius 0xA03FA36F, centre 0xDF0DFFEF), 3 a box (centre 0x4530124B, half sizes
    0xB52A1080), 4 a slice of a cylinder (radius 0x1F981F05, angle 0x5053BCFA about the entity's forward, half height
    0x98DFA0E4, centre 0xDF0DFFEF); all in the entity's frame (its GlobalMatrix). Checked against the bounding
    volumes (handoff §30)."""
    import math

    def world(x, y, z):
        return (m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13],
                m[2] * x + m[6] * y + m[10] * z + m[14])

    out = []

    def seg(a, b):
        out.extend(round(v, 2) for v in (*world(*a), *world(*b)))

    def ring(c, r, axes, start=0.0, sweep=2 * math.pi, n=32):
        pts = []
        for k in range(n + 1):
            t = start + sweep * k / n
            u, v = math.cos(t) * r, math.sin(t) * r
            pts.append(tuple(c[i] + u * axes[0][i] + v * axes[1][i] for i in range(3)))
        for a, b in zip(pts, pts[1:]):
            seg(a, b)
        return pts

    X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
    for z in _own(e, schema):
        if schema.name_of(z.type_hash) != "TriggerZone":
            continue
        kind = struct.unpack("<I", z.fields[ZONE_KIND])[0] if isinstance(z.fields.get(ZONE_KIND), (bytes, bytearray)) else 0
        if kind == 1:
            c, r = _vec(z.fields.get(SPHERE_AT)), _vec(z.fields.get(SPHERE_R), 1)[0]
            if r > 0:
                ring(c, r, (X, Y))
                ring(c, r, (X, Z))
                ring(c, r, (Y, Z))
        elif kind == 3:
            c, h = _vec(z.fields.get(BOX_AT)), _vec(z.fields.get(BOX_HALF))
            corner = lambda i, j, k: (c[0] + i * h[0], c[1] + j * h[1], c[2] + k * h[2])  # noqa: E731
            for i in (-1, 1):
                for j in (-1, 1):
                    seg(corner(i, j, -1), corner(i, j, 1))
                    seg(corner(-1, i, j), corner(1, i, j))
                    seg(corner(i, -1, j), corner(i, 1, j))
        elif kind == 4:
            c, r = _vec(z.fields.get(SPHERE_AT)), _vec(z.fields.get(SECTOR_R), 1)[0]
            ang, hh = _vec(z.fields.get(SECTOR_ANGLE), 1)[0], _vec(z.fields.get(SECTOR_HALF_H), 1)[0]
            if r <= 0:
                continue
            full = ang >= 2 * math.pi - 0.01
            start = math.pi / 2 - ang / 2
            ends = []
            for dz in (-hh, hh):
                cz = (c[0], c[1], c[2] + dz)
                pts = ring(cz, r, (X, Y), start, min(ang, 2 * math.pi))
                ends.append((cz, pts))
                if not full:
                    seg(cz, pts[0])
                    seg(cz, pts[-1])
            (c0, p0), (c1, p1) = ends
            for k in range(0, len(p0), 8):
                seg(p0[k], p1[k])
            if not full:
                seg(p0[-1], p1[-1])
                seg(c0, c1)
    return out


def _role(e, schema):
    """What an entity is for a mission: (role, logic class, stages) or None."""
    classes = Counter(schema.name_of(x.type_hash) for x in V._objects(e))
    role = next((r for c, r in ROLES if classes.get(c)), None)
    if role is None:
        return None
    logic = ""
    if role == "coordinator":
        for c in e.fields.get("Components", []):
            c = V._obj(c)
            g = V._obj(c.fields.get("Coordinator")) if c is not None else None
            lg = V._obj(g.fields.get("0x75A2E7D0")) if g is not None else None
            if lg is not None:
                logic = schema.name_of(lg.type_hash) or f"{lg.type_hash:08X}"
    return role, logic, classes.get("Checkpoint", 0)


def _mission_records(m, everything):
    """The DataBlocks a mission's name points at: SQ04M05 -> DataBlock_S04M05_*, CMA03 -> DataBlock_CMA03_*..."""
    keys = {m["name"], m["name"].replace("SQ0", "S0", 1)}
    return {r for r in everything if r.startswith("DataBlock_") and any(
        r[10:] == k or r[10:].startswith(k + "_") for k in keys)}


def read(path, language="Italian", log=print):
    """The map's missions -> {"missions": [...], "things": [...]} (the module's docstring)."""
    from ac3editor.mapdata import CACHE
    from . import gameread
    worlds = gameread.worlds_for(path)              # (Brotherhood's, or Revelations' with Brotherhood's field names)
    codec, schema = worlds.codec, worlds.schema
    t0 = time.time()
    all_missions = missions(_datapc(path), schema, codec, language, cache=os.path.join(CACHE, "acb_text"),
                            world=WORLDS[gameread.game_of(path) or "ACB"])
    with Forge(path) as forge:
        recs = [r.name for r in forge.records]
        where = {}                                          # (uid -> record: the entities and groups, and their children)
        wanted = set()
        for m in all_missions:
            m["records"] = _mission_records(m, recs)
            wanted |= m["records"]
        named = set().union(*(m["named"] for m in all_missions))
        things, own, inside, paths = [], {}, {}, {}
        for rec, d, rows in V._rows(forge):
            mine = rec.name in wanted
            for r in rows:
                if r[2] not in (D.T_ENTITY, D.T_ENTITY_GROUP):
                    continue
                if not mine and not (named & _ids(d[r[3]:r[3] + r[4]], r[0])):
                    continue
                try:
                    tree = codec.decode(V._body(d, r))
                except Exception:  # noqa: BLE001
                    continue
                found = [(tree.obj, r[1])] if r[2] == D.T_ENTITY else [(tree.obj, r[1])] + [
                    (o, f"{r[1]}/{k}") for k, o in enumerate(x for x in V._objects(tree.obj)
                                                             if schema.name_of(x.type_hash) == "Entity")]
                for e, name in found:
                    uid = int.from_bytes(e.id, "little") if isinstance(getattr(e, "id", None), (bytes, bytearray)) else 0
                    inner = {int.from_bytes(x.id, "little") for x in V._objects(e)
                             if isinstance(getattr(x, "id", None), (bytes, bytearray)) and len(x.id) == 4}
                    hit = named & (inner | {uid})
                    role = _role(e, schema)
                    if not (mine and role) and not hit:
                        continue
                    m = e.fields.get("GlobalMatrix")
                    if not isinstance(m, (bytes, bytearray)) or len(m) != 64:
                        continue
                    m = struct.unpack("<16f", m)
                    role, logic, stages = role or ("object", "", 0)
                    th = dict(name=name, record=rec.name, role=role, logic=logic, at=V._r(m[12:15]))
                    zone = _zones(e, m, schema)
                    if zone:
                        th["zone"] = zone
                    if stages:
                        th["stages"] = stages
                    g = V._group(e, name, schema) if role == "coordinator" else None
                    if g is not None:
                        th["people"] = {k: n for k, n in g["people"].items()}
                        th["places"] = g["places"]
                        if "path_id" in g:
                            paths.setdefault(g["path_id"], []).append(th)
                    own[uid] = len(things)             # (an entity's own uid first; then what is inside it -
                    for i in inner - {0, uid}:          #  its coordinator component, its outputs)
                        inside.setdefault(i, len(things))
                    things.append(th)
        for rec, d, rows in V._rows(forge) if paths else ():        # (the patrols' paths)
            for r in rows:
                if r[0] in paths:
                    try:
                        o = codec.decode(V._body(d, r)).obj
                    except Exception:  # noqa: BLE001
                        continue
                    pts = []
                    for p in o.fields.get(V.POINTS, []):
                        at = V._obj(p).fields.get("GlobalPosition") if V._obj(p) is not None else None
                        if isinstance(at, (bytes, bytearray)) and len(at) >= 12:
                            pts.append(V._r(struct.unpack("<3f", at[:12])))
                    for th in paths.pop(r[0]):
                        th["path"] = pts
        keys = V._keys(forge)
    index = {**inside, **own}
    index.pop(0, None)
    for th in things:
        if "people" in th:
            th["people"] = {keys.get(k, f"{k:08X}"): n for k, n in th["people"].items()}
    out = []
    for m in all_missions:
        mine = sorted({index[i] for i in m["named"] - {0} if i in index} |
                      {k for k, th in enumerate(things) if th["record"] in m["records"]})
        if not mine:
            continue
        steps = [dict(d=d, kind=k.replace("MissionStep", "").replace("MissionAction", "Action: "), label=lab,
                      thing=index.get(t, -1) if t else -1, texts=tx) for d, k, lab, t, tx in m["steps"]]
        out.append(dict(name=m["name"], group=m["group"], title=m["title"], about=m["about"], place=m["place"], reward=m["reward"], working=m["working"],
                        records=sorted(m["records"]), steps=steps, things=mine))
    log(f"missions of {os.path.basename(path)}: {len(out)} of {len(all_missions)}, {len(things)} pieces "
        f"({time.time() - t0:.0f} s)")
    return dict(version=VERSION, language=language, missions=out, things=things)


def _ids(b, own):
    """The uids of an object and of the objects inside it (each starts 00 01 <uid>)."""
    b = bytes(b)
    out, k = {own}, b.find(D.UID_MARK)
    while k >= 0:
        if k + 6 <= len(b):
            out.add(struct.unpack_from("<I", b, k + 2)[0])
        k = b.find(D.UID_MARK, k + 1)
    return out


def cached(path, language="Italian", log=print):
    """read(), kept in the workspace's cache by the file's size and time."""
    from ac3editor.mapdata import CACHE
    st = os.stat(path)
    cp = os.path.join(CACHE, f"{os.path.basename(path)}_{st.st_size}_{int(st.st_mtime)}_missions_{language}_v{VERSION}.json")
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as fh:
            return json.load(fh)
    out = read(path, language, log=log)
    os.makedirs(CACHE, exist_ok=True)
    with open(cp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(cp + ".tmp", cp)
    return out


if __name__ == "__main__":
    import sys
    res = read(sys.argv[1])
    print(Counter(m["group"] for m in res["missions"]).most_common())
    print(Counter((t["role"], t["logic"]) for t in res["things"]).most_common(30))
    for m in res["missions"][:3]:
        print(m["name"], m["title"], m["records"], len(m["things"]))
        for s in m["steps"][:20]:
            print("   ", "  " * s["d"], s["kind"], s["label"], res["things"][s["thing"]]["name"] if s["thing"] >= 0 else "", s["texts"])
