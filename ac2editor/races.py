"""Checkpoint races for new Brotherhood maps, made of pieces of the VR training room's own (the maps' base).

A race in the game is an entity with a GameplayCoordinator whose GcLRace lists the checkpoints: entities that are only
a place, each with a radius. Here one Scene (the game's scripts: checkpoints - stages - with clips between them) runs
it all, inside the map, without a Mission (those are in DataPC.forge, every map's):

    stage 0       the start: its marker on; its zone entered -> 1
    stages 1..n   the points: at 1 the race's coordinator on (the beacons) and a countdown; each point's zone -> the
                  next stage, the last one's -> won, the time over -> lost
    won, lost     the race taken off, a message -> 0

A coordinator's outputs (done, failed) never fire here, and launching another scene stops the one that does it.

Names of the fields, from AC2's program: 0x09B434E0 Clips, 0xD887F5D3 Actors, 0xFEE209A6 ParentScene, 0x5BA5C229 the
stage a clip starts at, 0x9BA7A3A1 ConditionType, 0xB144DEA0 Checkpoints, 0x75A2E7D0 GameplayLogic, 0x7F29E296 Duration,
0xFAFF2D96 AFSString; a coordinator's 0x67208CB6 = done, 0xB6D6A7EE = failed.
"""

import math
import re
import struct
from itertools import count

from . import crowds as C, newmap as N
from ac3codec.codec import Ptr, clone
from ac3editor import duplicate

BLOCK = "DataBlock_VRC_Nav_Freerun_Race01"          # a race, its points
LIGHTS = BLOCK + "_WP"                              # a "go there" marker; the lights of both
RACE, POINT, START = "Coord_Race_VRC_Nav_Freerun_Race03", "VRC_Nav_FreerunRace_RacePoint_001", "Coord_GoTo_VRC_FreerunFeePlay001"
SCENE, FAIL, ABORT = "Scene_VRC_Nav_AgileRace_01", "Scene_ResetMission_Fail", "Scene_VRC_Combat_ComboMaster_Timer"
STUMBLE = "Scene_Nav_Basic_Stumble"
FLAG = ("Cell00135_DataBlock", "CoordGoto_VRMissionFlag")
WON, LOST = 0x4489A, 0x45E68                        # phrases: "Race won.", "DESYNCHRONIZED: Time expired."
FXS = (0x7D880E21, 0xD07F7894)                      # FX_Goto_Race, FX_Goto_ACR_Black
DONE = "0x67208CB6"
COORDINATOR = N.ac2data._h("GameplayCoordinatorComponent")
SCENE_PART = N.ac2data._h("Scene")
ACTIVATE, DEACTIVATE = 0, 1
JUMP, ONWARD, TRIGGER = 2, 9, 3                     # a condition's ConditionType (0: another scene launched; 3: fires
                                                    #  the condition's Output, a SceneOutput: a MissionStepScene waits on it)
OWNED, PARENT, NONE, INSIDE, LINK = 0, 2, 3, 4, 5   # a Ptr's status


def u32(v):
    return struct.pack("<I", v)


def f32(v):
    return struct.pack("<f", float(v))


def obj(v):
    return N.M._obj(v)


def handle(target, i):
    target.id = i


def objects(o):
    """Every object inside one, itself included."""
    yield o
    for v in o.fields.values():
        for x in (v if isinstance(v, list) else [v]):
            y = getattr(x, "obj", None) or (x if hasattr(x, "fields") else None)
            if y is not None and hasattr(y, "fields"):
                yield from objects(y)


_objects = objects


def coordinator_of(tree):
    """(the GameplayCoordinatorComponent, its GameplayCoordinator, the coordinator's logic) of an entity."""
    for c in tree.obj.fields["Components"]:
        c = obj(c)
        if "Coordinator" in c.fields:
            g = obj(c.fields["Coordinator"])
            return c, g, obj(g.fields["0x75A2E7D0"])
    raise ValueError("The game's race has no coordinator.")


ICON = "0x3BA6037F"                                 # a GcLMCPlayerGoto's map icon (the start's: 1)


