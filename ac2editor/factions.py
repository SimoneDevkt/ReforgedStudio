"""Courtesans, thieves, mercenaries, harassers, heralds and officials for new Brotherhood maps, made of the VR training
room's own groups (the maps' base) - as the guards (guards.py), to be tried in the game.

    courtesans  Coord_Courtesans_Rome_001       GcLGroupManipulation, 4 CR_G_Courtisan_f_A (hired: they follow Ezio)
    thieves     Coord_Thieves_Rome_002          GcLGroupManipulation, 4 CR_G_Thief_m_A
    mercenaries Coord_Mercenary_Rome_002        GcLGroupManipulation, 4 CR_G_Mercenary_A
    harassers   GEN_3_Harassers_019             GcLHarassers, 3 CR_G_Harasser (minstrels and beggars after Ezio)
    herald      Coord_Herald_001                GcLOrator, CR_G_Herald (Ezio's notoriety, against money)
    official    Coord_Notoriety_Official_001    GcLWander, CR_G_Ufficiali (off in the room: put on here)
    horse       VRT_Nav_Horse_HorseSpawner_001  GcLHorse, CR_Horse (a horse to ride)

The three groups for hire come by the room's own "Spawn" strategy (SpawnStrategyParams, 0xF9CF9074 = 3: at once, at
their places by the owner) and are kept so; the others by Blob, which needs the civilians' regions, and take the
guards' Sphere instead (guards._sphere: within 50 m of Ezio). Each character is got ready with a cell's
DynamicReferenceFastLoadData copied into HOME, as the guards' (the official has none in the room).
"""

import math

from . import crowds as C, guards as Gd, newmap as N, races as R

KINDS = {   # name: (block, entity, character, his DynamicReferenceFastLoadData or None)
    "courtesans": ("DataBlock_VRT_Social_Factions", "Coord_Courtesans_Rome_001", 0xDED106C2, ("Cell00178_DataBlock", 0xBC8BB31F)),
    "thieves": ("DataBlock_VRT_Social_Factions", "Coord_Thieves_Rome_002", 0xDED1055C, ("Cell00178_DataBlock", 0xBC8BB317)),
    "mercenaries": ("DataBlock_VRT_Social_Factions", "Coord_Mercenary_Rome_002", 0xDED105B5, ("Cell00178_DataBlock", 0xBC8BB327)),
    "harassers": ("DataBlock_VRT_Social_Distractions", "GEN_3_Harassers_019", 0x39ED6E51, ("Cell00186_DataBlock", 0xBC8BB332)),
    "herald": ("DataBlock_VRT_Social_Notoriety_Heralds", "Coord_Herald_001", 0x758FF837, ("Cell00077_DataBlock", 0xBC8BB2DA)),
    "official": ("DataBlock_VRT_Social_Notoriety_Officials", "Coord_Notoriety_Official_001", 0x895B855E, None),
    "horse": ("DataBlock_VRC_Combat_Assassinate_Body", "VRT_Nav_Horse_HorseSpawner_001", 0xA6D5AF00,
              ("Cell00074_DataBlock", 0xBC8BB2D8)),             # GcLHorse, Sphere already: a horse Ezio can ride
}
BLOB = "BlobStrategyParams"
PREFIX = "Studio_People"


def settings(spec):
    """Validate: [{kind: one of KINDS, at: [x, y, z], facing}]."""
    out = []
    for n, edit in enumerate(spec, 1):
        kind = edit.get("kind")
        if kind not in KINDS:
            raise ValueError(f"People {n}: one of {', '.join(KINDS)}.")
        try:
            at = [float(v) for v in edit["at"]]
            facing = float(edit.get("facing", 0))
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"People {n} need a place.") from exc
        if len(at) != 3 or not all(math.isfinite(v) for v in at + [facing]):
            raise ValueError(f"People {n}: a point isn't three numbers.")
        out.append(dict(kind=kind, at=at, facing=facing))
    return out


def _specs(cp, tree):
    return [o for o in R.objects(tree.obj) if cp.schema.name_of(o.type_hash) == "SpawningSpecification"]


def apply(image, base, spec, taken, log=print):
    """Add the groups to a new map (settings' list), those of an earlier build taken out."""
    edits = settings(spec)
    if not edits:
        return 0
    clear(image)
    cp = R.Copier(image, base, taken)
    for n, edit in enumerate(edits, 1):
        block, name, character, _ = KINDS[edit["kind"]]
        tree = cp.stock.tree(block, name)
        cp.needs(block, C.uid(tree.obj))
        R.coordinator_of(tree)[0].fields["Active"] = b"\1"
        for s in _specs(cp, tree):
            strategy = R.obj(s.fields.get(Gd.STRATEGY))
            if strategy is not None and cp.schema.name_of(strategy.type_hash) == BLOB:
                Gd._sphere(cp, s)
            for npc in s.fields.get(Gd.NPCS, []):                   # (their own data layers are the room's)
                layers = R.obj(R.obj(npc).fields.get("0xB94D8856"))
                if hasattr(layers, "fields"):
                    layers.fields["LayerActions"] = []
        cp.mine(tree)
        cp.place(tree, edit["at"], edit["facing"])
        cp.add(tree, f"{PREFIX}_{edit['kind']}_{n}")
    for kind in dict.fromkeys(e["kind"] for e in edits):
        block, name, character, ready = KINDS[kind]
        links = cp.stock.block(block)[0]
        if ready is not None:
            cell, i = ready
            clinks, data, _, _, rows = cp.stock.block(cell)
            r = cp.codec.decode(C.body(data, rows[i]))
            r.obj.fields["DataLayerFilter"].fields["LayerActions"] = []
            r.obj.id = cp.fresh()
            cp.add(r, f"{PREFIX}Ready_{kind}", kind=N.FASTLOAD)
            links = {**links, **clinks}
        if character in links:
            cp.outside.add((character, links[character]))
    cp.commit(log, f"people: {len(edits)} groups ({', '.join(e['kind'] for e in edits)})")
    return len(edits)


def clear(image):
    """The groups of an earlier build taken out."""
    i = R._home(image)
    record = C.unpack(bytes(image.files[i].payload))
    gone = {r[0] for r in N.templates.raw_objects(record[1], record[2]) if (r[1] or "").startswith(PREFIX)}
    if gone:
        N.forge_write.set_payload(image, i, C.packed(C.drop_rows(record, gone)))


def verify(path, spec):
    """Read back from a built map -> a line for the report."""
    edits = settings(spec)
    image = N.forge_write.ArchiveImage.read(path)
    record = C.unpack(bytes(image.files[R._home(image)].payload))
    names = {r[1] for r in N.templates.raw_objects(record[1], record[2])}
    want = {f"{PREFIX}_{e['kind']}_{n}" for n, e in enumerate(edits, 1)}
    if not want <= names:
        raise ValueError(f"People do not read back: {sorted(want - names)}")
    have = {N.templates.record_key(sf) for sf in image.files}
    missing = sorted(k for k in {e["kind"] for e in edits} if KINDS[k][2] not in have)
    if missing:
        raise ValueError(f"Characters missing from the map: {missing}")
    return f"people: {len(edits)} groups"
