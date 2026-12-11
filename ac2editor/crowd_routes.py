"""Connect Brotherhood crowd paths to the map's navigation cells."""

import math
import struct
from collections import defaultdict

import numpy as np

from ac3editor import navcut, navgen, navmodel


NAV = navcut.navmesh_module()
ORIGIN, SIZE, WIDTH = -256, 32, 16


GROUND = 0x9726DA25                     # the maps' own floor (VRR_Ground_Floor), in the cell that is always there


def metalink_ends(body, extra):
    reader = NAV._R(body)
    reader.u32()
    count = reader.u32()
    reader.o += 12 * count
    reader.u8()
    reader.obj(NAV.MANAGER)
    for _ in range(reader.u32()):
        NAV.Piece.read(reader)
    reader.link()
    ends = []
    for _ in range(reader.u32()):
        NAV.MetaLink.read(reader)
        ends.append(reader.o)
        reader.o += extra
    return ends


def read_manager(body):
    ends = metalink_ends(body, 1)
    flags = [body[end] for end in ends]
    blocks = [body[a + 1:b] for a, b in zip([-1] + ends, ends + [len(body)])]
    return NAV.parse_manager(b"".join(blocks)), flags


def write_manager(manager, flags):
    body = manager.to_bytes()
    ends = metalink_ends(body, 0)
    if len(ends) != len(flags):
        raise ValueError("the ACB MetaLink flags do not match the manager")
    chunks = [body[a:b] + bytes((flag,)) for a, b, flag in zip([0] + ends, ends, flags)]
    return b"".join(chunks) + body[ends[-1] if ends else 0:]


def manager_declared_size(body):
    """The object header counts bytes after the FastLoad allocation pre-header, excluding status."""
    pre_header = 12 * struct.unpack_from("<I", body, 4)[0] + 7
    return len(body) - pre_header - 1


