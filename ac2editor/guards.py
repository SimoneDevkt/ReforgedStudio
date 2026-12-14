"""Guards for new Brotherhood maps, made of the VR training room's own (the maps' base).

Two kinds, each an entity with a GameplayCoordinator that brings its soldiers in by itself (on, with no data layer):

    post      GcLGuardPost: 1-4 guards standing around a point (their places are the post's, turned with it)
    patrol    GcLPatrol: 1-4 guards walking a path (a PatrolPath: points, and the entity that holds it)

How they come in is changed (tried in the game, 12 December 2026). The room's own way, "Blob", puts them only on the
civilians' regions (BlobSpawningStrategy::IsSpawnSourceInBlob): a patrol came, a post never did, even there. They take the
VR room's rooftop gunman's instead, "Sphere": at their own places, when Ezio is within 50 m (gone past 60 m), with no
civilians needed. Both kinds came that way.

What soldier: one of the Borgia ones the VR room has ready (TYPES): Militia (the post's own), Agile, Brute, Seeker (the
AC2-looking one, given the spear of Rome's own, who is not in the room) and Gunman. Each but Militia takes the SpawnNPCParams (the character,
his look's row, his weapon) of one of the room's own coordinators that has him. A cell gets a character ready with a
DynamicReferenceFastLoadData: the room has one in some cell for each of these, copied into HOME with his record.

Coming back ("respawn"): the Sphere strategy takes away every one of its soldiers that is past its second radius from
Ezio, even one fighting or searching (SphereSpawningStrategy::CheckForForceUnspawnRequest: states acquired and
released alike), and makes new ones, calm at their places, once he is back within the first. Without it the second
radius is made so wide (100 km) that, once they have come, they stay.

Names of the fields, from AC2's program: 0x23CC8020 the SpawningSpecifications, 0xB69F0958 their SpawnNPCParams (one
picked, by data layer), 0xB7FAB88F its DynamicReference (0x80064669: the character), 0xB94D8856 its DataLayerFilter,
0x43FE7B5C a guard's place (0x62701528, by the post), 0x230AA510 a PatrolPath's points, 0xCC0ED33B the path a
patrol walks.
"""

import math
import struct

from . import crowds as C, newmap as N, races as R
from ac3codec.codec import clone

POST = ("DataBlock_VRT_Social_Factions", "Borgia_Normal_GuardPost_4guards_VR_Room_016")
PATROL = ("DataBlock_VRT_Social_Stealth", "Borgia_Normal_Patrol_2guards_001")
PATH_HOLDER, PATH = "PatrolPath_VRT_Social_Stealth", "PatrolPath_PatrolPath_VRT_Social_Stealth"
PRELOAD = ("Cell00023_DataBlock", 0xBC8BB2A4)       # a DynamicReferenceFastLoadData: CR_E_Militia
MILITIA = 0xD48918CD                                # CR_E_Militia
SPAWNS, NPCS, CHARACTER = "0x23CC8020", "0xB69F0958", "0x80064669"
POINTS, WALKS = "0x230AA510", "0xCC0ED33B"
STRATEGY, KIND, PLACE, WHERE = "0xDA9FA035", "0xF9CF9074", "0x43FE7B5C", "0x8D00320D"
SPHERE = ("DataBlock_VRT_Combat_UnarmedAdvanced", "Borgia_Archetype_Ranged_Rooftop_Patrol_GunMan_1guard_002")
SPEAR = 0x958D503B                                  # wp_Spear
TYPES = {   # name: (character, (block, entity, character there) whose SpawnNPCParams, his DynamicReferenceFastLoadData)
    "militia": (MILITIA, None, PRELOAD),
    "agile": (0xD48918C4, ("DataBlock_VRC_Combat_Survival", "Coord_Ambush_VRC_Survival_Agile_002", 0xD48918C4),
              ("Cell00041_DataBlock", 0xBC8BB2B2)),
    "brute": (0xD4890346, ("DataBlock_VRT_Combat_UnarmedAdvanced", "Coord_Ambush_VRT_UnarmedAdv_Brute_Coward_001",
                           0xD4890346), ("Cell00041_DataBlock", 0xBC8BB2B1)),
    "seeker": (0xC9DC9663, ("DataBlock_VRC_Combat_Survival", "Coord_Ambush_VRC_Survival_Seeker_003", 0xD48918F4),
               ("Cell00037_DataBlock", 0xBC8BB2B0)),       # (Rome's Seeker with his spear, worn by the room's own)
    "gunman": (0x4F94AD75, (*SPHERE, 0x4F94AD75), ("Cell00039_DataBlock", 0xBC8BB2A7)),
    # the room names them, Rome's archive has them (rome.py): the captain, Rome's Seeker, the Pope's guard
    "leader": (0xD48918D4, ("DataBlock_VRC_Combat_Survival", "Coord_Ambush_VRC_Survival_Elite_002", 0xD48918D4),
               ("Cell00321_DataBlock", 0xBC8BB2A6)),
    "seeker_rome": (0xD48918F4, ("DataBlock_VRC_Combat_Survival", "Coord_Ambush_VRC_Survival_Seeker_003", 0xD48918F4),
                    None),      # (the room's in Cell00112 didn't get him ready: the militia's, made his - handoff §28)
    "papal": (0x4F94B1E8, ("DataBlock_VRC_Combat_Survival", "Coord_Ambush_VRC_Survival_SwissGuard_002", 0x4F94B1E8), None),
    # Rome's crossbowman: the gunman's, his row of the look's table Rome's (56), the horsemen's crossbow
    "crossbowman": (0xC6E7FB3B, (*SPHERE, 0x4F94AD75), None),
}
CROSSBOW = ("DataBlock_VRC_Combat_Assassinate", "Borgia_Archetype_Horsemen_Patrol_1guard_002", 0xB16D6F3D, 56)
UNSPAWN, NEVER = "0xF02D3C85", 100000.0             # SphereStrategyParams: past this (m) they are taken away
MAX_GUARDS = 4
PREFIX = "Studio_Guard"


