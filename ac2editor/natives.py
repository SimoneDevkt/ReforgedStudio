"""Missions of the game's own for new Brotherhood maps: a kill mission run by a Mission of ours in DataPC.forge, with
the game's briefing (a card's title, text and image; Accept / Decline) and its completion (handoff §37).

DataPC.forge is one file for every map: the Studio keeps a registry of every map's missions of the game
(originals/ACB/native_missions.json) and, when a map is installed or put back, builds DataPC.forge again from the
original with all of them.

A Mission of ours is a copy of Rome's CMM01 ("RED-HANDED"), in DataPC's "AssassinsCreed2_Rome":
    0x9F9CE485 World          the map's World (a mission waits for its world: CMM01's is Rome's)
    0xDA1B02DB conditions     only a MissionExclusiveCondition (as the VR room's challenges)
    Intro (0xD639250B)        one MissionStepCoordinator on the map's start: it never ends by itself, so the mission
                              stays Available; the map's scene ends the group (ChangeMissionStepStateClip, Action 0)
                              when Ezio walks into the start's zone -> the briefing
    Body (0xD60C6719)         one MissionStepScene on the map's kill scene: its done SceneOutput (the scene's own; fired by
                              a condition when the targets are dead) ends the step -> the mission is completed (the
                              game's synchronization); its failed SceneOutput (a second output, fired on the time
                              over) fails the step -> the mission fails (handoff §46). An older map's Body (a
                              MissionStepCoordinator on the GcLKillTarget) stays as it was: one with "kill" and no
                              "scene" in its sidecar.
    0x5CF304CE/0xAF4A40C4     the Intro's and Body's DataLayers: none; 0xEA9CE045 (CMM01's portal in Rome): none
    0x13049267                1: it can be declined (0: only Accept); Constraints: none; action packs emptied
in a group of ours (a copy of ContextualTutorials_Rome: no real conditions, always open) at the end of the
MissionRoot. Its card (what the briefing shows) is a copy of one of the game's CrowdMissionSliceInfo ("Game
Bootstrap Settings") naming it, in the SECRET LOCATIONS list. Its states: 1 Locked, 3 Available, 5 InProgress,
6 Completed, 7 Failed.

Ids: a map's missions take its own high half (the base of its ids) from 0xF000, 0x100 apiece; the shared group
0xFFF0 of the first map's base.
"""

import json
import os
import struct

from . import ac2install, crowds as C, newmap as N, races as R
from ac3codec.codec import clone
from ac3editor import duplicate

DATAPC = "DataPC.forge"
MISSIONS_RECORD, CARDS_RECORD = "AssassinsCreed2_Rome", "Game Bootstrap Settings"
TEMPLATE = 0x2B72E475                               # CMM01
FREE_GROUP = "ContextualTutorials_Rome"            # (a group always open - its condition names mission 0, as FIGHT
                                                    #  CLUB's did; not a guild's, trying to drop the "Complete 10 Guild
                                                    #  Challenges." line shown after CMM01's completion - handoff §46)
CARD_LIST = 0x6555BDB1                              # SECRET LOCATIONS
DEFAULT_CARD = 0x6F7DCC9B                           # CMM01's own: "RED-HANDED"
WORLD, MISSIONS, GROUPS, CARD_ITEMS = "0x9F9CE485", "Missions", "0x5E11C412", "0x24988E36"
CONDITIONS, CONDITION_LIST = "0xDA1B02DB", "0xBB3B0A79"
INTRO, BODY = "0xD639250B", "0xD60C6719"
LAYERS, PORTAL, DECLINE = ("0x5CF304CE", "0xAF4A40C4"), "0xEA9CE045", "0x13049267"
FIRST, STRIDE, MAX_MISSIONS = 0xF000, 0x100, 15
SIDE = ".missions.json"                             # (beside a built map: what its missions need in DataPC)


def registry_path():
    return os.path.join(ac2install.originals_dir("ACB"), "native_missions.json")


