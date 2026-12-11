"""Where people will be able to walk on a new Brotherhood map, before it is built: the navigation the build makes
(ac2editor/crowds.py) from the collision of the map as it is being edited, in the 32 m cells the civilians are in and
the ones round a point. The routes are fitted to it as the build does.

As a program (worker.py runs it, so that the app's engine goes on answering): a request as JSON on stdin
{archive, request, at: [x, y] or null} -> one JSON line on stdout, {tris, walls, drops, cells, groups} or {error}.
"""
import json
import math
import os
import sys
from itertools import count
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]

import numpy as np  # noqa: E402

MOST_CELLS = 24


def _collision(folder):
    """A library model's collision (what scenebuild gives it), in its own space; None: it isn't built."""
    from ac2editor.scenebuild import HELPER_MATERIALS
    with open(os.path.join(folder, "scene.json"), encoding="utf-8") as f:
        sc = json.load(f)
    part = next(iter(sc["parts"].values()))
    A = np.load(os.path.join(folder, "arrays.npz"))
    names = [sc["materials"].get(k, {}).get("name", "") for k in part["materials"]]
    helper = [k for k, n in enumerate(names) if any(h in n for h in HELPER_MATERIALS)]
    tris = A[part["tris"]].astype(np.int64)
    if helper:
        tris = tris[~np.isin(A[part["tri_mat"]], helper)]
        if not len(tris):
            return None
    own = part.get("collision")
    if isinstance(own, (list, tuple)) and own and len(A[own[1]]):
        return A[own[0]].astype(np.float64), A[own[1]].astype(np.int64)
    return A[part["verts"]].astype(np.float64), tris


def edited(archive, req):
    """The map's collision with the request's changes -> a MapData (entities, shapes) for navgen."""
    import library
    from ac2editor import ac2data
    md = ac2data.load(archive, log=lambda *_a: None, layout="acb_sp")
    gone = set(req.get("removes") or [])
    moved = {m["uid"]: m["matrix"] for m in req.get("moves") or []}
    by_uid = {e.uid.hex(): e for e in md.entities}
    extra = []
    for c in req.get("copies") or []:
        e = by_uid.get(c["uid"])
        if e is not None:
            extra.append(SimpleNamespace(name=e.name, uid=e.uid, matrix=tuple(c["matrix"]), shapes=e.shapes,
                                         components=e.components, group=None, record=e.record))
    entities = [e for e in md.entities if e.uid.hex() not in gone or e.name == "VRR_Ground_Floor"]   # (it can't be)
    for e in entities:
        if e.uid.hex() in moved:
            e.matrix = tuple(moved[e.uid.hex()])
    places = [p for p in req.get("places") or [] if p.get("solid", True)
              and not p["key"].startswith(("blend:", "gp:", "ground:"))]
    folders = library.ensure(list(dict.fromkeys(p["key"] for p in places)), log=lambda *_a: None, strict=False)
    known, V, T, base = {}, [], [], 0
    for p in places:
        folder = folders.get(p["key"])
        if folder not in known:
            try:
                known[folder] = _collision(folder)
            except (OSError, KeyError, ValueError):
                known[folder] = None
        if known[folder] is None:
            continue
        v, t = known[folder]
        m = np.asarray(p["matrix"], np.float64).reshape(4, 4)
        V.append(v @ m[:3, :3] + m[3, :3])
        T.append(t + base)
        base += len(v)
    if V:
        md.shapes[b"placed"] = ("placed", np.concatenate(V), np.concatenate(T))
        md.shape_layer[b"placed"] = 1
        extra.append(SimpleNamespace(name="AC2_MergedCol_placed", uid=b"\0\0\0\0", matrix=tuple(np.eye(4).ravel()),
                                     shapes=[b"placed"], components=["InertComponent"], group=None, record=""))
    md.entities = entities + extra
    return md


def _graph(archive, cells):
    """The map's navigation (crowd_routes.World), as crowds.apply makes it."""
    from ac2editor import crowd_routes, crowds, newmap as N
    ids = count(1)
    nav = {}
    with N.Forge(archive) as f:
        for rec in f.records:
            if not N.templates._CELL_RE.match(rec.name):
                continue
            _, data, first, _ = crowds.unpack(f.read(rec))
            for pos, row in enumerate(N.templates.raw_objects(data, first)):
                if row[2] == crowds.T_NAV:
                    nav[rec.name] = (pos, crowds.body(data, row))
                    break
    with N.Forge(N._stock(N.BASE)) as f:
        rec = next(r for r in f.records if r.name == crowds.FLOW_DONOR)
        _, data, first, _ = crowds.unpack(f.read(rec))
    template = crowds.body(data, next(r for r in N.templates.raw_objects(data, first) if r[0] == crowds.FLOW_TEMPLATE))
    return crowd_routes.World("Brotherhood", nav, template, N._Worlds(), lambda: next(ids), create=cells)