def icon_of(edit, n, what="Race"):
    """The start's map icon asked for (one of the game's, as Rome's coordinators use them), or None."""
    icon = edit.get("icon")
    if icon is None:
        return None
    try:
        icon = int(icon)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} {n}: its start's icon isn't a number.") from exc
    if not 0 <= icon <= 255:
        raise ValueError(f"{what} {n}: its start's icon must be from 0 to 255.")
    return icon


def set_icon(tree, icon):
    """A "go there" start's map icon."""
    if icon is not None:
        coordinator_of(tree)[2].fields[ICON] = u32(icon)


def settings(spec):
    """Validate the editor's races: [{start: [x, y, z], points: [[x, y, z], ...], seconds, radius, won, lost}]."""
    races = []
    for n, edit in enumerate(spec, 1):
        try:
            places = [[float(v) for v in p] for p in (edit["start"], *edit["points"])]
            seconds, radius = float(edit.get("seconds", 60)), float(edit.get("radius", 3))
            won, lost = int(edit.get("won", WON)), int(edit.get("lost", LOST))
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"Race {n} needs a start, points and a time.") from exc
        if len(places) < 3:
            raise ValueError(f"Race {n} needs at least 2 points after its start.")
        if any(len(p) != 3 or not all(math.isfinite(v) for v in p) for p in places):
            raise ValueError(f"Race {n}: a point isn't three numbers.")
        if not 5 <= seconds <= 3600:
            raise ValueError(f"Race {n}: the time must be between 5 seconds and an hour.")
        if not 1 <= radius <= 10:
            raise ValueError(f"Race {n}: the points' size must be between 1 and 10 m.")
        if any(math.dist(a, b) < 2 * radius for a, b in zip(places, places[1:])):
            raise ValueError(f"Race {n}: two points in a row are closer than {2 * radius:g} m (twice their size).")
        races.append(dict(start=places[0], points=places[1:], seconds=seconds, radius=radius, won=won, lost=lost,
                          icon=icon_of(edit, n)))
    return races


class _Stock:
    """The VR training room's records, its objects by name."""

    def __init__(self, codec):
        self.codec = codec
        self.image = N.forge_write.ArchiveImage.read(N._stock(N.BASE))
        self.files = {N.templates.record_name(sf): sf for sf in self.image.files}
        self.blocks = {}

    def block(self, name):
        if name not in self.blocks:
            links, data, first, _ = C.unpack(bytes(self.files[name].payload))
            self.blocks[name] = (dict(struct.iter_unpack("<II", links[4:])), data, first,
                                 {r[1]: r for r in N.templates.raw_objects(data, first)},
                                 {r[0]: r for r in N.templates.raw_objects(data, first)})
        return self.blocks[name]

    def tree(self, block, name):
        _, data, _, rows, _ = self.block(block)
        return self.codec.decode(C.body(data, rows[name]))

    def clip(self, schema, block, name, kind, which=0):
        """A clip of one of the game's scenes, by its class."""
        found = [o for o in objects(self.tree(block, name).obj) if schema.name_of(o.type_hash) == kind]
        return found[which]

    def needs(self, block, start):
        """An object of a block and all it uses there -> ({id: bytes}, {(record id, kind) it links to})."""
        links, data, _, _, rows = self.block(block)
        todo, got, outside = [start], {}, set()
        while todo:
            i = todo.pop()
            if i in got:
                continue
            if i not in rows:
                outside.add((i, links[i]))
                continue
            r = rows[i]
            got[i] = data[r[3]:r[3] + r[4]]
            todo += [j for j in N._ids(got[i]) if j != i and (j in rows or j in links)]
        return got, outside


