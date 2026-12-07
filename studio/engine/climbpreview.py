"""The climbing Build will generate, for the editor to draw before building: per object of the edit request, the
climb edges the build writes for it, made by the build's own functions (world space, climbview's edge rows).

    preview(archive, request, targets) -> {"items": [{"tag", "edges": [[x0, y0, z0, x1, y1, z1, kind, hx, hy]],
                                                     "notes": [str], "shared": key}]}

"shared": the same for every target of one outside layer (a group's or a building's: drawn once), else "".

targets: [{"tag": str (the app's), "kind": ..., "index" or "uid"}]:
* "place" (request["places"][index]): "generated" - sceneport's path: the model scaled and cut as prepare does,
  handhold rows (add_handholds), ledges on its collision (scenebuild.part_edges); "outside" - the outer-wall layer of
  its whole group (plan.outside_groups / outside_specs); "native" / "none" / ground: nothing generated (its own
  edges are the app's to draw);
* "copy" (request["copies"][index]): "generated" - an invisible climbable copy (plan.climb_spec); "outside" - as
  places, by group;
* "climbable" (uid): a map object made climbable (plan.climb_spec at its current place);
* "outside" (uid): a map building climbable outside (its whole building, as the build finds it).

The layers of "outside" and the climb_spec copies are newmodel specs: their edges are newmodel.model_edges'.
Results are kept per target and its inputs, so an unchanged object is not computed again.
"""
import hashlib
import json
import os

import numpy as np

import climbview
import library
import plan
from ac3editor import newmodel, scenebuild, sceneport

_CACHE = {}
_CACHE_MAX = 400


def _quiet(*_a, **_k):
    pass


def _world(edges, matrix):
    """Edges in an object's frame -> climbview rows in world space (the object's 4x4, AC3 row-vector)."""
    m = np.asarray(matrix, np.float64).reshape(4, 4)
    r, t = m[:3, :3], m[3, :3]
    out = []
    for e in edges:
        a, b, n0, n1 = (np.asarray(x, np.float64)[:3] for x in e[:4])
        sub = int(e[4]) if len(e) > 4 else 1
        n0, n1 = n0 @ r, n1 @ r
        out.append((a @ r + t, b @ r + t, n0 / max(np.linalg.norm(n0), 1e-9), n1 / max(np.linalg.norm(n1), 1e-9), sub))
    return climbview._edge_rows(out)


def _strip(d):
    return {k: v for k, v in d.items() if k not in ("name", "path", "map")}


def _job(req, t):
    """The inputs that decide a target's generated climbing (the cache key), or None (nothing generated)."""
    kind = t["kind"]
    if kind == "place":
        pl = req["places"][t["index"]]
        mode = library.climb_of(pl)
        if pl["key"].startswith(("blend:", "gp:")) or library.is_ground(pl["key"]):
            return None
        if mode == "generated" and pl.get("solid", True):
            return ["place", _strip(pl)]
        if mode == "outside":
            g = pl.get("group")
            members = [p for p in req["places"] if g is not None and p.get("group") == g] or [pl]
            return ["outside-places", [_strip(p) for p in members]]
        return None
    if kind == "copy":
        c = req["copies"][t["index"]]
        if c.get("climb") == "generated":
            return ["climbable", c["uid"], c["matrix"]]
        if c.get("climb") == "outside":
            g = c.get("group")
            members = [x for x in req["copies"] if g is not None and x.get("group") == g] or [c]
            return ["outside-copies", [_strip(x) for x in members]]
        return None
    moves = {mv["uid"]: mv["matrix"] for mv in req.get("moves", [])}
    if kind == "climbable":
        return ["climbable", t["uid"], moves.get(t["uid"])]
    if kind == "outside":
        return ["outside-map", t["uid"], req.get("moves", [])]
    raise ValueError(f"unknown target kind {kind!r}")


def _spec_rows(specs):
    rows = []
    for sp in specs:
        rows += _world(newmodel.model_edges(sp), sp["matrix"])
    return rows


def _outside(src, req_part, scene=None, places=()):
    md, _gr, _v = plan.ground_of(src)
    sinfo = plan.spawns_of(src)
    req = dict(dict(copies=[], climbable_outside=[], moves=[]), **req_part)
    groups = plan.outside_groups(req, md, sinfo, scene, list(places), src)
    specs, lines = plan.outside_specs(groups, src, log=_quiet) if groups else ([], [])
    return _spec_rows(specs), lines


def _compute(src, job):
    kind = job[0]
    if kind == "place":
        pl = job[1]
        scene = library.scene_for([pl], log=_quiet)
        parts, instances = sceneport.prepare(scene["parts"], scene["instances"], log=_quiet)
        notes = []
        layers = sceneport.climb_layer_specs(parts, instances)
        if layers:
            notes.append(f"over {sceneport.LEDGE_BUDGET} ledges: its collision and climbing go on {len(layers)} "
                         f"invisible piece(s), ledges under {sceneport.LAYER_MIN_LEDGE} m left out "
                         f"(the most on one piece: {max(len(sp['edges']) for sp in layers)})")
        sceneport.add_handholds(parts, "rows")
        rows = []
        for inst in instances:
            rows += _world(scenebuild.part_edges(parts[inst["part"]]), inst["matrix"])
        for sp in layers:
            rows += _world(sp["edges"], sp["matrix"])
        if len(instances) > 1:
            notes.append(f"Build cuts it into {len(instances)} pieces (edges along the cuts may differ)")
        return rows, notes
    if kind == "climbable":
        md, _gr, _v = plan.ground_of(src)
        e = next((x for x in md.entities if x.uid.hex() == job[1]), None)
        if e is None:
            return [], ["not in the map"]
        sp = plan.climb_spec(md, e, job[2] if job[2] is not None else e.matrix, "preview", src)
        if sp is None:
            return [], ["no collision to climb"]
        return _spec_rows([sp]), []
    if kind == "outside-places":
        places = job[1]
        scene = library.scene_for(places, log=_quiet)
        return _outside(src, {}, scene, places)
    if kind == "outside-copies":
        return _outside(src, {"copies": job[1]})
    if kind == "outside-map":
        return _outside(src, {"climbable_outside": [job[1]], "moves": job[2]})
    raise ValueError(kind)


def preview(archive, req, targets):
    src = os.path.abspath(archive)
    items = []
    for t in targets:
        try:
            job = _job(req, t)
            if job is None:
                items.append(dict(tag=t["tag"], edges=[], notes=[], shared=""))
                continue
            key = json.dumps([src, job], sort_keys=True)
            shared = hashlib.sha1(key.encode()).hexdigest()[:12] if job[0].startswith("outside") else ""
            if key not in _CACHE:
                if len(_CACHE) >= _CACHE_MAX:
                    _CACHE.pop(next(iter(_CACHE)))
                _CACHE[key] = _compute(src, job)
            rows, notes = _CACHE[key]
        except Exception as e:  # noqa: BLE001 - one object's failure is that object's note
            rows, notes, shared = [], [f"{type(e).__name__}: {e}"], ""
        items.append(dict(tag=t["tag"], edges=rows, notes=list(notes), shared=shared))
    return dict(items=items)