def preview(archive, req, at=None):
    from ac2editor import crowd_routes, crowds
    from ac3editor import navgen
    groups, zones = [], []
    for k, spec in enumerate(req.get("crowd") or []):
        try:
            zones.append((k, crowds.settings([spec])[0]))
        except ValueError as e:
            groups.append(dict(group=k, error=str(e)))
    cells = []
    for _k, z in zones:
        cells += [c for c in sorted(z.cells()) if c not in cells]
    if at is not None:
        x, y = at
        half = crowd_routes.SIZE / 2                 # (the four cells nearest to it)
        for dx, dy in ((-half, -half), (half, -half), (-half, half), (half, half)):
            c = crowd_routes.cell_number(x + dx, y + dy)
            if c is not None and c not in cells:
                cells.append(c)
    cells = set(cells[:MOST_CELLS])
    if not cells:
        return dict(tris=[], walls=[], drops=[], cells=0, groups=groups)
    md = edited(archive, req)
    if zones and all(z.path[:, 2].min() > 1.0 for _k, z in zones):       # (as the build: nobody under what was built)
        md.entities = [e for e in md.entities if e.name != crowds.FLOOR]
    graph = _graph(archive, cells)
    g = navgen.Gen(graph, md, cells, log=lambda *_a: None)
    g.keep = [tuple(p) for _k, z in zones for p in z.path]
    g.keep_area = crowds.KEEP_AREA
    boxes = np.array([g.cellbox[c] for c in sorted(cells)]) + (-1, -1, 1, 1)
    everything = navgen.collision

    def nearby(md, zmin):                             # only what is over the cells (a whole town elsewhere is slow)
        tris, ent, surf = everything(md, zmin)
        lo, hi = tris[:, :, :2].min(1), tris[:, :, :2].max(1)
        on = np.zeros(len(tris), bool)
        for x0, y0, x1, y1 in boxes:
            on |= (hi[:, 0] >= x0) & (lo[:, 0] <= x1) & (hi[:, 1] >= y0) & (lo[:, 1] <= y1)
        return tris[on], ent[on], surf

    navgen.collision = nearby
    graph.drop_pieces([p for c in cells for p in graph.managers[c].pieces])
    for step in (g.raster, g.components, g.mesh, g.borders):
        step()
    tris, walls, drops = [], [], []
    for p in g.pieces:
        for i, t in enumerate(p.tris):
            q = np.asarray(p.corners(i))[:, :3]
            tris.append([round(float(v), 2) for v in q.ravel()])
            for e in range(3):
                if t.nbr[e] in (0xFFE4, 0xFFE2) if isinstance(t.nbr[e], int) else False:
                    (walls if t.nbr[e] == 0xFFE4 else drops).append(
                        [round(float(v), 2) for v in (*q[e], *q[(e + 1) % 3])])
    index = graph.mesh_index()
    for k, z in zones:
        if not z.cells() <= cells:
            continue
        try:
            said = "" if z.spawn_only else crowd_routes.go_round(z, index, g)
            crowds.geometry(z, index)
            groups.append(dict(group=k, said=said, closed=z.closed,
                               path=np.round(z.path, 2).tolist() if said else []))
        except ValueError as e:
            groups.append(dict(group=k, error=str(e)))
    return dict(tris=tris, walls=walls, drops=drops, cells=len(cells), groups=groups)


def main():
    out, sys.stdout = sys.stdout, sys.stderr         # (the reply alone on stdout)
    try:
        a = json.load(sys.stdin)
        at = a.get("at")
        if at is not None and not all(math.isfinite(v) for v in at):
            at = None
        res = preview(os.path.abspath(a["archive"]), a["request"], at)
    except Exception as e:  # noqa: BLE001 - the app shows it
        import traceback
        traceback.print_exc()
        res = dict(error=f"{type(e).__name__}: {e}")
    out.write(json.dumps(res) + "\n")
    out.flush()


if __name__ == "__main__":
    main()
