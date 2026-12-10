"""AC1 streaming cells: which cell a moved or copied entity goes to, and the resources it needs there.

Measured on Paradise, Masyaf and Acre. An entity only refers to resources held by its own cell record, by the
larger cells around it, by the GridCell dependency lists of those cells, by the world record, or by DataPC.forge.
The game repeats resource rows (same UID, same bytes) in as many cell records as need them: so does `closure`.
A cell record is the GridCellDataBlock, then the rows it lists in ascending UID order, then unlisted resources.

The order of the rows is not free (AssassinsCreed_Dx10.exe, 0x918f40). The game reads a record in step with a queue
of wanted UIDs: the cell's list first, then, for each object read, the ones it names. A wanted object that isn't
loaded must be the next row; if it isn't, it is taken as missing (a null collision shape: the crash of the first new
models), and an unwanted row stops everything after it from loading. Rows already in memory are skipped, which is why
copies of loaded resources worked in any order. `load_order` is that queue: it gives the exact order of 6,859 of 6,866 cells of seven maps, and the same set of rows in all.
"""
from collections import Counter, defaultdict
import struct
import numpy as np
import ac1_native as N
import native_placement as P

RESOURCES = ('Mesh', 'LODSelector', 'Material', 'TextureSet', 'TextureMapSpec', 'TextureMap', 'TextureSelector',
             'MeshShape', 'BoxShape', 'BarrelShape', 'CapsuleShape', 'ListShape', 'CollisionMaterial')
KINDS = {N.H(k) for k in RESOURCES}
NOISE = {N.H(k) for k in ('GridCellDataBlock', 'SoundBao', 'Animation')}       # (a UID in these is a list entry, or a coincidence)
LEAVES = {N.H('TextureMap')}    # no references, and large


def side(rect):
    return rect[2]-rect[0]


def pick_cell(home, point, bounds):
    """The cell for an entity of cell `home` whose pivot goes to `point`: home while inside it, else the cell of
    the same level there, else the next larger existing one, else the largest smaller one."""
    if home in bounds and P.within(bounds[home], point):
        return home
    here = [n for n, r in bounds.items() if P.within(r, point)]
    size = side(bounds[home]) if home in bounds else 0
    up = [n for n in here if side(bounds[n]) >= size]
    if up:
        return min(up, key=lambda n: side(bounds[n]))
    P.require(here, 'Outside the streaming grid of the map')
    return max(here, key=lambda n: side(bounds[n]))


def _named_part(row):
    """The part of a row's body that can name other rows: not the geometry and pixels, where a UID is a coincidence."""
    b = row.body
    if row.kind in LEAVES or row.kind == N.H('NavMeshManager'):
        return b''
    if row.kind == N.H('MeshShape'):
        p = 13+16*N.u32(b, 9); p += 4+N.u32(b, p)+16; p += 4+2*N.u32(b, p); p += 4+N.u32(b, p)
        return b[p:]
    if row.kind == N.H('Mesh') and N.find_hash(b, 'CompiledMesh', 9) == 27:
        p = 71+N.u32(b, 43)+N.u32(b, 47)
        return b[p:]
    if row.kind == N.H('Mesh'):
        p = N.find_hash(b, 'CompiledMesh', 9)
        if p > 0 and p+8+N.u32(b, p+4) < len(b):
            return b[9:p]+b[p+N.u32(b, p+4):]
    if row.kind == N.H('Entity'):
        p = b.rfind(N.U32.pack(N.H('GameStateData')))       # (the saved state: numbers)
        if p > 0:
            return b[9:p]
    return b[9:]


# (class, bytes from its hash to a UID that is only a name there: it loads nothing)
WEAK = [(N.U32.pack(N.H(k)), d) for k, d in (('MeshInstanceData', 5), ('OverrideDefinition', 4), ('MenuClip', 51),
        ('AnimateClip', 51), ('SpawnedEntitySpecification', 12), ('SpawnedInventorySpecification', 12))]


