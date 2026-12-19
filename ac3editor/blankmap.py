"""Empty AC3 multiplayer arena, using the Fisher Village MOD PRIVATE slot for the first game test.

    python -m ac3editor.blankmap <FisherVillage package directory> <new output directory>

The output is a Studio project and an alternative package for the SAME playlist entry.
Keep the source package outside the output. This never installs or replaces a game file.
"""
import argparse
import hashlib
import json
import shutil
import struct
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

from . import archive, boundary, collision, gameplay, ground, mapdata as M
from . import navflows, navgen, navmodel, newmodel, spawns, territories
from datafile import compress, decompress
from forge_write import ArchiveImage, set_payload, write

MAP = "DataPC_ACGA_FisherVillage.forge"
UI = "DataPC_ACGA_FisherVillage_UI.forge"
SLOT = 0x5AFC0002
WORLD = 0x8BBE59B5
PREFIX = "RS_Ground_"
CENTRES = (-48, -16, 16, 48)


def is_arena(md):
    return Path(md.archive).name == MAP and any(e.name.startswith(PREFIX) for e in md.entities)


def template_only(entity):
    """Unplaced props held by pedestrians and effects used by the game, all stored at the origin."""
    if entity.record.startswith("Cell"):
        return entity.name.startswith(("AC3MP_CWL_", "ACGAMP_CWL_", "AC3MP_WC0", "AC2MP_Generic_OratorEntity"))
    return entity.name in ("GFX_Group_Crowd", "GFX_Debug_Global-Variable") or entity.name.startswith("ACFE_ST_FlagCTFDOM_")


def floor_models(material):
    """One surface per 32 m leaf. Only the outside rim has a vertical face and handholds."""
    for y in CENTRES:
        for x in CENTRES:
            matrix = np.eye(4)
            matrix[3, :2] = x, y
            v = np.array([(a, b, z) for z in (0, -1) for a, b in
                          [(-16, -16), (16, -16), (16, 16), (-16, 16)]], np.float64)
            t = [(0, 1, 2), (0, 2, 3)]
            for i, outside in enumerate((y == -48, x == 48, y == 48, x == -48)):
                if outside:
                    j = (i + 1) % 4
                    t.extend([(i, i + 4, j + 4), (i, j + 4, j)])
            yield dict(name=f"{PREFIX}{x+64:03}_{y+64:03}", matrix=matrix, verts=v, tris=np.array(t),
                       uv=None, material=material, climb=len(t) > 2, lod_distances=[255.0])


def placements(info, areas):
    """Keep the original facing and team layout, moving edge spawns just inside a 3 m margin."""
    out = {}
    for uid, sp in info["spawns"].items():
        modes = set(sp.modes(info))
        walls = [a for a in areas.values() if a["kind"] == "oob" and modes.intersection(a["records"])]

        def clearance(pt):
            ds = [boundary.inside_area(pt, a["corners"], a["closed"], a["ref"]) for a in walls]
            return min((d if ok else -d for ok, d in ds), default=float("inf"))

        m = spawns.level(sp.matrix)
        m[3, 2] = 0.05
        if clearance(m[3, :2]) < 3:
            others = [out.get(u, other.matrix)[3, :2] for u, other in info["spawns"].items()
                      if u != uid and other.kind == sp.kind and modes.intersection(other.modes(info))]
            angles = np.arange(16) * np.pi / 8
            directions = np.column_stack((np.cos(angles), np.sin(angles)))
            for radius in np.arange(0.25, 3.01, 0.25):
                options = (p for p in m[3, :2] + radius * directions
                           if all(np.linalg.norm(p - q) >= 1.1 for q in others))
                point = max(options, key=clearance, default=None)
                if point is not None and clearance(point) >= 3.05:
                    m[3, :2] = point
                    break
        out[uid] = m
    return out


