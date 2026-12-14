"""Kill missions for new Brotherhood maps ("kill the targets"), made of pieces of the VR training room's own.

Tried in the game (14 December 2026, handoff §34). A mission is a start ("go there" zone), targets and a time:

    targets     each its own soldier (one of guards.TYPES), standing or walking: standing, a copy of the room's
                assassination target (VRC_Combat_Assassination_Target_001), a GameplayCoordinator whose GcLSocialize
                brings one soldier in at its place; walking, a one-man patrol (guards._patrol: GcLPatrol, its path);
                brought in as the guards are (Sphere: when Ezio is within 50 m, never taken away), off until the
                mission starts. A selector's ContextID goes with the kind of coordinator it names (Rome's and the
                room's: GcLSocialize 0x18166D2D, GcLPatrol 0x4A086486 - the room's kill list has a walking one too)
    kill        the room's GcLKillTarget (Coord_KillTarget_VRC_Assassinate): the targets in its list (0xAB26CED9), each a
                ReferencingSpecification whose EntityAliasSelector names the target's GameplayCoordinator (SourceObject,
                0xA4004281) and entity (SpawningClientEntity, 0x1B4FB326); on, it counts the dead ("Targets killed:
                1/2") and marks them on the map
    scene A     no people: the start's marker; walked into -> the targets, the kill and scene B on
    scene B     an NPCActor per target (SceneReferencingSource, the same selector) - a scene waits for its actors before
                it starts, so it can't be the one that brings them in; stage k waits for target k+1's death
                (DeathConditionClip), then won; a countdown and lost; both on to an empty last stage (a stage that
                doesn't jump passes on into the next one: won into lost). With "notoriety", alert.NOTORIETY's clip
                over the mission's stages: Ezio notorious while it runs

Names of the fields, from AC2's program: 0xBF4C2013 ContextID (the room's, kept), 0x11234C04 AliasID, 0x0EA1C978 the
entity that names them, 0xB696E194 a SceneReferencingSource's ReferencingSpecifications, 0x5F768715 a condition clip's
actors.
"""

import math
import os
import struct

from . import alert, crowds as C, guards as G, newmap as N, races as R
from ac3codec.codec import Ptr, clone
from ac3editor import duplicate

BLOCK = "DataBlock_VRC_Combat_Assassinate_Body"
TARGET, KILL = "VRC_Combat_Assassination_Target_001", "Coord_KillTarget_VRC_Assassinate"
ACTORS, DEATHS = "Scene_VRT_Social_Distractions", "Scene_VRC_Combat_ComboMaster"     # (an NPCActor; a DeathConditionClip)
TARGETS = "0xAB26CED9"
SOURCE, CLIENT, CONTEXT, ALIAS = "0xA4004281", "0x1B4FB326", "0xBF4C2013", "0x11234C04"
REFERRER, SELECTOR, SPECS, WATCHED = "0x0EA1C978", "0xA9BE7A8F", "0xB696E194", "0x5F768715"
GO, GO_ONE = 0x4BC56, 0x4BC57                       # phrases: "Kill the targets.", "Kill the target."
WON, LOST = 0x48709, 0x45E68                        # "STATUS: SUCCESS", "DESYNCHRONIZED: Time expired."
SCENE_PART = N.ac2data._h("Scene")
STANDING_CONTEXT, WALKING_CONTEXT = 0x18166D2D, 0x4A086486      # (ContextID: GcLSocialize's, GcLPatrol's)
MAX_TARGETS = 8
PREFIX = "Studio_Kill"