def references(row, uids):
    """The members of `uids` (sorted uint32 array) that a row asks the game for, in order. The meshes an object
    draws are asked for by its Visual (or that one's LODSelector), not by its MeshInstanceData."""
    b = _named_part(row)
    a = np.frombuffer(b, np.uint8).astype(np.uint32)
    if len(a) < 4 or not len(uids):
        return []
    v = a[:-3] | a[1:-2] << 8 | a[2:-1] << 16 | a[3:] << 24
    at = np.minimum(np.searchsorted(uids, v), len(uids)-1)
    out = {}
    for j in np.flatnonzero(uids[at] == v).tolist():
        if not any(j >= d and b[j-d:j-d+4] == h for h, d in WEAK):
            out[struct.pack('<I', int(v[j]))] = True
    return list(out)


def load_order(rows, rank=None):
    """The rows of a cell record in the order the game asks for them, without the ones it never would. rank: {UID:
    place} for rows whose references are asked for in that order instead of the order they are written in."""
    by = {N.U32.pack(r.serial): r for r in rows}
    uids = np.array(sorted(r.serial for r in rows), np.uint32)
    grid = next(r for r in rows if r.kind == N.H('GridCellDataBlock'))
    queue, seen, out = [N.U32.pack(grid.serial)], set(), []
    for u in queue:
        if u in seen or u not in by:
            continue
        seen.add(u); out.append(by[u])
        new = N.cell_objects(grid) if by[u] is grid else references(by[u], uids)
        if rank and u in rank and by[u] is not grid:
            new = sorted(new, key=lambda x: rank.get(x, len(rank)))
        queue.extend(new)
    return out


class Catalog:
    """One read of the map: where every resource row is, and the dependency list of every cell."""
    def __init__(self, archive, decoder=None):
        self.archive, self.decoder = archive, decoder
        self.bounds = P.ac1_grid(archive, decoder)
        self.where = defaultdict(list)
        self.deps, self.world, self._rows = {}, set(), {}
        block, deps = {}, {}
        self._fake = defaultdict(Counter)
        for rec, rr in N.read_records(archive, decoder):
            for r in rr:
                if r.kind == N.H('World'):
                    self.world.add(rec.name)
                elif r.kind == N.H('GridCellDataBlock') and rec.name in self.bounds:
                    block[rec.name] = r.uid
                elif r.kind == N.H('GridPartition'):
                    b = r.body; p = 17
                    for _ in range(N.u32(b, 13)):
                        uid, n = struct.unpack_from('<II', b, p+8)
                        deps[struct.pack('<I', uid)] = {b[p+16+4*i:p+20+4*i] for i in range(n)}
                        p += 16+4*n
                elif r.kind == N.H('Entity') and rec.name in self.bounds:
                    from ac1_build import bounding
                    try:
                        self._fake[rec.name][struct.unpack_from('<H', r.body, bounding(r.body)-14)[0]] += 1
                    except (ValueError, struct.error):
                        pass
                elif r.kind in KINDS and r.uid is not None:
                    self.where[r.uid].append(rec.name)
        for name, uid in block.items():
            self.deps[name] = deps.get(uid, set())
        self.uids = np.array(sorted(N.u32(u, 0) for u in self.where), np.uint32)

    def fake_cell(self, cell):
        """The FakeCellIndex of the entities of `cell` (one value per small cell; 0xFFFF in the large ones)."""
        known = self._fake.get(cell)
        return known.most_common(1)[0][0] if known else 0xFFFF

    def loaded_with(self, cell):
        """The records in memory whenever `cell` is: itself, the cells around it, the world."""
        r = self.bounds[cell]
        return {cell, *self.world, *(n for n, o in self.bounds.items() if P.contains(o, r))}

    def row(self, uid):
        from forge import Forge
        name = self.where[uid][0]
        if name not in self._rows:
            with Forge(str(self.archive)) as f:
                rec = next(r for r in f.records if r.name == name)
                rr = N.rows(N.decode_chunked(f.read(rec), self.decoder))
            self._rows[name] = {r.uid: r for r in rr if r.kind in KINDS}
        return self._rows[name][uid]

    def closure(self, row, cell):
        """The resource rows an entity (or resource) row needs that `cell` would not have."""
        loaded = self.loaded_with(cell)
        listed = set().union(*(self.deps.get(n, ()) for n in loaded))
        out = {}; queue = [row]
        while queue:
            for u in references(queue.pop(), self.uids):
                if u in out or u in listed or loaded.intersection(self.where[u]):
                    continue
                out[u] = r = self.row(u)
                queue.append(r)
        return list(out.values())