def clear(src, dest, floor_ids, flow_ids, log=print):
    """Remove placed entities from the cells and their activation lists together.

    The resource part of a cell also holds entities (NPC props and effects). Leave those
    available to the game. Keep layer tables and serials, including shared mode entities.
    """
    schema = M.schema()
    codec = M.Codec(schema)
    info = spawns.read(src)
    starts = info["spawns"]
    placed = placements(info, boundary.areas(src))
    things = gameplay.read(src)["things"]
    goals = {u for u, th in things.items() if th.kind in gameplay.MODE_KINDS}
    keep = set(floor_ids) | {struct.pack("<I", u) for u in flow_ids}
    image = ArchiveImage.read(src)
    counts = Counter()
    with M.Forge(src) as f:
        for r in f.records:
            if not r.size or r.name == "GlobalMetaFile":
                continue
            p = M.mapwalk.Payload(r, f.read(r))
            gone = set()
            if r.name.startswith("DataBlock_ACFE_"):
                # Fisher also places ropes, awnings, collision boxes and a wall group
                # in the mode layers. Keep the boundaries and the objective entities.
                for o in p.objects:
                    if schema.name_of(o["type"]) not in ("Entity", "EntityGroup"):
                        continue
                    u = o["body"][2:6]
                    if u in starts or u in goals:
                        continue
                    e = codec.decode(o["body"]).obj
                    components = {schema.name_of(c.type_hash) for c in gameplay._comps(schema, e)}
                    if components & {"InertComponent", "GameplayCoordinatorComponent"} and not (
                            components & {"OutOfBoundsComponent", "GameplayZoneComponent"}):
                        gone.add(u)
            elif r.name.startswith("Cell"):
                entities = {o["body"][2:6] for o in p.objects
                            if schema.name_of(o["type"]) in ("Entity", "EntityGroup")}
                for o in p.objects:
                    if schema.name_of(o["type"]) == "GridCellDataBlock":
                        fields = codec.decode(o["body"]).obj.fields
                        n = int.from_bytes(fields["NumberOfObjectsToActivate"], "little")
                        gone.update(ref.id for ref in fields["Objects"][:n] if ref.id in entities and ref.id not in keep)
            out = []
            changed = False
            for o in p.objects:
                body = o["body"]
                uid = body[2:6]
                kind = schema.name_of(o["type"])
                if kind in ("Entity", "EntityGroup") and uid in gone:
                    counts["scenery"] += 1
                    changed = True
                    continue
                if kind == "GridCellDataBlock" and gone:
                    body = gameplay._unlist(codec, body, gone)
                elif kind == "Entity" and uid in starts:
                    body = collision.raw_moved(body, starts[uid].matrix, placed[uid])
                elif kind in ("Entity", "EntityGroup") and uid in goals:
                    root = codec.decode(body)
                    delta = np.eye(4)
                    delta[3, 2] = -things[uid].matrix[3, 2]
                    gameplay._move_tree(schema, root.obj, delta)
                    body = codec.encode(root)
                elif kind == "MapWorldInfo":
                    root = codec.decode(body)
                    markers = root.obj.fields["PermanentMarkers"]
                    markers[:] = [x for x in markers if M._obj(x).fields["MarkerType"] !=
                                  struct.pack("<I", gameplay.HAY_MARKER)]
                    body = codec.encode(root)
                elif kind == "World":
                    if uid != struct.pack("<I", WORLD):
                        raise ValueError("Unexpected World for Fisher Village")
                    root = codec.decode(body)
                    root.obj.fields["GridLayout"].fields["DefaultViewingDistance"] = bytes([255])
                    body = codec.encode(root)
                    counts["world"] += 1
                elif kind == "Entity" and r.name.endswith("_Fakes"):
                    matrix = np.frombuffer(body[10:74], "<f4").copy()
                    matrix[14] -= 150
                    body = body[:10] + matrix.tobytes() + body[74:]
                    counts["far tiles"] += 1
                changed |= body != o["body"]
                out.append((o["serial"], M.mapwalk.object_bytes(o, body), o["filter"]))
            if changed:
                data = M.mapwalk.rebuild(out, p.filter_table)
                packed = compress(data, first_chunk=M.mapwalk.first_chunk(data))
                if decompress(packed) != data:
                    raise ValueError(f"{r.name}: compression mismatch")
                set_payload(image, r.index, packed)
    if counts["world"] != 1 or not counts["scenery"]:
        raise ValueError(f"Unexpected map layout: {counts}")
    write(dest, image)
    log(f"Removed {counts['scenery']} placements, lowered {counts['far tiles']} distant tiles")


def build(src, dest, work, log=print):
    mid = [str(work / f"step{i}.forge") for i in range(3)]
    md = M.load(src, log=log)
    mats = [u for u, (n, _) in md.materials.items() if n == "ACGA_FISH_WoodPlanks_01A"]
    made, same = newmodel.add_models(src, mid[0], list(floor_models(mats)),
                                     id_avoid=[M.paths.DEFAULT_DATAPC, M.paths.DEFAULT_EXTRA], log=log)
    if not same or len(made) != 16:
        raise ValueError("Floor build failed")
    return prepare(mid, dest, [u for _, u in made], log)


def prepare(mid, dest, floor_ids, log=print):
    world = navmodel.NavWorld(mid[0])
    clear(mid[0], mid[1], floor_ids, world.flows, log)
    world = navmodel.NavWorld(mid[1])
    for flow in world.flows.values():
        points = [(x, y, 0.) for x, y, _ in flow.points]
        world.set_flow_points(flow, points, range(len(points)))
        # A few original joins name routes absent from the port.
        if any(u not in world.flows for u in flow.head + flow.tail):
            world.set_joins(flow, [u for u in flow.head if u in world.flows],
                            [u for u in flow.tail if u in world.flows])
    world.write(mid[1], mid[2], log=log)
    report = navgen.regenerate(mid[2], dest, cells=sorted(world.managers), log=log)
    if report["check_fails"] or report["blocked_flows"] or report["walkable squares"] != 65536:
        raise ValueError(f"Navmesh: {report['problems']}, blocked: {report['blocked_flows']}")
    return report