def settings(spec):
    """Validate the editor's kill missions: [{start: [x, y, z], points: [[x, y, z], ...] (where the targets are),
    targets: [{type, path: [[x, y, z], ...]}] (each one's, in the points' order: his soldier - one of guards.TYPES, else
    the mission's "type", else militia - and the points he walks after his own; none: he stands), seconds (0: no time
    limit), notoriety (true: Ezio notorious while it runs), won, lost}] -> each with "targets" [{at, type, path}]."""
    out = []
    for n, edit in enumerate(spec, 1):
        try:
            places = [[float(v) for v in p] for p in (edit["start"], *edit["points"])]
            seconds = float(edit.get("seconds", 120))
            won, lost = int(edit.get("won", WON)), int(edit.get("lost", LOST))
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"Kill mission {n} needs a start and targets.") from exc
        if any(len(p) != 3 or not all(math.isfinite(v) for v in p) for p in places):
            raise ValueError(f"Kill mission {n}: a point isn't three numbers.")
        if not 1 <= len(places) - 1 <= MAX_TARGETS:
            raise ValueError(f"Kill mission {n}: from 1 to {MAX_TARGETS} targets.")
        if seconds and not 10 <= seconds <= 3600:
            raise ValueError(f"Kill mission {n}: the time must be between 10 seconds and an hour (0: none).")
        default = str(edit.get("type", "militia"))
        extra = edit.get("targets") or []
        targets = []
        for k, at in enumerate(places[1:], 1):
            own = extra[k - 1] if k - 1 < len(extra) and isinstance(extra[k - 1], dict) else {}
            soldier = str(own.get("type", default))
            if soldier not in G.TYPES:
                raise ValueError(f"Kill mission {n}, target {k}: no soldier called {soldier!r} ({', '.join(G.TYPES)}).")
            try:
                path = [[float(v) for v in p] for p in own.get("path") or []]
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Kill mission {n}, target {k}: a point of his path isn't three numbers.") from exc
            if any(len(p) != 3 or not all(math.isfinite(v) for v in p) for p in path):
                raise ValueError(f"Kill mission {n}, target {k}: a point of his path isn't three numbers.")
            if any(math.dist(a, b) < 1 for a, b in zip([at, *path], path)):
                raise ValueError(f"Kill mission {n}, target {k}: two points of his path are less than 1 m apart.")
            targets.append(dict(at=at, type=soldier, path=path, required=bool(own.get("required", True))))
        if not any(t["required"] for t in targets):
            raise ValueError(f"Kill mission {n}: at least one target must have to die (the others can be his guards).")
        native = edit.get("native")
        if native is not None:                       # (a mission of the game's own: natives.py)
            try:
                native = dict(card=int(native.get("card", 0x6F7DCC9B)), decline=bool(native.get("decline", True)))
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"Kill mission {n}: its mission of the game isn't a card and a yes/no.") from exc
        out.append(dict(start=places[0], points=places[1:], targets=targets, seconds=seconds,
                        notoriety=bool(edit.get("notoriety", False)), won=won, lost=lost,
                        icon=R.icon_of(edit, n, "Kill mission"), native=native))
    return out


def _selector(sel, target, context):
    """An EntityAliasSelector made to name a target: its coordinator, its entity, its first soldier."""
    _, coordinator, _ = R.coordinator_of(target)
    sel.fields[SOURCE].id = coordinator.id
    sel.fields[CLIENT].id = target.obj.id
    sel.fields[ALIAS] = b"\0\0\0\0"
    sel.fields[CONTEXT] = struct.pack("<I", context)


def _step_clip(scene, model, mission, group, start, end):
    """A ChangeMissionStepStateClip (`model`, Rome's CMM02_DeathChecker's) ending a group of steps of a mission of
    ours (Action 0: done) - how the scene tells the game's mission (handoff §37)."""
    o = clone(model)
    scene._new(o)
    o.fields["ControlledActor"] = Ptr(R.PARENT, scene.logic.id, None)
    o.fields["0xFEE209A6"] = Ptr(R.PARENT, scene.part.id, None)
    o.fields["0x5BA5C229"], o.fields["EndPoint"] = scene._link(scene.stages[start]), scene._link(scene.stages[end])
    o.fields["0x7D880CB5"] = b"\0"
    picker = R.obj(R.obj(o.fields["ActionChangeMissionStepState"]).fields["MissionStepPicker"])
    picker.fields["Mission"].id = mission
    picker.fields["MissionStep"].id = group
    scene.stages[start].fields["0x1F35A153"].append(scene._link(o))
    scene.stages[end].fields["0xDC5CB0B9"].append(scene._link(o))
    scene.logic.fields["0x09B434E0"].append(Ptr(R.INSIDE, None, o))
    return o