class _Scene:
    """A script being put together: stages, and clips from one to another."""

    def __init__(self, stock, schema, fresh, tree, stages, world):
        self.world, self.tree = world, tree
        self.stock, self.schema, self.fresh = stock, schema, fresh
        self.part = part = obj(tree.obj.fields["Components"][0])
        self.logic = next(o for a in part.fields["0xD887F5D3"] for o in [obj(a)] if schema.name_of(o.type_hash) == "LogicActor")
        self.logic.fields["0x09B434E0"] = []
        first, model = part.fields["0x4DCC102B"], part.fields["0x57DE29D9"][0]
        self.stages = [first] + [self._new(clone(model)) for _ in range(stages)]
        part.fields["0x57DE29D9"] = self.stages[1:]
        self.stages = [obj(s) for s in self.stages]
        for k, s in enumerate(self.stages):
            s.fields["Prev"] = self._link(self.stages[k - 1]) if k else Ptr(NONE, None, None)
            s.fields["Next"] = self._link(self.stages[k + 1]) if k + 1 < len(self.stages) else Ptr(NONE, None, None)
            s.fields["0xDC5CB0B9"], s.fields["0x1F35A153"] = [], []

    @staticmethod
    def _link(o):
        return Ptr(LINK, o.id, None)

    def _new(self, v, more=None):
        """A copied object's ids renewed (its own, and those inside)."""
        o = obj(v)
        remap = {i: self.fresh() for i in dict.fromkeys(duplicate.object_ids(o)) if any(i)}
        remap.update(more or {})
        C.renew_objects(o, remap)
        return v

    def entity(self, i):
        """An actor for an entity -> its id, for `activate`."""
        block, name = FLAG
        actor = clone(next(o for o in objects(self.stock.tree(block, name).obj) if self.schema.name_of(o.type_hash) == "EntityActor"))
        self._new(actor)
        actor.fields["0x09B434E0"] = []
        actor.fields["0xFEE209A6"] = Ptr(PARENT, self.part.id, None)
        actor.fields["0xE5D58E97"].id = i
        self.part.fields["0xD887F5D3"].append(Ptr(OWNED, None, actor))
        return actor

    def clip(self, source, start, end):
        """One of the game's clips, copied between two stages."""
        o = clone(self.stock.clip(self.schema, *source))
        self._new(o)
        o.fields["ControlledActor"] = Ptr(PARENT, self.logic.id, None)
        o.fields["0xFEE209A6"] = Ptr(PARENT, self.part.id, None)
        o.fields["0x5BA5C229"], o.fields["EndPoint"] = self._link(self.stages[start]), self._link(self.stages[end])
        o.fields["0x7D880CB5"] = b"\0"                              # (not disabled)
        self.stages[start].fields["0x1F35A153"].append(self._link(o))
        self.stages[end].fields["0xDC5CB0B9"].append(self._link(o))
        self.logic.fields["0x09B434E0"].append(Ptr(INSIDE, None, o))
        return o

    def _condition(self, o, then, wait):
        """What a condition does once met: `then` = a stage to jump to, None = go on."""
        o.fields["0x9BA7A3A1"] = u32(ONWARD if then is None else JUMP)
        o.fields["0x0E1929A3"].id = b"\0\0\0\0"
        o.fields["0xB0544401"].id = b"\0\0\0\0" if then is None else self.stages[then].id
        o.fields["Output"] = Ptr(NONE, None, None)
        o.fields["0x8D33F75B"].id = self.part.id
        o.fields["0x8C6D52E1"].id = self.part.id if then is None else b"\0\0\0\0"
        o.fields["Wait"] = b"\1" if wait else b"\0"
        return o

    def activate(self, actor, on, start, end):
        o = self.clip((*FLAG, "ActivateClip"), start, end)
        a = obj(o.fields["Action"])
        a.fields["Action"] = u32(ACTIVATE if on else DEACTIVATE)
        a.fields["0xEAFA0DDF"] = [u32(COORDINATOR)]
        o.fields["0xD6ADD690"] = [Ptr(o.fields["0xD6ADD690"][0].status, actor.id, None)]
        return o

    def when(self, tree, output, start, end, then=None, wait=True):
        """When an entity's coordinator gives an output (DONE...)."""
        component, coordinator, _ = coordinator_of(tree)
        o = self._condition(self.clip((*FLAG, "CoordinatorOutputConditionClip"), start, end), then, wait)
        c = obj(o.fields["0x3F270AE0"])
        c.fields["0x4D2CE1F6"].id = tree.obj.id
        c.fields["GameplayCoordinatorComponent"].id = component.id
        c.fields["GameplayCoordinatorOutput"].id = obj(coordinator.fields[output]).id

    def enters(self, tree, start, end, then=None, wait=True):
        """When the player walks into an entity's zone (its TriggerComponent's)."""
        o = self._condition(self.clip((N.HOME, STUMBLE, "ZoneConditionClip"), start, end), then, wait)
        player = next(x for a in self.part.fields["0xD887F5D3"] for x in [obj(a)]
                      if self.schema.name_of(x.type_hash) == "PlayerActor")
        o.fields["0x9BD0334E"] = Ptr(PARENT, player.id, None)
        z = obj(o.fields["ZoneCondition"])
        z.fields["0x7BD73F0E"][0].id = tree.obj.id
        z.fields["World"].id = self.world
        return o

    def after(self, seconds, start, end, then):
        o = self._condition(self.clip((N.HOME, FAIL, "AlwaysTrueConditionClip", 0), start, end), then, True)
        o.fields["0x8DAC7A8F"] = o.fields["0xB1A145D6"] = f32(seconds)
        return o

    def output(self, scene_output, seconds, start, end):
        """When a condition holds (an always-true one: `seconds` after `start`), fires one of the scene's SceneOutputs:
        a Mission of the game's own (its MissionStepScene, natives.py) waits on it - done or failed (handoff §46)."""
        o = self._condition(self.clip((N.HOME, FAIL, "AlwaysTrueConditionClip", 0), start, end), None, True)
        o.fields["0x9BA7A3A1"] = u32(TRIGGER)
        o.fields["0x8DAC7A8F"] = o.fields["0xB1A145D6"] = f32(seconds)
        o.fields["Output"] = Ptr(PARENT, scene_output, None)
        return o

    def new_output(self):
        """One more SceneOutput in the scene (the template's own is the first) -> its id."""
        lst = self.part.fields["0xC3C896C0"]
        p = clone(lst[0])
        p.obj.id = self.fresh()
        lst.append(p)
        return p.obj.id

    def countdown(self, seconds, start, end):
        """The timer on screen, going down (the combat's: the races' VRMissionTimerClip always goes up)."""
        o = self.clip((N.HOME, ABORT, "TimerClip"), start, end)
        o.fields["0x7F29E296"] = f32(seconds)
        return o

    def message(self, text, seconds, start, end, kind=7, source=FAIL, once=True):
        """A message: `text` is the id of one of the game's phrases (LocalizationPackage_*; it writes no other)."""
        o = self.clip((N.HOME, source, "AFSClip"), start, end)
        o.fields["0x8DAC7A8F"] = o.fields["0xB1A145D6"] = f32(0)
        o.fields["0x9891F29F"].id = o.fields["0x0198A325"].id = u32(0)      # (a scene's variable to write in it)
        a = obj(o.fields["ActionAFSMessage"])
        a.fields["0xFE29FCF0"], a.fields["0x3E22D969"] = u32(1 if once else 2), u32(kind)
        a.fields["0x5AC81C8F"] = u32(2)
        a.fields["0x4ABF7BAF"] = f32(seconds)
        t = obj(a.fields["0xFAFF2D96"])
        t.fields["0xE24F9AA8"], t.fields["0xCAD7F9D2"] = u32(text), b""

    def abort(self, tree, start, end):
        o = self.clip((N.HOME, ABORT, "AbortCoordinatorClip"), start, end)
        o.fields["0x4D2CE1F6"].id = tree.obj.id
        o.fields["0x6A6EB85B"].id = coordinator_of(tree)[0].id

    def kill(self, actor, start, end):
        """The game's KillClip on one of the scene's actors: the game resolves the actor's selector to the spawned NPC
        and kills it (the room's DeadBodies scene does the same)."""
        o = self.clip((N.HOME, "Scene_VRC_Social_DeadBodies_Body_001", "KillClip"), start, end)
        o.fields["ControlledActor"] = Ptr(PARENT, actor.id, None)
        return o

    def clean(self, start, end):
        """The game's MrCleanClip as ResetMission uses it: unspawns dead bodies and resets the gameplay state."""
        return self.clip((N.HOME, "Scene_ResetMission_Command", "MrCleanClip"), start, end)


