"""How watchful a new Brotherhood map's guards are: restricted areas; and the clip that holds Ezio's notoriety at its
highest (kills.py puts it in a mission's scene, for as long as the mission runs).

Both made of the VR training room's own pieces (handoff §36):

    restricted area   a copy of GEN_HighSecurityZone_ACR_001 (DataBlock_VRT_Social_Stealth): an entity with an
                      OddZoneComponent and a TriggerComponent whose box (a TriggerZone: kind 3, half sizes 0xB52A1080,
                      centre 0x4530124B, in the entity's frame) sends an OddZoneEvent when Ezio walks in (SubType 0) and
                      out (1), and a WitnessPlayerEvent: guards who see him there take him for a trespasser. Here the
                      box stands on the ground, `size` = width (X), depth (Y), height, turned `facing` degrees.
    notoriety at max  the room's NotorietyClip whose ActionNotoriety forces the meter full (NotorietyType 0xDD688F8F
                      = 1: full, 0: empty; 0xAA538F83 forced - AC2's ActionNotoriety::Execute); it holds while its
                      clip lasts.

A project's restricted areas are in "guards" ({"kind": "zone", "at", "facing", "size"}).
"""

import math
import struct

from . import crowds as C, newmap as N, races as R

ZONE = ("DataBlock_VRT_Social_Stealth", "GEN_HighSecurityZone_ACR_001")
HALF, CENTRE = "0xB52A1080", "0x4530124B"
NOTORIETY = (N.HOME, "Scene_VR_General_Scenes", "NotorietyClip", 1)      # (the one forcing the meter full)
PREFIX = "Studio_Alert"
MIN_SIZE, MAX_SIZE = 2.0, 300.0


def settings(zones):
    """Validate: restricted areas [{at: [x, y, z], facing, size: [width, depth, height]}]."""
    out = []
    for n, edit in enumerate(zones, 1):
        try:
            at = [float(v) for v in edit["at"]]
            facing = float(edit.get("facing", 0))
            size = [float(v) for v in edit.get("size", (20, 20, 8))]
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"Restricted area {n} needs a place.") from exc
        if len(at) != 3 or len(size) != 3 or not all(math.isfinite(v) for v in at + size + [facing]):
            raise ValueError(f"Restricted area {n}: a place or size isn't numbers.")
        if not all(MIN_SIZE <= v <= MAX_SIZE for v in size):
            raise ValueError(f"Restricted area {n}: its sides must be from {MIN_SIZE:g} to {MAX_SIZE:g} m.")
        out.append(dict(at=at, facing=facing, size=size))
    return out


def _zone(tree, size):
    """The trigger's box: `size` (width, depth, height), standing on the entity's point."""
    for c in tree.obj.fields["Components"]:
        c = R.obj(c)
        if "Settings" not in c.fields:
            continue
        for z in R.obj(c.fields["Settings"]).fields["ZoneList"]:
            z = R.obj(z)
            w = struct.unpack("<f", z.fields[HALF][12:16])[0]
            z.fields[HALF] = struct.pack("<4f", size[0] / 2, size[1] / 2, size[2] / 2, w)
            z.fields[CENTRE] = struct.pack("<4f", 0, 0, size[2] / 2, 0)


def apply(image, base, zones, taken, log=print):
    """Add restricted areas to a new map (settings' output), an earlier build's taken out."""
    if not zones:
        return 0
    clear(image)
    cp = R.Copier(image, base, taken)
    block, name = ZONE
    _, _, _, rows, _ = cp.stock.block(block)
    for n, edit in enumerate(zones, 1):
        cp.needs(block, rows[name][0])
        tree = cp.mine(cp.stock.tree(block, name))
        cp.place(tree, edit["at"], edit["facing"])
        _zone(tree, edit["size"])
        cp.add(tree, f"{PREFIX}_Zone_{n}")
    cp.commit(log, f"restricted areas: {len(zones)}")
    return len(zones)


def clear(image):
    """The restricted areas of an earlier build taken out."""
    i = R._home(image)
    record = C.unpack(bytes(image.files[i].payload))
    gone = {r[0] for r in N.templates.raw_objects(record[1], record[2]) if (r[1] or "").startswith(PREFIX)}
    if gone:
        N.forge_write.set_payload(image, i, C.packed(C.drop_rows(record, gone)))


def verify(path, zones):
    """Read back: every area there with its box -> a line for the report."""
    image = N.forge_write.ArchiveImage.read(path)
    record = C.unpack(bytes(image.files[R._home(image)].payload))
    rows = {r[1]: r for r in N.templates.raw_objects(record[1], record[2])}
    codec = N._Worlds().codec
    for n, edit in enumerate(zones, 1):
        row = rows.get(f"{PREFIX}_Zone_{n}")
        if row is None:
            raise ValueError(f"Restricted area {n} does not read back.")
        tree = codec.decode(C.body(record[1], row))
        boxes = [struct.unpack("<3f", R.obj(z).fields[HALF][:12]) for c in tree.obj.fields["Components"]
                 for c in [R.obj(c)] if "Settings" in c.fields for z in R.obj(c.fields["Settings"]).fields["ZoneList"]]
        if not boxes or any(abs(b - s / 2) > 1e-3 for b, s in zip(boxes[0], edit["size"])):
            raise ValueError(f"Restricted area {n}: its size does not read back.")
    return f"restricted areas: {len(zones)}"