MISSION_STATE = ("Scene_ResetMission_NewGroup", "MissionStateConditionClip", 0)
IN_PROGRESS = 5                                     # (a Mission's state once accepted: Mission::EnterInProgress)


def _mission(cp, n, spec, native=None):
    """One kill mission. `native` {mission, intro, body (ids), ender (a ChangeMissionStepStateClip to copy)}: the game's
    mission of ours (in DataPC.forge) runs it - Ezio in the start's zone ends its Intro (its briefing, Accept /
    Decline), it in progress turns the targets on, them dead ends its Body. -> the kill coordinator's ids."""
    stock, schema, fresh = cp.stock, cp.schema, cp.fresh
    world = C.id_bytes(cp.world)

    targets, contexts, required = [], [], []
    _, _, _, rows, _ = stock.block(BLOCK)
    for k, target in enumerate(spec["targets"], 1):
        if target["path"]:                           # (walking: a one-man patrol)
            t = G._patrol(cp, k, dict(points=[target["at"], *target["path"]], type=target["type"], respawn=False,
                                      guards=1), prefix=f"{PREFIX}_{n}_Walk")
            contexts.append(WALKING_CONTEXT)
        else:
            cp.needs(BLOCK, rows[TARGET][0])
            t = stock.tree(BLOCK, TARGET)
            place = R.obj(R.coordinator_of(t)[2].fields[G.SPAWNS][0])
            if target["type"] != "militia":          # (the room's target is one already)
                G._soldier(cp, place, target["type"])
            G._sphere(cp, place, respawn=False)
            cp.mine(t)
            cp.place(t, target["at"])
            cp.add(t, f"{PREFIX}_{n}_Target_{k:02d}")
            contexts.append(STANDING_CONTEXT)
        R.coordinator_of(t)[0].fields["Active"] = b"\0"
        targets.append(t)
        required.append(target["required"])
    guards = targets                                 # (all come and go with the mission; only those that must die
    targets = [t for t, need in zip(guards, required) if need]           #  are in the kill's list and watched)
    contexts = [c for c, need in zip(contexts, required) if need]

    kill = stock.tree(BLOCK, KILL)
    model = R.coordinator_of(kill)[2].fields[TARGETS][0]
    cp.mine(kill)
    component, _, logic = R.coordinator_of(kill)
    logic.fields[TARGETS] = []
    for t, context in zip(targets, contexts):
        c = clone(model)
        o = R.obj(c)
        C.renew_objects(o, {i: fresh() for i in dict.fromkeys(duplicate.object_ids(o)) if any(i)})
        o.fields[REFERRER].id = kill.obj.id
        _selector(R.obj(o.fields[SELECTOR]), t, context)
        logic.fields[TARGETS].append(c)
    component.fields["Active"] = b"\0"
    cp.place(kill, spec["points"][0])
    cp.add(kill, f"{PREFIX}_{n}")

    start = cp.mine(stock.tree(R.LIGHTS, R.START))
    cp.place(start, spec["start"])
    R.coordinator_of(start)[0].fields["Active"] = b"\0"
    R.set_icon(start, spec["icon"])
    cp.add(start, f"{PREFIX}_{n}_Start")

    count = len(targets)
    won, lost = count + 1, count + 2
    keep = {C.id_bytes(i): b"\0\0\0\0" for i in (0xDB9DFF7B, 0xDB9DFF82, 0x7F456ECF)}
    tree_a, tree_b = cp.mine(stock.tree(N.HOME, R.SCENE), keep), cp.mine(stock.tree(N.HOME, R.SCENE), keep)
    a = R._Scene(stock, schema, fresh, tree_a, 3 if native else 2, world)
    b = R._Scene(stock, schema, fresh, tree_b, count + 3, world)

    start_actor = a.entity(start.obj.id)
    a.activate(start_actor, True, 0, 1)
    a.enters(start, 0, 1)
    go = 1
    if native:                                       # (stage 1: the Intro ended - the game's briefing; accepted -> 2)
        _step_clip(a, native["ender"], native["mission"], native["intro"], 1, 2)
        o = a._condition(a.clip((N.HOME, *MISSION_STATE), 1, 2), None, True)
        o.fields["Mission"].id = native["mission"]
        o.fields["0x0E04FA13"] = R.u32(IN_PROGRESS)
        go = 2
    a.activate(start_actor, False, go, go + 1)
    for t in guards:
        a.activate(a.entity(t.obj.id), True, go, go + 1)
    a.activate(a.entity(kill.obj.id), True, go, go + 1)
    on = a.activate(a.entity(tree_b.obj.id), True, go, go + 1)
    R.obj(on.fields["Action"]).fields["0xEAFA0DDF"] = [R.u32(SCENE_PART)]

    npc_model = next(o for o in R.objects(stock.tree(N.HOME, ACTORS).obj) if schema.name_of(o.type_hash) == "NPCActor")
    npcs = []
    for t, context in zip(targets, contexts):
        x = clone(npc_model)
        b._new(x)
        x.fields["0x09B434E0"] = []
        x.fields["0xFEE209A6"] = Ptr(R.PARENT, b.part.id, None)
        x.fields["0xE5D58E97"].id = b"\0\0\0\0"
        ref = R.obj(R.obj(x.fields["Source"]).fields[SPECS][0])
        ref.fields[REFERRER].id = tree_b.obj.id
        _selector(R.obj(ref.fields[SELECTOR]), t, context)
        b.part.fields["0xD887F5D3"].append(Ptr(R.OWNED, None, x))
        npcs.append(x)

    kill_actor = b.entity(kill.obj.id)
    target_actors = [b.entity(t.obj.id) for t in guards]
    b.message(GO if count > 1 else GO_ONE, 4, 0, won)
    if spec["notoriety"]:                            # (Ezio notorious while the mission runs)
        b.clip(alert.NOTORIETY, 0, won)
    if spec["seconds"]:
        b.countdown(spec["seconds"], 0, won)
        b.after(spec["seconds"], 0, won, then=lost)
    for k, x in enumerate(npcs):                     # (stage k: target k+1 dead -> on)
        o = b._condition(b.clip((N.HOME, DEATHS, "DeathConditionClip"), k, k + 1), None, True)
        o.fields[WATCHED] = [Ptr(R.PARENT, x.id, None)]
    b.after(0.1, count, won, then=won)
    if native:                                       # (won: the game's mission's Body ended - it is completed)
        _step_clip(b, native["ender"], native["mission"], native["body"], won, won + 1)
    for stage, text in ((won, spec["won"]), (lost, spec["lost"])):
        b.activate(kill_actor, False, stage, stage + 1)
        for t in target_actors:
            b.activate(t, False, stage, stage + 1)
        b.message(text, 4, stage, stage + 1)
        b.after(5, stage, stage + 1, then=lost + 1)
    a.part.fields["Active"] = b"\1"
    b.part.fields["Active"] = b"\0"
    cp.add(tree_a, f"{PREFIX}_{n}_SceneStart")
    cp.add(tree_b, f"{PREFIX}_{n}_Scene")
    return dict(kill=_coordinator_ids(kill), start=_coordinator_ids(start))