def _script(scene, spec, start, race, points):
    """The stages of a race (above). `scene(n)` -> a script of n stages after the first."""
    n = len(points)
    won, lost = n + 2, n + 3
    s = scene(n + 4)
    start_actor, race_actor = s.entity(start.obj.id), s.entity(race.obj.id)
    s.activate(start_actor, True, 0, 1)
    s.enters(start, 0, 1)
    s.activate(start_actor, False, 1, 2)
    s.activate(race_actor, True, 1, 2)
    s.countdown(spec["seconds"], 1, won)                 # (these two over every point's stage)
    s.after(spec["seconds"], 1, won, then=lost)
    for k, point in enumerate(points, 1):                # the points, one after another
        s.enters(point, k, k + 1)
    s.after(0.1, n + 1, won, then=won)                   # (a zone can't jump: its stage passes, the next one jumps)
    for a, text in ((won, spec["won"]), (lost, spec["lost"])):
        s.activate(race_actor, False, a, a + 1)
        s.message(text, 4, a, a + 1)
        s.after(0.1, a, a + 1, then=0)


def fresh_ids(image, base, taken):
    """New object ids for a map (its own high half, none in use) -> (fresh() giving the next one's bytes, the World's id)."""
    used, world = set(taken), None
    prefix = re.escape(struct.pack("<H", base))
    for sf in image.files:
        _, payload, _ = N.templates.split_links(bytes(sf.payload))
        if payload is None:
            continue
        data = N.datafile.decompress(payload)
        used.update(base << 16 | struct.unpack_from("<H", data, m.start() - 2)[0]
                    for m in re.finditer(prefix, data) if m.start() >= 2)
        if world is None:
            world = next((r[0] for r in N.templates.raw_objects(data, N.datafile.first_chunk_raw_size(payload))
                          if r[2] == N.T_WORLD), None)
    ids = (i for i in count(base << 16 | 0x7000) if i not in used)
    return (lambda: C.id_bytes(next(ids))), world


