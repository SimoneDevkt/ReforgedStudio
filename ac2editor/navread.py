"""A Brotherhood, Revelations or AC1 map's navmesh, read only, for the viewport (the app's "nav" view, AC3MP's navview.py's
answer): where people can walk, as the outline of its triangles - their walls and drops.

Each 32 m cell's NavMeshManager is read as the Brotherhood builder reads them (crowd_routes.read_manager: AC3MP's
format with a byte after each MetaLink; Revelations' the same). A whole city's are too many to draw every edge
(Constantinople: 945 managers, 967,981 triangles; 2,042,964 inner sides, 387,362 drops, 298,096 walls, 175,521
seams): only the walls (red) and drops (orange) are sent. Waypoints and crowd routes aren't (their places need the
map's grid). Cached by the file's size and time.
"""

import json
import os
import struct
import time

from . import ac2data as D, crowd_routes as CR, crowds as C, templates
from forge import Forge

VERSION = 1
EDGE_KIND = {0xFFE3: 1, 0xFFE2: 2, 0xFFE4: 3}      # (a triangle side's neighbour: seam, drop, wall - navview.py's)
SHOWN = (2, 3)                                      # drops and walls


AC1_PIECE_TAIL = 12                                 # (after a piece's bounding box, before the next: links, flags)


def _ac1_pieces(body):
    """AC1's NavMeshManager -> its pieces as (vertices, triangles, indices). AC1's has no byte between the type table
    and the manager (AC3MP's and Brotherhood's "one"), and its pieces end differently: read up to each one's bounding
    box, then 12 bytes to the next (what follows the pieces - metalinks, references - isn't read)."""
    NM = CR.NAV
    k = 8 + 12 * struct.unpack_from("<I", body, 4)[0]
    r = NM._R(bytes(body[:k]) + b"\1" + bytes(body[k:]))
    r.u32()
    r.o = 8 + 12 * r.u32()
    r.u8()
    r.obj(NM.MANAGER)
    out = []
    for _ in range(r.u32()):
        r.obj(NM.NAVMESH)
        verts = [r.f4() for _ in range(r.u32())]
        tris = [NM.Triangle.read(r) for _ in range(r.u32())]
        idx = r.u16s(r.u32())
        r.raw(r.u32())
        r.f4()
        NM.AABV.read(r)
        r.o += AC1_PIECE_TAIL
        out.append((verts, tris, idx))
    return out


def _managers(path):
    """-> each NavMeshManager's pieces [(vertices, triangles, indices)]: Brotherhood's and Revelations' (as the
    builder reads them), or AC1's."""
    from . import gameread
    game = gameread.game_of(path)
    if game:
        read = (lambda body: CR.NAV.parse_manager(body)) if game == "AC2" else (lambda body: CR.read_manager(body)[0])
        with Forge(path) as forge:                  # (AC2's: AC3MP's format, no byte after each MetaLink)
            for rec in forge.records:
                if not rec.name.startswith("Cell"):
                    continue
                d, first = D.decompress_record(forge.read(rec))
                if d is None:
                    continue
                for r in templates.raw_objects(d, first):
                    if r[2] == C.T_NAV:
                        try:
                            m = read(C.body(d, r))
                        except Exception:  # noqa: BLE001
                            continue
                        yield [(p.verts, p.tris, p.idx) for p in m.pieces]
        return
    import ac1_native
    for _rec, rows in ac1_native.read_records(path):
        for row in rows:
            if row.kind == C.T_NAV:
                try:
                    yield _ac1_pieces(row.body)
                except Exception:  # noqa: BLE001
                    continue


def nav_data(path, log=print):
    """-> navview.nav_data's dict: edges [[x0, y0, z0, x1, y1, z1, kind]], wps, links, flows (empty), cells,
    triangles."""
    t0 = time.time()
    edges, cells, ntri = [], 0, 0
    for pieces in _managers(path):
        cells += 1
        for verts, tris, idx in pieces:
            for t, tri in enumerate(tris):
                ntri += 1
                corners = [verts[idx[3 * t + j]][:3] for j in range(3)]
                for k in range(3):
                    n = tri.nbr[k]
                    kind = EDGE_KIND.get(n, 0) if isinstance(n, int) else 0
                    if kind in SHOWN:
                        a, b = corners[k], corners[(k + 1) % 3]
                        edges.append([round(float(v), 2) for v in (*a[:3], *b[:3])] + [kind])
    log(f"navmesh of {os.path.basename(path)}: {ntri} triangles in {cells} cells, {len(edges)} walls and drops "
        f"({time.time() - t0:.0f} s)")
    return dict(edges=edges, wps=[], links=[], flows=[], cells=cells, triangles=ntri)


def cached(path, log=print):
    from ac3editor.mapdata import CACHE
    st = os.stat(path)
    cp = os.path.join(CACHE, f"{os.path.basename(path)}_{st.st_size}_{int(st.st_mtime)}_navread_v{VERSION}.json")
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as fh:
            return json.load(fh)
    out = nav_data(path, log=log)
    os.makedirs(CACHE, exist_ok=True)
    with open(cp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(cp + ".tmp", cp)
    return out