def _coordinator_ids(tree):
    """What a mission's step names of an entity's coordinator: entity, component, coordinator, its outputs."""
    component, coordinator, _ = R.coordinator_of(tree)
    return dict(entity=tree.obj.id, component=component.id, coordinator=coordinator.id,
                done=R.obj(coordinator.fields["0x67208CB6"]).id, failed=R.obj(coordinator.fields["0xB6D6A7EE"]).id)


ROME = "DataPC_ACR_Rome.forge"
ENDER = ("DataBlock_CMM02_Body", "CMM02_DeathChecker")  # (Rome's scene with a ChangeMissionStepStateClip)


def _ender(cp):
    """Rome's ChangeMissionStepStateClip, to copy (the game's mission told a group of its steps is done)."""
    from . import ac2install
    path = ac2install.original_of(ROME, "ACB")
    if not os.path.exists(path):
        path = os.path.join(ac2install.live_dir("ACB"), ROME)
    rome = R._Stock.__new__(R._Stock)
    rome.codec, rome.blocks = cp.codec, {}
    rome.image = N.forge_write.ArchiveImage.read(path)
    rome.files = {N.templates.record_name(sf): sf for sf in rome.image.files}
    return next(o for o in R.objects(rome.tree(*ENDER).obj) if cp.schema.name_of(o.type_hash) == "ChangeMissionStepStateClip")