def rescue(catalog, gone, arrivals, resources, replace, shared=(), shrunk=()):
    """A cell whose objects leave loses the resources only they asked for, and other cells may count on those: adds
    them to `resources` of the cells that do. -> {uid: the mission record that does}: objects that can't leave (what
    such a record loads, and when, isn't known). The world's own record is always loaded, so it counts on no cell;
    nothing is lost of what DataPC.forge (in `shared`) has too. shrunk: groups (in `replace`) some objects leave."""
    import ac1_topology as T
    archive, decoder, bounds = catalog.archive, catalog.decoder, catalog.bounds
    lost, home, needs = {}, defaultdict(set), {}    # rows by UID, the cells losing them, what each object reaches
    for rec, rr in N.read_records(archive, decoder):
        out = {r.uid for r in rr if r.uid in gone}
        less = {r.uid for r in rr if r.uid in shrunk}-out
        if not (out or less) or rec.name not in bounds:
            continue
        kept = {s for s, _ in edit_rows(rr, out, arrivals.get(rec.name, ()), resources.get(rec.name, ()), replace)}
        rows = {r.uid: r for r in rr if r.uid is not None and r.uid not in out and r.serial not in kept}
        uids = np.array(sorted(N.u32(u, 0) for u in rows), np.uint32)
        for r in rr:
            if r.uid in out or r.uid in less:
                queue, reach = [r], set()
                while queue:
                    for u in references(queue.pop(), uids):
                        if u not in reach:
                            reach.add(u); queue.append(rows[u])
                needs[r.uid] = reach
        for u, r in rows.items():
            lost[u] = r; home[u].add(rec.name)
    stuck = {}
    if not lost:
        return stuck
    uids = np.array(sorted(N.u32(u, 0) for u in lost), np.uint32); common = None
    for rec, rr in N.read_records(archive, decoder):
        if rec.name in catalog.world:
            continue
        stays = [r for r in rr if r.uid not in gone and rec.name not in home.get(r.uid, ())]
        have = {r.uid for r in stays}
        coming = arrivals.get(rec.name)
        new = N.rows(T.frame([(s, raw) for s, raw, _ in coming])) if coming else []
        wanted = set()
        for r in (*stays, *new, *resources.get(rec.name, ())):
            if r.kind not in NOISE:
                wanted.update(u for u in references(r, uids) if u not in have and rec.name not in home[u])
        if not wanted:
            continue
        if rec.name in bounds:
            queue, add = list(wanted), {}
            while queue:
                u = queue.pop()
                if u not in add:
                    add[u] = lost[u]; queue.extend(references(lost[u], uids))
                    for r in catalog.closure(lost[u], rec.name):        # (what it names may not be in reach here)
                        add.setdefault(r.uid, r); queue.extend(references(r, uids))
            resources[rec.name].extend(add.values())
        else:
            if common is None:
                common = {r.uid for path in shared if path.name.lower() == 'datapc.forge'
                          for _, x in N.read_records(path, decoder) for r in x}
            wanted -= common
            for uid, reach in needs.items():
                if reach & wanted:
                    stuck.setdefault(uid, rec.name)
    return stuck


