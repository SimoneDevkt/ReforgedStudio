"""Spawn points per game mode and out-of-bounds boundaries in Reforged Studio, on ac3editor.spawns / boundary.

    boundary_data(archive)        -> every out-of-bounds area and gameplay zone of a map for the app (corners, modes)
    placed_of(req_spawns, sinfo)  -> the request's spawn edits as spawns.plan's (placed, added)
    with_boundaries(areas, b)     -> boundary.areas with the request's new corners
    check(archive, req)           -> (errors, warnings): spawns.problems on what every mode keeps, the new boundaries
    verify(src, dest, req)        -> (ok, lines): the read-back

The request's keys:
    "spawns": {"move":   [{"uid": hex, "record": "DataBlock_ACFE_<mode>", "matrix": [16]}],
               "remove": [{"uid": hex, "record": ...}],
               "add":    [{"template": hex, "records": [...], "matrix": [16]}]}
A spawn appears in the app once per mode block that uses it (the scene cache's spawn markers); moving or removing it
there changes it in that mode only - spawns.plan splits a spawn shared by several modes (a fresh-id copy takes the
changed modes). An added spawn is a copy of one of the mode's own (its kind and team: respawn / match start, team 1 /
2): match starts are copied as raw bytes with their intro camera kit (spawns.start_copy).
    "boundaries": {area uid hex: [[x, y], ...]}      an out-of-bounds area's new corners (world x, y; closed or an open
                                                      chain, as the area was) - boundary.rebuild writes every copy
    "boundaries": {"aa:<zone uid hex>:<zone uid hex>": [[x, y], ...]}   an Artifact Assault pair's new DIVIDER (the
                                                      line between the two teams' territories, territories.pairs'
                                                      key): both territories are cut again (territories.redivide) and
                                                      rebuilt with the out-of-bounds areas (boundary.rebuild)
    "boundaries": {"aao:<zone uid hex>:<zone uid hex>": [[x, y], ...]}  the pair's new OUTER EDGE (both territories
                                                      together), with or without a new divider
Other gameplay zones are drawn, not edited here: a Domination zone follows its point (gameplayview).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np  # noqa: E402

from ac3editor import boundary, spawns  # noqa: E402

CLEAR = 3.0          # a spawn closer than this to a new boundary (and closer than before) is refused (blender_edit)


def m4(m):
    return np.asarray(m, np.float64).reshape(4, 4)


def boundary_data(archive):
    """-> [dict(uid, name, kind (oob / zone), records, modes, closed, corners [[x, y]], polygons, z (the entity's
    height), zlo, zhi)]."""
    out = []
    owners = zone_owners(archive)
    for uid, a in boundary.areas(os.path.abspath(archive)).items():
        out.append(dict(uid=uid.hex(), name=a["name"], kind=a["kind"], records=list(a["records"]),
                        role=owners.get(uid, {}).get("role", ""), team=owners.get(uid, {}).get("team", 0),
                        point=owners.get(uid, {}).get("point", ""),
                        modes=[spawns.mode_label(r) for r in a["records"]], closed=bool(a["closed"]),
                        corners=np.round(np.asarray(a["corners"], np.float64), 3).tolist(),
                        polygons=[np.round(np.asarray(p, np.float64), 3).tolist() for p in a.get("polygons", [])],
                        z=float(a["matrix"][3, 2]), zlo=float(a.get("zlo", -30.0)), zhi=float(a.get("zhi", 30.0))))
    from ac3editor import territories
    for pr in territories.pairs(os.path.abspath(archive)):
        za = pr["zones"][pr["uids"][0]]
        out.append(dict(uid=pr["key"], name=f"territory divider ({pr['name']})", kind="divider", role="divider", team=0,
                        point="", records=list(pr["records"]), modes=[spawns.mode_label(r) for r in pr["records"]],
                        closed=False, corners=np.round(np.asarray(pr["divider"], np.float64), 3).tolist(),
                        polygons=[np.round(np.asarray(pr["outline"], np.float64), 3).tolist()],
                        z=float(za["matrix"][3, 2]), zlo=float(za.get("zlo", -30.0)), zhi=float(za.get("zhi", 30.0))))
        out.append(dict(uid="aao:" + pr["key"][3:], name=f"territories' outer edge ({pr['name']})", kind="territory",
                        role="outline", team=0, point="", records=list(pr["records"]),
                        modes=[spawns.mode_label(r) for r in pr["records"]], closed=True,
                        corners=np.round(np.asarray(pr["outline"], np.float64), 3).tolist(),
                        polygons=[np.round(np.asarray(pr["outline"], np.float64), 3).tolist()],
                        z=float(za["matrix"][3, 2]), zlo=float(za.get("zlo", -30.0)), zhi=float(za.get("zhi", 30.0))))
    out.sort(key=lambda r: (r["kind"], r["name"]))
    return out


def split_boundaries(b):
    """A request's "boundaries" -> (out-of-bounds areas {uid hex: corners}, Artifact Assault territory edits
    {"aa:..." divider / "aao:..." outer edge: points})."""
    b = b or {}
    return ({h: c for h, c in b.items() if not h.startswith("aa")}, {h: c for h, c in b.items() if h.startswith("aa")})


def territory_polygons(archive, dividers, pairs=None):
    """The request's new dividers -> ({zone uid: convex pieces}, {zone uid: FX-free walls}, report lines); raises
    ValueError with what to fix (territories.redivide: each team's artifact, scoring zone and starts on its side)."""
    from ac3editor import territories
    pairs = {p["key"]: p for p in (pairs if pairs is not None else territories.pairs(os.path.abspath(archive)))}
    polys, quiet, report = {}, {}, []
    per = {}                                             # pair key -> {"line": ..., "outline": ...}
    for key, pts in (dividers or {}).items():
        k = "aa:" + key.split(":", 1)[1]
        per.setdefault(k, {})["outline" if key.startswith("aao:") else "line"] = pts
    for key, want in per.items():
        pr = pairs.get(key)
        if pr is None:
            raise ValueError(f"{key}: not an Artifact Assault territory pair of this map")
        line, outline = want.get("line"), want.get("outline")
        if line is not None and len(line) < 2:
            raise ValueError(f"{pr['name']}: the divider needs two points at least")
        if outline is not None and len(outline) < 3:
            raise ValueError(f"{pr['name']}: the territories' outer edge needs three corners at least")
        pts = lambda q: None if q is None else [tuple(map(float, p[:2])) for p in q]  # noqa: E731
        try:
            pp, qq, rep_ = territories.redivide(pr, outline=pts(outline), line=pts(line))
        except ValueError as e:
            raise ValueError(f"{pr['name']} territories: {e}") from None
        polys.update(pp)
        quiet.update(qq)
        report += rep_
    return polys, quiet, report


def zone_owners(archive):
    """{zone uid: dict(role, team, point)} - what each gameplay zone is to its mode: "territory" (Artifact Assault: the
    team whose artifact it holds), "domination" (the zone of the Domination point inside it: A / B / C), else ""."""
    import gameplayview
    from ac3editor import territories
    path = os.path.abspath(archive)
    try:
        things = list(gameplayview.things(path).values())
    except Exception:  # noqa: BLE001 - a map without gameplay objects: no owners
        return {}
    out = {}
    for uid, a in boundary.areas(path).items():
        if a["kind"] != "zone":
            continue
        recs = set(a["records"])
        for th in things:
            if not recs & set(th.records):
                continue
            p = np.asarray(th.matrix, np.float64).reshape(4, 4)[3, :2]
            if not territories.member(a.get("polygons", []), tuple(p)):
                continue
            if th.kind == "artifact" and th.team in (1, 2):
                out[uid] = dict(role="territory", team=int(th.team))
                break
            if th.kind == "domination_point":
                out[uid] = dict(role="domination", point="ABC"[th.hud - 1] if th.hud in (1, 2, 3) else "")
                break
    return out


def placed_of(req_spawns, sinfo):
    """-> (placed {uid: {record: 4x4 upright or None}}, added [(template uid, [records], 4x4)]); raises ValueError for
    a spawn / mode this map hasn't."""
    s = req_spawns or {}
    placed, added = {}, []

    def spawn(h):
        u = bytes.fromhex(h)
        if u not in sinfo["spawns"]:
            raise ValueError(f"no spawn point {h} on this map")
        return u
    for mv in s.get("move", []):
        u = spawn(mv["uid"])
        placed.setdefault(u, {})[mv["record"]] = spawns.level(m4(mv["matrix"]))
    for rm in s.get("remove", []):
        u = spawn(rm["uid"])
        placed.setdefault(u, {})[rm["record"]] = None
    for ad in s.get("add", []):
        u = spawn(ad["template"])
        added.append((u, list(ad["records"]), spawns.level(m4(ad["matrix"]))))
    return placed, added


def with_boundaries(areas, b):
    """boundary.areas with the request's new corners (uid hex -> corners) in place of the map's."""
    out = dict(areas)
    for h, corners in split_boundaries(b)[0].items():
        u = bytes.fromhex(h)
        if u in out:
            out[u] = dict(out[u], corners=np.asarray(corners, np.float64), polygons=[np.asarray(corners, np.float64)])
    return out


def _crosses(p, q, a, b):
    def side(o, x, y):
        return (x[0] - o[0]) * (y[1] - o[1]) - (x[1] - o[1]) * (y[0] - o[0])
    return side(p, q, a) * side(p, q, b) < 0 and side(a, b, p) * side(a, b, q) < 0


def boundary_problems(areas, b, final=None):
    """-> (errors, warnings) for the request's new boundaries: enough corners, no edge crossing another, and every
    spawn its modes keep (spawns.plan's `final`, else the map's) inside and clear of the walls."""
    errors, warnings = [], []
    for h, corners in split_boundaries(b)[0].items():
        u = bytes.fromhex(h)
        a = areas.get(u)
        if a is None:
            errors.append(f"{h}: not an out-of-bounds area of this map")
            continue
        if a["kind"] != "oob":
            errors.append(f"{a['name']}: a gameplay zone - not edited here (a Domination zone follows its point)")
            continue
        c = np.asarray(corners, np.float64)
        closed = a["closed"]
        if len(c) < (3 if closed else 2):
            errors.append(f"{a['name']}: {len(c)} corner(s) - a boundary needs at least {3 if closed else 2}")
            continue
        edges = [(c[i], c[(i + 1) % len(c)]) for i in range(len(c) if closed else len(c) - 1)]
        cross = sum(1 for i in range(len(edges)) for j in range(i + 2, len(edges))
                    if not (closed and i == 0 and j == len(edges) - 1) and _crosses(*edges[i], *edges[j]))
        if cross:
            errors.append(f"{a['name']}: its edges cross ({cross}x) - the walls would fold over")
        if closed and abs(boundary.signed_area(c)) < 100:
            errors.append(f"{a['name']}: under 100 m2 inside")
        for r in a["records"]:
            here = (final or {}).get(r)
            if here is None:
                continue
            for k, (kind, m) in here.items():
                p = m4(m)[3, :2]
                ok, d = boundary.inside_area(p, c, closed, a["ref"])
                lab = f"{spawns.mode_label(r)}: a {spawns.kind_label(kind)} at ({p[0]:.1f}, {p[1]:.1f})"
                if not ok:
                    errors.append(f"{lab} would be out of bounds ({a['name']}) - players spawning there die at once")
                elif d < CLEAR:
                    _ok0, d0 = boundary.inside_area(p, a["corners"], closed, a["ref"])
                    if d < d0 - 0.01:
                        errors.append(f"{lab} would be only {d:.1f} m from the boundary (it was {d0:.1f})")
    return errors, warnings


def check(archive, req, sinfo=None, areas=None, pairs=None, floor=None):
    """-> (errors, warnings, changes, final): the request's spawn edits (spawns.plan / problems) and boundaries."""
    sinfo = sinfo or spawns.read(archive)
    areas = areas if areas is not None else boundary.areas(archive)
    errors, warnings = [], []
    changes = final = None
    try:
        placed, added = placed_of(req.get("spawns"), sinfo)
    except ValueError as e:
        return [str(e)], [], None, None
    new_areas = with_boundaries(areas, req.get("boundaries"))
    if placed or added:
        try:
            changes, final = spawns.plan(sinfo, placed, added)
        except ValueError as e:
            return [str(e)], [], None, None
        changed = set(changes["move"]) | {("new", k) for k in range(len(changes["copies"]))}
        e1, w1 = spawns.problems(sinfo, final, areas=new_areas, pairs=pairs, floor=floor, changed=changed)
        errors += e1
        warnings += w1
    if req.get("boundaries"):
        if final is None:
            final = {r: {u: (sp.kind, sp.matrix) for u, sp in here.items()} for r, here in spawns.active(sinfo).items()}
        e2, w2 = boundary_problems(areas, req["boundaries"], final)
        errors += e2
        warnings += w2
        dividers = split_boundaries(req["boundaries"])[1]
        if dividers:
            try:
                territory_polygons(archive, dividers, pairs)
            except ValueError as e:
                errors.append(str(e))
    return errors, warnings, changes, final


def verify(src, dest, req):
    """The read-back: every spawn edit in the modes it was made in (moved ones at their place, removed ones no longer
    created there, added ones present), the new boundaries' corners (5 cm). -> (ok, lines)."""
    ok, lines = True, []
    s = req.get("spawns") or {}
    if s:
        before = spawns.read(src)
        after = spawns.read(dest)
        act = spawns.active(after)
        bad = []
        for mv in s.get("move", []):
            want = spawns.level(m4(mv["matrix"]))
            if not any(np.allclose(sp.matrix, want, atol=2e-3) for sp in act.get(mv["record"], {}).values()):
                bad.append(f"moved {mv['uid']} not at its place in {spawns.mode_label(mv['record'])}")
        for rm in s.get("remove", []):
            u = bytes.fromhex(rm["uid"])
            m0 = before["spawns"][u].matrix
            if u in act.get(rm["record"], {}) or any(np.allclose(sp.matrix, m0, atol=2e-3)
                                                     for sp in act.get(rm["record"], {}).values()):
                bad.append(f"removed {rm['uid']} still in {spawns.mode_label(rm['record'])}")
        for ad in s.get("add", []):
            want = spawns.level(m4(ad["matrix"]))
            kind = before["spawns"][bytes.fromhex(ad["template"])].kind
            for r in ad["records"]:
                if not any(sp.kind == kind and np.allclose(sp.matrix, want, atol=2e-3) for sp in act.get(r, {}).values()):
                    bad.append(f"added {spawns.kind_label(kind)} not in {spawns.mode_label(r)}")
        if bad:
            ok = False
            lines.append(f"FAIL: spawn points: {len(bad)} edit(s) not read back: " + "; ".join(bad[:4]))
        else:
            lines.append(f"ok: spawn points read back - {len(s.get('move', []))} moved, {len(s.get('remove', []))} "
                         f"removed, {len(s.get('add', []))} added, each in its mode")
    b, dividers = split_boundaries(req.get("boundaries"))
    if dividers:
        got = boundary.areas(dest)
        want, _q, _r = territory_polygons(src, dividers)
        bad = []
        for u, pieces in want.items():
            a = got.get(u)
            if a is None or len(a.get("polygons", [])) != len(pieces):
                bad.append(f"{u.hex()}: {0 if a is None else len(a.get('polygons', []))} pieces, want {len(pieces)}")
                continue
            a0 = sum(abs(boundary.signed_area(np.asarray(q, np.float64)[:, :2])) for q in pieces)
            a1 = sum(abs(boundary.signed_area(np.asarray(q, np.float64)[:, :2])) for q in a["polygons"])
            if abs(a0 - a1) > 0.5 + 0.002 * a0:
                bad.append(f"{a['name']}: {a1:.0f} m2, want {a0:.0f}")
        if bad:
            ok = False
            lines.append("FAIL: territories not as divided: " + "; ".join(bad))
        else:
            lines.append(f"ok: {len(want)} territory(ies) read back as divided")
    if b:
        got = boundary.areas(dest)
        bad = []
        for h, corners in b.items():
            a = got.get(bytes.fromhex(h))
            c = np.asarray(corners, np.float64)
            if a is None:
                bad.append(h)
                continue
            g = np.asarray(a["corners"], np.float64)
            near = len(g) == len(c) and all(np.min(np.linalg.norm(g - p, axis=1)) < 0.05 for p in c)
            if not near:
                bad.append(f"{a['name']} ({len(g)} corners, want {len(c)})")
        if bad:
            ok = False
            lines.append(f"FAIL: boundaries not as drawn: {', '.join(bad)}")
        else:
            lines.append(f"ok: {len(b)} boundary(ies) read back with their new corners")
    return ok, lines