def cell_number(x, y):
    col, row = int((x - ORIGIN) // SIZE), int((y - ORIGIN) // SIZE)
    return row * WIDTH + col if 0 <= col < WIDTH and 0 <= row < WIDTH else None


def cell_name(cell):
    return f"Cell{cell:05d}_DataBlock"


class World(navmodel.NavWorld):
    """Use the shared navigation graph and terrain generator with ACB's grid and codec."""

    def __init__(self, path, raw, template, worlds, fresh, create=()):
        self.path, self.nav, self._take = path, NAV, fresh
        self._S, self._C = worlds.schema, worlds.codec
        self.nm = nm = NAV.NavMap.__new__(NAV.NavMap)
        self.width = nm.width = WIDTH
        self.size = nm.size = SIZE
        nm.col0 = nm.row0 = ORIGIN // SIZE
        nm.leaf_width = None
        nm.flows = {}
        self.off_grid, self.uids = set(), set()
        self.rec_ents = defaultdict(list)

        managers, self.original_bodies, self.original_flags = {}, {}, {}
        for record, (position, body) in raw.items():
            m, flags = read_manager(body)
            if cell_name(m.cell) != record or write_manager(m, flags) != body:
                raise ValueError(f"{record}: invalid Brotherhood navigation manager")
            managers[m.cell] = (record, position, m, body)
            self.original_bodies[m.cell] = body
            self.original_flags[m.cell] = flags

        old = next(iter(managers.values()))[2]
        for cell in sorted(set(create) - managers.keys()):
            x, y = nm.cell_corner(cell)
            bounds = NAV.AABV(0, (x, y, -250), (x + SIZE, y + SIZE, 250), 0)
            m = NAV.Manager(head=old.head, table=[], one=old.one, uid=fresh(), pieces=[], world=old.world,
                metalinks=[], navrefs=[], comp_start=[], comp_size=[], wpn_uid=0, waypoints=[], bv=bounds,
                cell=cell, tail=b"")
            managers[cell] = (cell_name(cell), None, m, b"")
            self.original_flags[cell] = []

        self._load_graph(managers, {})
        self.link_flags = {link: flag for cell, mgr in self.managers.items()
                           for link, flag in zip(mgr.links, self.original_flags[cell])}
        self._tpl = navmodel.NFlow()
        # New maps discard the VR challenge layers. An inherited filter keeps
        # these entities out of the active world even if their navigation is valid.
        donor = self._C.decode(template)
        donor.obj.fields["DataLayerFilter"].fields["LayerActions"] = []
        self._tpl.body = self._C.encode(donor)

    def new_uid(self):
        # ACB's native nav pieces, triangles, links and waypoints are indexed
        # objects with zero UIDs. Only ObjectWayPoint entries own identities.
        return 0

    def _fresh_id(self):
        return self._take()

    def cell_at(self, x, y):
        return cell_number(x, y)

    def mesh_index(self):
        source = [(t, np.asarray(p.corners(i))) for mgr in self.managers.values()
                  for p in mgr.pieces if p.flags[0] == 0 and p.flags[2] == 1
                  for i, t in enumerate(p.tris)]
        return navgen.MeshIndex(source)

    def regenerate(self, md, cells, keep, log, keep_area=0):
        generator = navgen.Gen(self, md, cells, log=log)
        _, groups = self.components()
        self.before_components = {p: group for members in groups for group in (frozenset(members),) for p in members}
        self.rebuilt_cells = set(cells)
        generator.keep, generator.keep_area = keep, keep_area
        self.drop_pieces([p for c in cells for p in self.managers[c].pieces])
        for step in (generator.raster, generator.components, generator.mesh, generator.borders,
                     generator.waypoints, generator.lists):
            step()
        # People appear only on navigation that comes from a body marked as ground (ValidateSpawnPosition asks its
        # source; of the 5,438 sources of Florence's, 7 are). Placed models aren't: theirs is said to be the floor's.
        for c in cells:
            for p in self.managers[c].pieces:
                p.source = (0, GROUND)
        empty = [c for c in cells if not self.managers[c].pieces]
        if empty:
            log(f"Crowd navigation: {len(empty)} rebuilt cells without walkable collision")
        return generator

    def changes(self, rebuilt):
        if rebuilt:
            number, groups = self.components()
            # Nobody appears on a small island of navigation: ground built over the floor, joined to nothing (islands
            # of 12 and 40 pieces stayed empty, the floor's 377 had people). It is listed as part of the largest.
            main = max(groups, key=len)
            islands = [g for g in groups if g is not main and any(p.mgr.cell in self.rebuilt_cells for p in g)]
            islands.append([p for c in self.rebuilt_cells for p in self.managers[c].pieces if number[p] == 0xFF])
            groups = [[*main, *(p for g in islands for p in g)]] + [g for g in groups if g is not main and g not in islands]
            ordered = [sorted(group, key=lambda p: (p.mgr.cell, p.mgr.pieces.index(p))) for group in groups]
            by_cell = defaultdict(list)
            after = {}
            for group in ordered:
                members = frozenset(group)
                after.update((p, members) for p in group)
                for cell in {p.mgr.cell for p in group}:
                    by_cell[cell].append(group)
            live = {p for manager in self.managers.values() for p in manager.pieces}
            for manager in self.managers.values():
                if (manager.cell not in self.rebuilt_cells
                        and all(self.before_components.get(p) == after.get(p) for p in manager.pieces)
                        and all(p in live for _, p in manager.stock_navrefs)):
                    continue
                # The component byte indexes the local table, even across cells.
                local = by_cell[manager.cell]
                if len(local) > 255:
                    raise ValueError(f"{manager.record}: too many connected navigation components.")
                manager.stock_navrefs = []
                starts, lengths = [], []
                for p in manager.pieces:
                    p.component = 0xFF
                for rank, group in enumerate(local):
                    starts.append(len(manager.stock_navrefs))
                    lengths.append(len(group))
                    manager.stock_navrefs.extend((0, p) for p in group)
                    for p in group:
                        if p.mgr is manager:
                            p.component = rank
                manager.stock_comp = (starts, lengths)
        for manager in self.managers.values():
            for link in manager.links:
                link.objwp = [(uid or self._take(), waypoint.uid, waypoint, near)
                              for uid, _, waypoint, near in link.objwp]
        managers, flows = self.serialize(keep_components=True)
        changed = {}
        for cell, body in managers.items():
            m = NAV.parse_manager(body)
            flags = [self.link_flags.get(link, 0) for link in self.managers[cell].links]
            encoded = write_manager(m, flags)
            if encoded != self.original_bodies.get(cell):
                checked, flags = read_manager(encoded)
                if write_manager(checked, flags) != encoded or checked.table_check():
                    raise ValueError(f"{cell_name(cell)}: generated navigation manager failed readback")
                changed[cell] = encoded
        return changed, flows


SHORTEST = 1.4                          # m: a stretch of a route (one round an obstacle; by hand, 2)


def go_round(zone, index, generator):
    """Fit a route to the walkable ground: as drawn if it's clear, else narrower, else round what is in the way (its
    path, width and bounds changed) -> what was done, or ""."""
    def clear(path, width):
        lo = np.maximum(np.minimum(zone.lo, path[:, :2].min(0) - width / 2 - 0.5), -256)
        hi = np.minimum(np.maximum(zone.hi, path[:, :2].max(0) + width / 2 + 0.5), 256)
        try:
            for _ in route_samples(path, zone.closed, (lo, hi), width, index, generator):
                pass
        except ValueError:
            return False
        zone.path, zone.width, zone.lo, zone.hi = path, width, lo, hi
        return True

    asked = zone.width
    widths = [asked] + [w for w in (2.0, 1.5, 1.0) if w < asked]
    for w in widths:
        if clear(zone.path, w):
            return "" if w == asked else f"its route narrowed from {asked:.1f} to {w:.1f} m, to pass what is beside it"

    G, res, roomy = generator.G, navgen.RES, generator._clearance()

    def place(i):
        return np.array([(G.gx[i] + 0.5) * res, (G.gy[i] + 0.5) * res, G.z[i]])

    def off_walls(q):
        a = generator.anchor(q)
        return a is not None and a[2] is not None and roomy[a[2]] >= 1.0

    stops = []
    for k, p in enumerate(zone.path, 1):
        a = generator.anchor(p)
        i = a[2] if a is not None else None
        if i is None:
            i = generator._free_spot(p, 4.0, lambda q: True)
        if i is None:
            raise ValueError(f"point {k} ({p[0]:.1f}, {p[1]:.1f}, {p[2]:.1f}) isn't on ground people can walk on; move it.")
        if roomy[i] < 1.0:                            # (against a wall: no room for the route's width)
            better = generator._free_spot(p, 3.0, off_walls)
            i = i if better is None else better
        stops.append(int(i))
    pairs = list(zip(stops, stops[1:] + stops[:1] if zone.closed else stops[1:]))
    path = []
    for k, (a, b) in enumerate(pairs, 1):
        way = generator._path(a, b) if a != b else None
        if way is None:
            raise ValueError(f"people can't walk from point {k} to point {k % len(stops) + 1}: something is in the way and "
                             "there's no way round near it; move one of them.")
        legs = [place(i) for i in way]
        path.append(legs[0])
        for q in legs[1:-1]:                          # (a corner too close to the one before, or to the end: cut)
            if np.linalg.norm((q - path[-1])[:2]) >= 1.5 and np.linalg.norm((q - legs[-1])[:2]) >= 1.5:
                path.append(q)
    if not zone.closed:
        path.append(place(stops[-1]))
    fine = [path[0]]                                  # (and points along it at the ground's height: slopes)
    for q in path[1:] + ([path[0]] if zone.closed else []):
        p = fine[-1]
        n = max(1, int(np.linalg.norm((q - p)[:2]) // 6))
        for j in range(1, n):
            r = p + (q - p) * (j / n)
            hit = index.locate(r, dz=3)
            fine.append(np.array([r[0], r[1], hit[1] if hit else r[2]]))
        fine.append(q)
    if zone.closed:
        fine.pop()
    kept = []
    for p in fine:
        if not kept or np.linalg.norm((p - kept[-1])[:2]) >= SHORTEST:
            kept.append(p)
    fine = np.array(kept)
    for w in widths + [0.6]:
        if clear(fine, w):
            return "its route goes round what is in the way" + (f", {w:.1f} m wide" if w < asked else "")
    raise ValueError("there isn't room for its route between the things round it; move its points to open ground.")


def split_path(path, closed):
    """Keep individual CrowdFlows short and in reach of neighbouring leaf cells."""
    ends = np.roll(path, -1, axis=0) if closed else path[1:]
    for a, b in zip(path, ends):
        delta = b - a
        length = np.linalg.norm(delta[:2])
        if length < SHORTEST:
            raise ValueError("each crowd path segment must be at least 2 m long")
        n = math.ceil(length / 24)
        for i in range(n):
            yield a + (i / n) * delta, a + ((i + 1) / n) * delta


def route_samples(path, closed, bounds, width, index, terrain=None):
    lo, hi = bounds
    for a, b in split_path(path, closed):
        delta = b - a
        length = np.linalg.norm(delta[:2])
        across = np.array((-delta[1], delta[0])) / length
        margin = min(0.6 / length, 0.1)
        if terrain is not None:
            for offset in (-width / 2, 0, width / 2):
                side = np.array((*(across * offset), 0.0))
                if not terrain.clear_walk(a + margin * delta + side, b - margin * delta + side):
                    raise ValueError(f"Crowd path crosses blocked collision near ({a[0]:.1f}, {a[1]:.1f}).")
        for t in np.linspace(margin, 1 - margin, int(np.ceil(length / 0.35)) + 1):
            p = a + t * delta
            for offset in (-width / 2, 0, width / 2):
                q = p[:2] + across * offset
                if np.any(q < lo) or np.any(q > hi) or not index.locate((*q, p[2]), dz=1):
                    raise ValueError(f"Crowd path leaves its zone or walkable ground near ({q[0]:.1f}, {q[1]:.1f}).")
        n = max(3, int(np.ceil(length / 3)) + 1)
        points, triangles = [], []
        for t in np.linspace(margin, 1 - margin, n):
            p = a + t * delta
            tri, elevation = index.locate(p, dz=1)
            points.append((p[0], p[1], elevation))
            triangles.append(tri)
        yield points, triangles


def add_path(world, zone, number, index, generator=None):
    """Add the authored route, with anchors and waypoint ties in the relevant cells."""
    flows = []
    for points, anchors in route_samples(zone.path, zone.closed, (zone.lo, zone.hi), zone.width, index, generator):
        center = points[len(points) // 2]
        manager = world.managers[world.cell_at(*center[:2])]
        name = f"CF_Studio_Crowd_{number}_{len(flows) + 1}"
        flow = world.add_flow(points, manager, width=zone.width, bidir=zone.bidir, name=name)
        flow.link.f = b"\x01\0\0"
        world.set_flow_tris(flow, anchors)
        grounded = [(world.wp_pos(w), w) for g in world.managers.values() if world.near(manager.cell, g.cell)
                    for w in g.wps if not w.flowcode]
        for i, (p, anchor) in enumerate(zip(points, anchors)):
            if generator:
                nearby = generator._ties(p, generator.anchor(p))
            else:
                distances = sorted((float(np.linalg.norm(np.asarray(q) - p)), j) for j, (q, _) in enumerate(grounded))
                nearby = [grounded[j][1] for dist, j in distances[:3] if dist <= 20]
            nearby = [w for w in nearby if world.near(w.mgr.cell, manager.cell)]
            if not nearby:
                raise ValueError(f"No ground waypoints near crowd path ({p[0]:.1f}, {p[1]:.1f}).")
            ou, wu, wp, _ = flow.link.objwp[i]
            flow.link.objwp[i] = (ou, wu, wp, nearby)
            for w in nearby:
                edge = (NAV.WP_METALINK, flow.link)
                if edge not in w.links:
                    w.links.append(edge)
        flows.append(flow)
    for i, flow in enumerate(flows):
        head = flows[i - 1] if i or zone.closed else None
        tail = flows[(i + 1) % len(flows)] if i + 1 < len(flows) or zone.closed else None
        world.set_joins(flow, head=[head.uid] if head else [], tail=[tail.uid] if tail else [])
        for k, neighbour, endpoint in ((0, head, -1), (-1, tail, 0)):
            if neighbour is None:
                continue
            if world.near(flow.link.mgr.cell, neighbour.link.mgr.cell):
                flow.wps[k].links.append((NAV.WP_METALINK, neighbour.link))
                flow.link.objwp[k][3].append(neighbour.wps[endpoint])
    return flows