def settings(spec):
    """Validate the editor's guards: [{kind: "post", at: [x, y, z], facing, guards, type, respawn} or
    {kind: "patrol", points: [[x, y, z], ...], guards, type, respawn}]; type one of TYPES (militia), respawn true."""
    out = []
    for n, edit in enumerate(spec, 1):
        kind = edit.get("kind")
        try:
            guards = int(edit.get("guards", 2 if kind == "patrol" else 4))
            if kind == "post":
                places = [[float(v) for v in edit["at"]]]
                facing = float(edit.get("facing", 0))
            elif kind == "patrol":
                places = [[float(v) for v in p] for p in edit["points"]]
                facing = 0.0
            else:
                raise ValueError(f"Guards {n}: a post or a patrol.")
        except (TypeError, KeyError) as exc:
            raise ValueError(f"Guards {n} need a place.") from exc
        if any(len(p) != 3 or not all(math.isfinite(v) for v in p) for p in places) or not math.isfinite(facing):
            raise ValueError(f"Guards {n}: a point isn't three numbers.")
        if not 1 <= guards <= MAX_GUARDS:
            raise ValueError(f"Guards {n}: from 1 to {MAX_GUARDS} guards.")
        soldier = str(edit.get("type", "militia"))
        if soldier not in TYPES:
            raise ValueError(f"Guards {n}: no soldier called {soldier!r} ({', '.join(TYPES)}).")
        more = dict(type=soldier, respawn=bool(edit.get("respawn", True)))
        if kind == "patrol":
            if len(places) < 2:
                raise ValueError(f"Patrol {n} needs at least 2 points.")
            if any(math.dist(a, b) < 1 for a, b in zip(places, places[1:])):
                raise ValueError(f"Patrol {n}: two points in a row are less than 1 m apart.")
            out.append(dict(kind=kind, points=places, guards=guards, **more))
        else:
            out.append(dict(kind=kind, at=places[0], facing=facing, guards=guards, **more))
    return out


def _militia(cp, spec):
    """A guard's place made to bring in CR_E_Militia, whatever the data layers."""
    npcs = spec.fields[NPCS]
    npc = R.obj(npcs[0])
    spec.fields[NPCS] = npcs[:1]
    R.obj(npc.fields["0xB7FAB88F"]).fields[CHARACTER].id = C.id_bytes(MILITIA)
    R.obj(npc.fields["0xB94D8856"]).fields["LayerActions"] = []