def check_floor_indices(path, tiles):
    """A valid grid leaf does not imply a matching World.FakeEntities entry."""
    schema = M.schema()
    codec = M.Codec(schema)
    remaining = {e.uid for e in tiles}
    for rec, name, kind, body, _ in M.iter_objects_ex(path):
        if body[2:6] not in remaining or schema.name_of(kind) != "Entity":
            continue
        fields = codec.decode(body).obj.fields
        if fields["FakeCellIndex"] != b"\xff\xff":
            raise ValueError(f"{rec}: {name} refers to a missing stand-in table")
        remaining.remove(body[2:6])
    if remaining:
        raise ValueError("Missing floor entities")


def verify(src, dest):
    """Read the actual exported archive, including the routes' encoded triangle and waypoint links."""
    md = M.load(dest)
    if md.skipped.get("unreadable records"):
        raise ValueError("Unreadable records in the arena")
    tiles = [e for e in md.entities if e.name.startswith(PREFIX)]
    if len(tiles) != 16 or len({e.record for e in tiles}) != 16:
        raise ValueError("Missing or repeated floor cell")
    check_floor_indices(dest, tiles)
    for surface in (ground.Ground(md), ground.Visible(md)):
        for x in range(-63, 64):
            for y in range(-63, 64):
                if not any(abs(z) < 0.01 for z, _ in surface.heights(x, y, up_only=True)):
                    raise ValueError(f"Missing floor at {x}, {y}")
    before = spawns.read(src)
    info = spawns.read(dest)
    for mode, group in spawns.active(before).items():
        if set(group) != set(spawns.active(info)[mode]):
            raise ValueError(f"Spawn list changed in {mode}")
    areas = boundary.areas(dest)
    pairs = territories.pairs(dest, areas)
    if len(pairs) != 1:
        raise ValueError("Expected one pair of Artifact Assault territories")
    final = spawns.plan(info, {}, [])[1]
    errors, warnings = spawns.problems(before, final, areas, pairs, changed=info["spawns"])
    gi = gameplay.read(dest)
    goals = Counter(th.kind for th in gi["things"].values())
    if goals != {"artifact": 2, "scoring_zone": 2, "domination_point": 3}:
        raise ValueError(f"Unexpected mode objects: {goals}")
    ge, gw = gameplay.problems(gi, gameplay.plan(gi), areas, pairs)
    if errors or ge:
        raise ValueError(errors + ge)
    floor = ground.Ground(md)
    for item in [*info["spawns"].values(), *gi["things"].values()]:
        x, y, z = item.matrix[3, :3]
        if not any(abs(z - h) < 0.1 for h, _ in floor.heights(x, y, up_only=True)):
            raise ValueError(f"{item.name} is off the floor")
    world = navmodel.NavWorld(dest)
    checks, problems = world.nm.check()
    routes, misses = navflows.route_check(world.nm, world.flows)
    if (any(n for k, n in checks.items() if k.endswith("FAIL")) or misses or routes["joins to nothing"]
            or not world.flows or not all(world.flow_active(f) for f in world.flows.values())):
        raise ValueError(f"Crowd navigation failed: {problems[:5]}, {misses[:5]}, {routes}")
    return dict(tiles=len(tiles), modes=len(final), starts=sum(s.kind[0] == spawns.START for s in info["spawns"].values()),
                respawns=sum(s.kind[0] == spawns.RESPAWN for s in info["spawns"].values()),
                objectives=dict(goals), routes=dict(routes), warnings=warnings + gw)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def export(source, output, built):
    """Use a separate package so building never overwrites a map open in the editor."""
    output = output.resolve()
    ui = source / UI
    with M.Forge(ui) as f:
        definition = next((f.read(r) for r in f.records if r.name == "AC3MP_ModSettings"), b"")
    if (not definition.startswith(b"AC3MPMS1") or struct.pack("<I", SLOT) not in definition
            or not definition.endswith(struct.pack("<III", WORLD, 0xFBB63E47, 18) + b"ACGA_FisherVillage")):
        raise ValueError("Expected the Fisher Village UI package with embedded settings (test18 or later)")
    report = verify(str(source / MAP), str(built))
    print(json.dumps(report, indent=2))
    package = output / "AC3MP_Mods" / "Arena"
    package.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(built, package / MAP)
    shutil.copyfile(ui, package / UI)
    lines = ["mod Arena 1.1", f"map {SLOT:08x} Arena"]
    for name in (MAP, UI):
        path = package / name
        lines.append(f"file {name} multi\\{name} {path.stat().st_size} {digest(path)}")
    lines.append(f"mount multi\\{UI}")
    (package / "mod.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    project = dict(studio_project=1, title="Arena", archive=str(package / MAP), carry_ground=False)
    (output / "Arena.ac3proj").write_text(json.dumps(project, indent=2), encoding="utf-8")
    (output / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new directory for the project and test package")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        result = Path(tmp) / MAP
        build(str(args.source / MAP), str(result), Path(tmp))
        archive.pack(path=str(result), original=str(args.source / MAP), workers=1)
        export(args.source, args.output, result)


if __name__ == "__main__":
    main()