def stuck_alone(catalog, allowed, shared=()):
    """{uid: the mission record that counts on a resource only this object brings into its cell}, each object taken as
    the only one to leave (rescue, for all of them at once)."""
    import ac1_groups as G
    archive, decoder, bounds = catalog.archive, catalog.decoder, catalog.bounds
    wanted = {}
    for rec, rr in N.read_records(archive, decoder):
        if rec.name in bounds or rec.name in catalog.world:
            continue
        have = {r.uid for r in rr}
        for r in rr:
            if r.kind not in NOISE:
                for u in references(r, catalog.uids):
                    if u not in have:
                        wanted.setdefault(u, rec.name)
    for path in shared:
        if path.name.lower() == 'datapc.forge':
            for _, rr in N.read_records(path, decoder):
                for r in rr:
                    wanted.pop(r.uid, None)
    out = {}
    for rec, rr in N.read_records(archive, decoder):
        here = {r.uid for r in rr if r.uid in wanted}
        if rec.name not in bounds or not here:
            continue
        grid = next(r for r in rr if r.kind == N.H('GridCellDataBlock'))
        listed = set(N.cell_objects(grid))
        rows = [r for r in rr if r is not grid]
        members = {m.uid: m for r in rr for m in G.members(r)}
        uids = np.array(sorted(r.serial for r in rows), np.uint32)
        users = defaultdict(set)                    # resource -> who asks for it (a group's objects on their own)
        for r in rows:
            for u in references(r, uids):
                users[u].add(r.uid)
        for m in members.values():
            for u in references(m, uids):
                users[u].discard(m.group); users[u].add(m.uid)
        for u in here:
            owners, queue, seen = set(), [u], set()
            while queue:
                x = queue.pop()
                for w in users.get(x, ()):
                    if w in listed or w in members:
                        owners.add(w)
                    elif w not in seen:
                        seen.add(w); queue.append(w)
            if u not in listed and len(owners) == 1 and owners <= allowed:
                out.setdefault(owners.pop(), wanted[u])
    return out


def edit_rows(rr, remove=(), add=(), resources=(), replace=None):
    """[(serial, raw)] of a cell record without the `remove` UIDs, with `replace` {uid: (serial, raw)}, `add`
    [(serial, raw, uid)] listed in UID order, and the resource rows it does not hold yet at the end."""
    import ac1_topology as T
    grids = [r for r in rr if r.kind == N.H('GridCellDataBlock')]
    N.need(len(grids) == 1, 'Unknown cell grid layout')
    grid = grids[0]; listed = set(N.cell_objects(grid)); replace = replace or {}
    key = lambda uid: N.u32(uid, 0)
    parts = []                                      # ((serial, raw), UID when listed, is the grid row)
    for r in rr:
        if r.uid is not None and r.uid in remove:
            continue
        if r is grid:
            sr = T.grid_row(grid, set(remove), [u for _, _, u in add])
        else:
            sr = replace.get(r.uid, (r.serial, r.raw))
        parts.append((sr, r.uid if r.uid in listed else None, r is grid))
    for serial, raw, uid in sorted(add, key=lambda x: key(x[2])):
        at = next((i for i, (_, u, _) in enumerate(parts) if u is not None and key(u) > key(uid)), None)
        if at is None:
            at = max(i for i, (_, u, g) in enumerate(parts) if u is not None or g)+1
        parts.insert(at, ((serial, raw), uid, False))
    out = [sr for sr, _, _ in parts]
    have = {s for s, _ in out}
    for r in resources:
        if r.serial not in have:
            have.add(r.serial); out.append((r.serial, r.raw))
    # In the order the game asks for them; what nothing asks for any more (a removed object's resources) goes.
    rank, fixed = None, False
    stock = [r.serial for r in rr]
    if [r.serial for r in load_order(rr)] != stock:
        rank = {N.U32.pack(x): i for i, x in enumerate(stock)}
        if [r.serial for r in load_order(rr, rank)] != stock:
            N.need({r.serial for r in load_order(rr, rank)} == set(stock), 'Unknown cell row order')
            fixed = True
    rows = N.rows(T.frame(out))
    done = load_order(rows, rank)
    if fixed:
        # (1 cell in 100: its order isn't quite the queue's. Its own rows keep theirs, the new ones go where they fall.)
        old = {x: i for i, x in enumerate(stock)}
        line = sorted((r for r in done if r.serial in old), key=lambda r: old[r.serial])
        for before, r in zip(done, done[1:]):
            if r.serial not in old:
                line.insert(line.index(before)+1, r)
        done = line
    kept = {r.serial for r in done}
    wanted = {N.u32(u, 0) for u in N.cell_objects(next(r for r in rows if r.kind == N.H('GridCellDataBlock')))}
    N.need(wanted & {r.serial for r in rows} <= kept, 'A listed row was lost')
    return [(r.serial, r.raw) for r in done]