def _soldier(cp, spec, soldier):
    """A guard's place made to bring in one of TYPES: the SpawnNPCParams of a room's coordinator that has him."""
    if soldier == "militia":
        return _militia(cp, spec)
    character, (block, name, there), _ = TYPES[soldier]
    tree = cp.stock.tree(block, name)
    donor = next(v for o in R.objects(tree.obj) for v in o.fields.get(NPCS, [])
                 if int.from_bytes(R.obj(R.obj(v).fields["0xB7FAB88F"]).fields[CHARACTER].id, "little") == there)
    links, _, _, _, rows = cp.stock.block(block)
    npc = clone(donor)
    o = R.obj(npc)
    for x in R.objects(o):                           # (what he names: his look's table, his weapon, its template)
        for v in x.fields.values():
            i = getattr(v, "id", None)
            if isinstance(i, (bytes, bytearray)) and len(i) == 4 and any(i):
                i = int.from_bytes(i, "little")
                if i in rows:
                    cp.needs(block, i)
                elif i in links:
                    cp.outside.add((i, links[i]))
    layers = R.obj(o.fields["0xB94D8856"])          # (a data layer of the room's: none here)
    if hasattr(layers, "fields"):
        layers.fields["LayerActions"] = []
    R.obj(o.fields["0xB7FAB88F"]).fields[CHARACTER].id = C.id_bytes(character)
    if there != character:                           # (not his: the donor's own)
        cp.outside.discard((there, links.get(there)))
    if soldier == "crossbowman":
        _crossbow(cp, o)
    if all(k != character for k, _ in cp.outside):      # (Rome's, not linked in the room: as Rome links him)
        cp.outside.add((character, links.get(character, 1)))
    cp.renew(o)
    spec.fields[NPCS] = [npc]


def _crossbow(cp, npc):
    """The gunman's SpawnNPCParams made the crossbowman's: his look's row, the horsemen's crossbow for the gun."""
    block, name, pack, row = CROSSBOW
    tree = cp.stock.tree(block, name)
    item = next(o for o in R.objects(tree.obj) if cp.schema.name_of(o.type_hash) == "SpawnInventoryParams"
                and C.uid(o.fields["EntityPack"]) == pack)
    item = clone(item)
    cp.renew(item)
    for o in R.objects(npc):
        if "0x130EF17D" in o.fields:
            o.fields["0x130EF17D"] = struct.pack("<I", row)
    slot = npc.fields["InventoryItems"][0]                  # (the gun's place, the crossbow in it)
    if getattr(slot, "obj", None) is not None:
        slot.obj = item
    else:
        npc.fields["InventoryItems"][0] = item
    for i, kind in ((pack, cp.stock.block(block)[0][pack]), (0xC6E7FB3B, 1)):
        cp.outside.add((i, kind))


def _sphere(cp, spec, respawn=True):
    """A guard's place made to come in by Ezio's distance, at its own place by the owner ("Sphere"); without
    `respawn`, never taken away again."""
    donor = R.obj(R.coordinator_of(cp.stock.tree(*SPHERE))[2].fields[SPAWNS][0])
    strategy, place = clone(donor.fields[STRATEGY]), clone(donor.fields[PLACE])
    old = R.obj(spec.fields[PLACE])
    for k in ("0x62701528", "0xDCABAE32"):
        R.obj(place).fields[k] = old.fields[k]
    if not respawn:
        R.obj(strategy).fields[UNSPAWN] = struct.pack("<f", NEVER)
    cp.renew(R.obj(strategy))
    cp.renew(R.obj(place))
    spec.fields[STRATEGY], spec.fields[PLACE] = strategy, place
    spec.fields[KIND], spec.fields[WHERE] = donor.fields[KIND], donor.fields[WHERE]


def _post(cp, n, edit):
    block, name = POST
    tree = cp.stock.tree(block, name)
    cp.needs(block, C.uid(tree.obj))
    logic = R.coordinator_of(tree)[2]
    logic.fields[SPAWNS] = logic.fields[SPAWNS][:edit["guards"]]
    for spec in logic.fields[SPAWNS]:
        _soldier(cp, R.obj(spec), edit["type"])
        _sphere(cp, R.obj(spec), edit["respawn"])
    cp.mine(tree)
    cp.place(tree, edit["at"], edit["facing"])
    cp.add(tree, f"{PREFIX}Post_{n}")