class Copier:
    """Entities of the VR room copied into a new map: made the map's, placed, gathered as rows of its HOME cell."""

    def __init__(self, image, base, taken):
        self.image = image
        worlds = N._Worlds()
        self.codec, self.schema = worlds.codec, worlds.schema
        self.stock = _Stock(self.codec)
        self.fresh, self.world = fresh_ids(image, base, taken)
        self.stock_world = C.id_bytes(C.uid(worlds.read(N._stock(N.BASE)).obj))
        self.nothing = self.stock.tree(BLOCK, POINT).obj.fields["ResetData"]
        self.rows, self.active, self.outside, self.pending = {}, [], set(), []

    def renew(self, o, more=None):
        """An object's own ids (and those inside it) new."""
        remap = {i: self.fresh() for i in dict.fromkeys(duplicate.object_ids(o)) if any(i)}
        remap[self.stock_world] = C.id_bytes(self.world)
        remap.update(more or {})
        C.renew_objects(o, remap)
        return o

    def mine(self, tree, more=None):
        """A copied entity made the map's: new ids, its own world, no data layer, nothing to put back when a mission
        starts again (that names the VR room's objects)."""
        tree.obj.fields["DataLayerFilter"].fields["LayerActions"] = []
        tree.obj.fields["ResetData"] = clone(self.nothing)
        self.renew(tree.obj, more)
        return tree

    @staticmethod
    def place(tree, at, facing=0.0):
        """At a point, turned `facing` degrees about the vertical."""
        c, s = math.cos(math.radians(facing)), math.sin(math.radians(facing))
        m = [c, s, 0, 0, 0.0 - s, c, 0, 0, 0, 0, 1.0, 0, *(float(v) for v in at), 1.0]     # (0.0 - s: never -0.0)
        tree.obj.fields["GlobalMatrix"] = struct.pack("<16f", *m)

    def add(self, tree, name, kind=N.ac2data.T_ENTITY, active=True, defer=False):
        i = C.uid(tree.obj)
        if defer:                                          # (a scene: encoded at commit, after `exclusive` adds its clips)
            self.pending.append((i, kind, name, tree))
        else:
            self.rows[i] = (C.root_bytes(kind, name, self.codec.encode(tree)), 0xFFFF)
        if active:
            self.active.append(i)
        return i

    def needs(self, block, start):
        """The objects of the VR room's `block` that `start` uses (sayings, reactions...), copied as they are."""
        got, outside = self.stock.needs(block, start)
        self.rows.update({i: (b, 0xFFFF) for i, b in got.items() if i != start})
        self.outside |= outside

    def commit(self, log, what):
        """The gathered rows into the HOME cell, the records they name copied from the VR room."""
        for i, kind, name, tree in self.pending:
            self.rows[i] = (C.root_bytes(kind, name, self.codec.encode(tree)), 0xFFFF)
        self.pending = []
        home = _home(self.image)
        record = C.unpack(bytes(self.image.files[home].payload))
        have = C.row_bytes(record[1], record[2])
        rows = {i: r for i, r in self.rows.items() if i not in have}
        record = C.add_rows(record, rows, [i for i in self.active if i in rows], self.outside)
        N.forge_write.set_payload(self.image, home, C.packed(record))
        missing = C.copy_character_resources(self.image, self.stock.image, {i for i, _ in self.outside})
        if missing:                                         # (the room names them, Rome has them: the captain...)
            from . import rome
            rome.copy(self.image, missing, log=log)
        if what:
            log(what)