def apply(image, base, spec, taken, log=print, natives_out=None):
    """Add kill missions to a new map (settings' list), those of an earlier build taken out. `natives_out` (a list)
    gets what each mission of the game's own needs in DataPC.forge (natives.py)."""
    missions = settings(spec)
    if not missions:
        return 0
    clear(image)
    cp = R.Copier(image, base, taken)
    ender = _ender(cp) if any(m["native"] for m in missions) else None
    k = 0
    for n, mission in enumerate(missions, 1):
        native = None
        if mission["native"]:
            from . import natives
            native = dict(natives.plan(base, k, cp.codec), ender=ender)
        ids = _mission(cp, n, mission, native=native)
        if mission["native"]:
            if natives_out is not None:
                natives_out.append(dict(index=k, card=mission["native"]["card"], decline=mission["native"]["decline"],
                                        start=natives._hex(ids["start"]), kill=natives._hex(ids["kill"])))
            k += 1
    for soldier in dict.fromkeys(t["type"] for m in missions for t in m["targets"]):
        G.ready(cp, soldier, f"{PREFIX}Ready_{soldier}")
    for fx in R.FXS:                                 # (the start marker's lights, as the races')
        lights, models = cp.stock.needs(R.LIGHTS, fx)
        cp.rows.update({i: (b, 0xFFFF) for i, b in lights.items()})
        cp.outside |= models
    walking = sum(bool(t["path"]) for m in missions for t in m["targets"])
    cp.commit(log, f"kill missions: {len(missions)} added, {sum(len(m['points']) for m in missions)} targets"
                   f" ({walking} walking)")
    return len(missions)


def clear(image):
    """The kill missions of an earlier build taken out (a map opened from the game)."""
    i = R._home(image)
    record = C.unpack(bytes(image.files[i].payload))
    gone = {r[0] for r in N.templates.raw_objects(record[1], record[2]) if (r[1] or "").startswith(PREFIX)}
    if gone:
        N.forge_write.set_payload(image, i, C.packed(C.drop_rows(record, gone)))


def verify(path, spec):
    """Read back from a built map: every mission there, with its targets -> a line for the report."""
    missions = settings(spec)
    image = N.forge_write.ArchiveImage.read(path)
    record = C.unpack(bytes(image.files[R._home(image)].payload))
    names = {r[1] for r in N.templates.raw_objects(record[1], record[2])}
    have = {N.templates.record_key(sf) for sf in image.files}
    for n, m in enumerate(missions, 1):
        want = {f"{PREFIX}_{n}", f"{PREFIX}_{n}_Start", f"{PREFIX}_{n}_SceneStart", f"{PREFIX}_{n}_Scene"}
        for k, t in enumerate(m["targets"], 1):
            want |= {f"{PREFIX}Ready_{t['type']}", f"{PREFIX}_{n}_WalkPatrol_{k}" if t["path"] else f"{PREFIX}_{n}_Target_{k:02d}"}
            if G.TYPES[t["type"]][0] not in have:
                raise ValueError(f"Kill mission {n}: target {k}'s soldier ({t['type']}) is missing from the map.")
        if not want <= names:
            raise ValueError(f"Kill mission {n} does not read back: {sorted(want - names)}")
    return "kill missions: " + ", ".join(
        f"{len(m['points'])} target(s)" + (f" in {m['seconds']:g} s" if m["seconds"] else "") for m in missions)