def _patrol(cp, n, edit, prefix=PREFIX):
    """A patrol (the room's, its path made `edit`'s points) -> its entity's tree; named `prefix`Patrol_`n`..."""
    block, name = PATROL
    points = edit["points"]
    tree = cp.stock.tree(block, name)
    cp.needs(block, C.uid(tree.obj))
    logic = R.coordinator_of(tree)[2]
    model = logic.fields[SPAWNS][0]
    _soldier(cp, R.obj(model), edit["type"])
    _sphere(cp, R.obj(model), edit["respawn"])
    logic.fields[SPAWNS] = [model]
    for _ in range(edit["guards"] - 1):              # (more places alike: the formation has room for them)
        c = clone(model)
        cp.renew(R.obj(c))
        logic.fields[SPAWNS].append(c)

    path = cp.stock.tree(block, PATH)
    holder = cp.stock.tree(block, PATH_HOLDER)
    old, new = path.obj.id, cp.fresh()
    cp.rows.pop(C.uid(path.obj), None)               # (the room's own path: a new one below)
    model = path.obj.fields[POINTS][0]
    path.obj.fields[POINTS] = []
    for at in points:
        p = clone(model)
        R.obj(p).fields["GlobalPosition"] = struct.pack("<3f", *at)
        path.obj.fields[POINTS].append(p)
    cp.renew(path.obj, {old: new})
    first = points[0]
    path.obj.fields["GlobalMatrix"] = struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *first, 1)
    cp.add(path, f"{prefix}Path_{n}", kind=cp.stock.block(block)[3][PATH][2], active=False)

    cp.mine(holder, {old: new})
    cp.place(holder, first)
    lo = [min(p[k] for p in points) - first[k] for k in range(3)]
    hi = [max(p[k] for p in points) - first[k] for k in range(3)]
    box = holder.obj.fields["BoundingVolume"]
    box.fields["Min"], box.fields["Max"] = struct.pack("<3f", *lo), struct.pack("<3f", *hi)
    cp.add(holder, f"{prefix}PathHolder_{n}")

    cp.mine(tree, {old: new})
    cp.place(tree, first)
    cp.add(tree, f"{prefix}Patrol_{n}")
    return tree


def apply(image, base, spec, taken, log=print):
    """Add guards to a new map (settings' list), those of an earlier build taken out."""
    edits = settings(spec)
    if not edits:
        return 0
    clear(image)
    cp = R.Copier(image, base, taken)
    for n, edit in enumerate(edits, 1):
        (_post if edit["kind"] == "post" else _patrol)(cp, n, edit)

    for soldier in dict.fromkeys(e["type"] for e in edits):   # (each soldier got ready with the HOME cell)
        ready(cp, soldier, _ready(soldier))
    posts = sum(e["kind"] == "post" for e in edits)
    cp.commit(log, f"guards: {posts} posts, {len(edits) - posts} patrols, "
                   f"{sum(e['guards'] for e in edits)} soldiers")
    return len(edits)


def ready(cp, soldier, name):
    """A soldier (one of TYPES) got ready with the HOME cell: his DynamicReferenceFastLoadData (the room's, or the
    militia's made his) as `name`, and his record. Without them he never comes."""
    character, _, kept = TYPES[soldier]
    block, i = kept or PRELOAD                       # (none in the room for him: the militia's, made his)
    links, data, _, _, rows = cp.stock.block(block)
    tree = cp.codec.decode(C.body(data, rows[i]))
    tree.obj.fields["DataLayerFilter"].fields["LayerActions"] = []
    tree.obj.fields["0x5C815D26"].id = C.id_bytes(character)
    tree.obj.id = cp.fresh()
    cp.add(tree, name, kind=N.FASTLOAD)
    cp.outside.add((character, links.get(character, 1)))     # (Rome's: not linked in the room, as Rome links them)


def _ready(soldier):
    return f"{PREFIX}Ready" if soldier == "militia" else f"{PREFIX}Ready_{soldier}"


def clear(image):
    """The guards of an earlier build taken out (a map opened from the game)."""
    i = R._home(image)
    record = C.unpack(bytes(image.files[i].payload))
    gone = {r[0] for r in N.templates.raw_objects(record[1], record[2]) if (r[1] or "").startswith(PREFIX)}
    if gone:
        N.forge_write.set_payload(image, i, C.packed(C.drop_rows(record, gone)))


def verify(path, spec):
    """Read back from a built map: every post and patrol there -> a line for the report."""
    edits = settings(spec)
    image = N.forge_write.ArchiveImage.read(path)
    record = C.unpack(bytes(image.files[R._home(image)].payload))
    names = {r[1] for r in N.templates.raw_objects(record[1], record[2])}
    want = {_ready(e["type"]) for e in edits}
    for n, e in enumerate(edits, 1):
        want |= {f"{PREFIX}Post_{n}"} if e["kind"] == "post" else {
            f"{PREFIX}Patrol_{n}", f"{PREFIX}Path_{n}", f"{PREFIX}PathHolder_{n}"}
    if not want <= names:
        raise ValueError(f"Guards do not read back: {sorted(want - names)}")
    have = {N.templates.record_key(sf) for sf in image.files}
    for soldier in {e["type"] for e in edits}:
        if TYPES[soldier][0] not in have:
            raise ValueError(f"The guards' soldier ({soldier}) is missing from the map.")
    posts = sum(e["kind"] == "post" for e in edits)
    return f"guards: {posts} posts, {len(edits) - posts} patrols"