def apply(image, base, spec, taken, log=print, script=_script, cp=None, gates=None, commit=True):
    """Add races to a new map (settings' list), those of an earlier build taken out. `cp` (a Copier) and `commit`
    let another module (kills) build with the same one and wire the missions' exclusivity before committing;
    `gates` (a list) gets what `exclusive` needs of each race."""
    races = settings(spec)
    if not races:
        return 0
    clear(image)
    if cp is None:
        cp = Copier(image, base, taken)
    codec, schema, stock, fresh, world = cp.codec, cp.schema, cp.stock, cp.fresh, cp.world
    mine, place, add, rows = cp.mine, cp.place, cp.add, cp.rows

    def zone(tree, half):
        """How wide its TriggerComponent's zone is (a box)."""
        for c in tree.obj.fields["Components"]:
            c = obj(c)
            if "Settings" in c.fields:
                z = obj(obj(c.fields["Settings"]).fields["Zone"])
                x = struct.unpack("<4f", z.fields["0xB52A1080"])
                z.fields["0xB52A1080"] = struct.pack("<4f", half, half, *x[2:])

    for n, race_spec in enumerate(races, 1):
        radius = race_spec["radius"]
        marks, zones = [], []
        for k, at in enumerate(race_spec["points"], 1):
            point = mine(stock.tree(LIGHTS, START))            # (with a zone; its own "go there" stays off)
            coordinator_of(point)[0].fields["Active"] = b"\0"
            zone(point, radius + 1)                            # (the race's own check is a sphere of this radius: inside)
            place(point, at)
            zones.append(point)
            add(point, f"Studio_RacePoint_{n}_{k:02d}")
            marks.append(point.obj.id)

        race = stock.tree(BLOCK, RACE)
        component, _, logic = coordinator_of(race)
        model = logic.fields["0xB144DEA0"][0]
        logic.fields["0xB144DEA0"] = []
        mine(race)
        place(race, race_spec["points"][0])
        for mark in marks:
            c = clone(model)
            o = obj(c)
            C.renew_objects(o, {i: fresh() for i in dict.fromkeys(duplicate.object_ids(o)) if any(i)})
            o.fields["Entity"].id = mark
            o.fields["Radius"] = f32(radius)
            logic.fields["0xB144DEA0"].append(c)
        component.fields["Active"] = b"\0"
        add(race, f"Studio_Race_{n}")

        start = mine(stock.tree(LIGHTS, START))
        place(start, race_spec["start"])
        coordinator_of(start)[0].fields["Active"] = b"\0"
        set_icon(start, race_spec["icon"])
        add(start, f"Studio_RaceStart_{n}")

        scenes = []

        def scene(stages):
            tree = mine(stock.tree(N.HOME, SCENE), {C.id_bytes(i): b"\0\0\0\0" for i in (0xDB9DFF7B, 0xDB9DFF82, 0x7F456ECF)})
            scenes.append(_Scene(stock, schema, fresh, tree, stages, C.id_bytes(world)))
            return scenes[-1]

        script(scene, race_spec, start, race, zones)
        for k, s in enumerate(scenes):
            s.part.fields["Active"] = b"\0" if k else b"\1"          # (the first one runs by itself)
            add(s.tree, f"Studio_RaceScene_{n}_{k + 1}", defer=True)
        if gates is not None and scenes:                             # (what `exclusive` needs: start and stage ranges)
            won, lost = len(race_spec["points"]) + 2, len(race_spec["points"]) + 3
            gates.append(dict(kind="race", start=start.obj.id, scene=scenes[0].tree.obj.id,
                              hide=[(scenes[0], 1, 2)],
                              restore=[(scenes[0], won, won + 1), (scenes[0], lost, lost + 1)]))

    for fx in FXS:
        lights, models = stock.needs(LIGHTS, fx)
        rows.update({i: (b, 0xFFFF) for i, b in lights.items()})
        cp.outside |= models
    what = f"races: {len(races)} added"
    if commit:
        cp.commit(log, what)
    else:
        log(what)
    return len(races)