def _registry():
    try:
        with open(registry_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save_registry(reg):
    os.makedirs(os.path.dirname(registry_path()), exist_ok=True)
    with open(registry_path() + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(reg, fh, indent=1)
    os.replace(registry_path() + ".tmp", registry_path())


class _Ids:
    """A mission's ids, one after another from the start of its block."""

    def __init__(self, first):
        self.next, self.end = first, first + STRIDE

    def __call__(self):
        if self.next >= self.end:
            raise ValueError("A mission of the game needs more ids than its block has.")
        self.next += 1
        return C.id_bytes(self.next - 1)


def _block(base, k):
    if not 0 <= k < MAX_MISSIONS:
        raise ValueError(f"At most {MAX_MISSIONS} missions of the game on a map.")
    return base << 16 | (FIRST + k * STRIDE)


def _renew(o, fresh):
    remap = {i: fresh() for i in dict.fromkeys(duplicate.object_ids(o)) if any(i)}
    C.renew_objects(o, remap)
    return remap


def _datapc_source():
    kept = ac2install.original_of(DATAPC, "ACB")
    return kept if os.path.exists(kept) else os.path.join(ac2install.live_dir("ACB"), DATAPC)


def _template(codec):
    """CMM01's Mission (decoded), from the original DataPC.forge."""
    with N.Forge(_datapc_source()) as f:
        rec = next(r for r in f.records if r.name == MISSIONS_RECORD)
        data, first = N.ac2data.decompress_record(f.read(rec))
    row = next(r for r in N.templates.raw_objects(data, first) if r[0] == TEMPLATE)
    return codec.decode(C.body(data, row))


def plan(base, k, codec=None):
    """The ids a map's k-th mission of the game will have: {mission, intro, body} (bytes), for the map's scenes."""
    codec = codec or N._Worlds().codec
    tree = _template(codec)
    remap = _renew(tree.obj, _Ids(_block(base, k)))
    t = tree.obj
    del remap
    return dict(mission=t.id, intro=R.obj(t.fields[INTRO]).id, body=R.obj(t.fields[BODY]).id)


def _point(step, ids, schema):
    """A MissionStepCoordinator made to name a map's coordinator (entity, component, outputs, GameplayCoordinator)."""
    o = R.obj(step)
    o.fields["0x4D2CE1F6"].id = _b(ids["entity"])
    o.fields["0x6A6EB85B"].id = _b(ids["component"])
    o.fields["0x67208CB6"].id = _b(ids["done"])
    o.fields["0xB6D6A7EE"].id = _b(ids["failed"])
    o.fields["0xD9F63944"] = [_b(ids["coordinator"])]
    for x in R.objects(o):
        if schema.name_of(x.type_hash) == "GameplayCoordinatorOutputWrapper":
            x.fields["0x4D2CE1F6"].id = _b(ids["entity"])
            x.fields["0x6A6EB85B"].id = _b(ids["component"])
            x.fields["0x8FDAB100"].id = _b(ids["done"])
    return step


def _scene_point(step, ids, schema):
    """A MissionStepScene made to name a map's scene: the scene's entity and Scene, and its done and failed
    SceneOutputs (handoff §46: the scene fires them when the targets are dead / the time is over)."""
    o = R.obj(step)
    o.fields["0xD812AF76"] = b"Body"
    o.fields["0x02564067"].id = _b(ids["entity"])
    o.fields["0x91737F59"].id = _b(ids["scene"])
    o.fields["0xE6843DD8"].id = _b(ids["done"])
    o.fields["0xB6D6A7EE"].id = _b(ids["fail"])
    o.fields["0xD9F63944"] = []
    o.fields["0x640F653C"].id = b"\0\0\0\0"
    return step


def _b(v):
    return v if isinstance(v, (bytes, bytearray)) else C.id_bytes(int(v, 16) if isinstance(v, str) else v)


def _mission(codec, schema, base, k, info, world, group):
    """One Mission of ours (the module's docstring) -> (its tree, the ids allocator left for its card)."""
    tree = _template(codec)
    fresh = _Ids(_block(base, k))
    _renew(tree.obj, fresh)
    t = tree.obj
    t.fields["Group"].link = group
    t.fields[WORLD].id = C.id_bytes(world)
    cond = R.obj(t.fields[CONDITIONS])
    cond.fields[CONDITION_LIST] = [c for c in cond.fields[CONDITION_LIST]
                                   if schema.name_of(R.obj(c).type_hash) == "MissionExclusiveCondition"]
    model = clone(R.obj(t.fields[INTRO]).fields["Steps"][0])
    scene_model = clone(next(s for g in R.objects(t) for s in g.fields.get("Steps") or []
                             if schema.name_of(R.obj(s).type_hash) == "MissionStepScene"))
    for key, target in ((INTRO, info["start"]), (BODY, info["kill"])):
        g = R.obj(t.fields[key])
        for kk, v in list(g.fields.items()):
            if isinstance(v, list):
                g.fields[kk] = []
        if key == BODY and info.get("scene"):        # (a MissionStepScene on the map's kill scene: done / failed outputs)
            step = clone(scene_model)
            _renew(R.obj(step), fresh)
            g.fields["Steps"] = [_scene_point(step, info["scene"], schema)]
            continue
        step = clone(model)
        if key == BODY:
            _renew(R.obj(step), fresh)
        g.fields["Steps"] = [_point(step, target, schema)]
    for x in R.objects(t):                           # (CMM01's messages, money, sounds, its target's database entry)
        if (schema.name_of(x.type_hash) or "").endswith("ActionPack"):
            for kk, v in list(x.fields.items()):
                if isinstance(v, list):
                    x.fields[kk] = []
    for key in LAYERS:
        t.fields[key].id = b"\0\0\0\0"
    t.fields[PORTAL].id = b"\0\0\0\0"
    t.fields["Constraints"] = []
    t.fields[DECLINE] = b"\1" if info.get("decline", True) else b"\0"
    return tree, fresh


def build(log=print):
    """DataPC.forge again from the original, with every registered map's missions of the game -> its image, or None
    (no mission registered: the original's)."""
    reg = _registry()
    entries = [(name, e) for name, e in sorted(reg.items()) if e.get("missions")]
    if not entries:
        return None
    worlds = N._Worlds()
    codec, schema = worlds.codec, worlds.schema
    image = N.forge_write.ArchiveImage.read(_datapc_source())
    files = {N.templates.record_name(sf): i for i, sf in enumerate(image.files)}
    mi, si = files[MISSIONS_RECORD], files[CARDS_RECORD]
    mrec, srec = C.unpack(bytes(image.files[mi].payload)), C.unpack(bytes(image.files[si].payload))
    mrows = {r[0]: r for r in N.templates.raw_objects(mrec[1], mrec[2])}
    srows = {r[0]: r for r in N.templates.raw_objects(srec[1], srec[2])}

    group_id = C.id_bytes(int(entries[0][1]["base"], 16) << 16 | 0xFFF0)
    donor = next(r for r in mrows.values() if schema.name_of(r[2]) == "MissionGroup" and r[1] == FREE_GROUP)
    gtree = codec.decode(C.body(mrec[1], donor))
    _renew(gtree.obj, _Ids(int.from_bytes(group_id, "little")))
    gtree.obj.id = group_id
    model_ref = gtree.obj.fields[MISSIONS][0]
    gtree.obj.fields[MISSIONS] = []

    added_m, added_s, card_refs = {}, {}, []
    for name, e in entries:
        base, world = int(e["base"], 16), int(e["world"], 16)
        for info in e["missions"]:
            k = info["index"]
            tree, fresh = _mission(codec, schema, base, k, info, world, group_id)
            mid = int.from_bytes(tree.obj.id, "little")
            if mid in mrows:
                raise ValueError(f"{name}: a mission of the game's id {mid:08X} is the game's own.")
            added_m[mid] = (C.root_bytes(mrows[TEMPLATE][2], f"Studio_{name[:-6]}_{k + 1}", codec.encode(tree)), 0xFFFF)
            ref = clone(model_ref)
            ref.id = tree.obj.id
            gtree.obj.fields[MISSIONS].append(ref)
            card_id = int(info.get("card", DEFAULT_CARD))
            if card_id not in srows or schema.name_of(srows[card_id][2]) != "CrowdMissionSliceInfo":
                raise ValueError(f"{name}: no card {card_id:08X} among the game's missions'.")
            ctree = codec.decode(C.body(srec[1], srows[card_id]))
            _renew(ctree.obj, fresh)
            ctree.obj.fields["Mission"].id = tree.obj.id
            cid = int.from_bytes(ctree.obj.id, "little")
            added_s[cid] = (C.root_bytes(srows[card_id][2], f"Studio_{name[:-6]}_{k + 1}_Card", codec.encode(ctree)), 0xFFFF)
            card_refs.append(ctree.obj.id)

    root = next(r for r in mrows.values() if schema.name_of(r[2]) == "MissionRoot")
    rtree = codec.decode(C.body(mrec[1], root))
    item = clone(rtree.obj.fields[GROUPS][-1])
    item.id = group_id
    rtree.obj.fields[GROUPS].append(item)
    data = C.replace(mrec[1], mrec[2], root, codec.encode(rtree))
    added_m[int.from_bytes(group_id, "little")] = (C.root_bytes(donor[2], "Studio_Missions", codec.encode(gtree)), 0xFFFF)
    N.forge_write.set_payload(image, mi, C.packed(_add((mrec[0], data, mrec[2], mrec[3]), added_m)))

    lst = srows[CARD_LIST]
    ltree = codec.decode(C.body(srec[1], lst))
    model = ltree.obj.fields[CARD_ITEMS][-1]
    for cid in card_refs:
        ref = clone(model)
        if getattr(ref, "link", None):
            ref.link = cid
        else:
            ref.id = cid
        ltree.obj.fields[CARD_ITEMS].append(ref)
    data = C.replace(srec[1], srec[2], lst, codec.encode(ltree))
    N.forge_write.set_payload(image, si, C.packed(_add((srec[0], data, srec[2], srec[3]), added_s)))
    log(f"DataPC.forge: {len(card_refs)} mission(s) of the game for {len(entries)} map(s)")
    return image


def _add(record, added):
    """A record (not a cell) with more top-level objects."""
    links, data, first, tail = record
    rows = C.row_bytes(data, first)
    if rows.keys() & added.keys():
        raise ValueError("An object of a mission of the game is already in DataPC.forge.")
    extension = data[2 + 10 * len(rows):first]
    rows.update(added)
    head = (struct.pack("<H", len(rows)) + b"".join(struct.pack("<IIH", i, len(b), flag) for i, (b, flag) in rows.items())
            + extension)
    return links, head + b"".join(b for b, _ in rows.values()), len(head), tail


def write_side(dest, base, world, missions):
    """Beside a built map: what its missions of the game need in DataPC.forge (none: the file goes)."""
    path = dest + SIDE
    if not missions:
        if os.path.exists(path):
            os.remove(path)
        return
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(dict(base=f"{base:04X}", world=f"{world:08X}", missions=missions), fh, indent=1)


def _hex(ids):
    return {k: f"{int.from_bytes(v, 'little'):08X}" for k, v in ids.items()}


def _install_datapc(log):
    image = build(log=log)
    live = os.path.join(ac2install.live_dir("ACB"), DATAPC)
    ac2install.keep_original(DATAPC, log=log, game="ACB")
    if image is None:
        ac2install._copy(ac2install.original_of(DATAPC, "ACB"), live)
        log("DataPC.forge: the original (no mission of the game left)")
        return live
    made = os.path.join(ac2install.WORK, "edits", "acb_datapc", DATAPC)   # (written in the workspace, then copied
    os.makedirs(os.path.dirname(made), exist_ok=True)                    #  in: never into the game's folder)
    N.forge_write.write(made, image)
    ac2install._copy(made, live)
    log(f"DataPC.forge installed (made in {made})")
    return live


def on_install(dest, log=print):
    """A map installed: its missions of the game registered (or taken out), DataPC.forge made again -> its path or
    None (nothing to do)."""
    name = os.path.basename(dest)
    reg = _registry()
    side = dest + SIDE
    if os.path.exists(side):
        with open(side, encoding="utf-8") as fh:
            reg[name] = json.load(fh)
    elif name in reg:
        reg.pop(name)
    else:
        return None
    _save_registry(reg)
    return _install_datapc(log)


def on_restore(archive, log=print):
    """A map put back: its missions of the game out of DataPC.forge."""
    name = os.path.basename(archive)
    reg = _registry()
    if name not in reg:
        return None
    reg.pop(name)
    _save_registry(reg)
    return _install_datapc(log)