def exclusive(gates, log=print):
    """The missions of a map are exclusive, as the game's own (handoff §47): while one runs, the others' start points
    hide (their start coordinator off) and their start scenes stop (so their zones can't start them); at its end those
    scenes are launched again from stage 0, which turns their start markers back on."""
    n_clips = 0
    for m in gates:
        for n in gates:
            if n is m:
                continue
            for sc, lo, hi in m["hide"]:
                sc.activate(sc.entity(n["start"]), False, lo, hi)           # (the start's coordinator: marker off)
                o = sc.activate(sc.entity(n["scene"]), False, lo, hi)       # (its start scene: no longer listening)
                obj(o.fields["Action"]).fields["0xEAFA0DDF"] = [u32(SCENE_PART)]
                n_clips += 2
            for sc, lo, hi in m["restore"]:
                o = sc.activate(sc.entity(n["scene"]), True, lo, hi)        # (launched again: stage 0, marker on)
                obj(o.fields["Action"]).fields["0xEAFA0DDF"] = [u32(SCENE_PART)]
                n_clips += 1
    if log:
        log(f"missions: {len(gates)} exclusive, {n_clips} start/stop clips")
    return n_clips


def _home(image):
    return next(i for i, sf in enumerate(image.files) if N.templates.record_name(sf) == N.HOME)


def clear(image):
    """The races of an earlier build taken out (a map opened from the game)."""
    i = _home(image)
    record = C.unpack(bytes(image.files[i].payload))
    gone = {r[0] for r in N.templates.raw_objects(record[1], record[2]) if (r[1] or "").startswith("Studio_Race")}
    if gone:
        N.forge_write.set_payload(image, i, C.packed(C.drop_rows(record, gone)))


def verify(path, spec):
    """Read back from a built map: every race there, with its points -> a line for the report."""
    races = settings(spec)
    image = N.forge_write.ArchiveImage.read(path)
    record = C.unpack(bytes(image.files[_home(image)].payload))
    names = {r[1] for r in N.templates.raw_objects(record[1], record[2])}
    for n, race in enumerate(races, 1):
        want = {f"Studio_Race_{n}", f"Studio_RaceStart_{n}", f"Studio_RaceScene_{n}_1"}
        want |= {f"Studio_RacePoint_{n}_{k:02d}" for k in range(1, len(race["points"]) + 1)}
        if not want <= names:
            raise ValueError(f"Race {n} does not read back: {sorted(want - names)}")
    return f"races: {len(races)} (" + ", ".join(f"{len(x['points'])} points in {x['seconds']:g} s" for x in races) + ")"
