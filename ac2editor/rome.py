"""Characters only Rome's archive has (DataPC_ACR_Rome.forge), for new Brotherhood maps: the captain (CR_E_Leader),
Rome's own Seeker (CR_E_Seeker), the Pope's guard (CR_E_SwissGuard), the crossbowman, the cardinals (CR_Vt_Cardinal)...

The VR room, the maps' base, names some of them (its posts' alternatives, its survival ambushes, the DynamicReference-
FastLoadData of some cells) but hasn't their records. They are copied from Rome as the room's are (crowds.
copy_character_resources: the record and every record it names that the map hasn't), with two differences:

  - a record the room has too is the room's: Rome's characters' looks ("CR_E_Elite_Visual"...) are stripped there:
    their meshes name materials and textures (CR_E_Guards_Cloth, cr_e_guards_DiffuseMap...) that only Rome's world
    record (ACR_Rome) holds, for all of Rome's characters at once. A map that hasn't that world shows them violet (the
    game's "no texture"). The room's own copies hold their materials and textures themselves.
  - what a record of Rome's only names in Rome's world - the crossbowman's look its materials and textures, the
    characters' EntityBuilders (CR_E_Leader: 244 bytes) the tables they are built from (AI type, inventory, voice,
    family colours, eyes, animation sets...) - goes to the map's HOME cell, always there as Rome's world is there
    (Donor.whole gathers it, following the decoded references; copy puts it in, once). Put in each record instead
    (the first way tried), the same ~2800 objects were in four records: two of the four kinds of soldier never came.

Rome's archive is almost a gigabyte: it is read by its index, each record only when it is wanted (Donor).
"""

import struct

from . import crowds as C, newmap as N
from ac3editor import duplicate
from forge import Forge, ENTRY_SIZE, META_SIZE, PAYLOAD_HEADER_SIZE

WORLD = "ACR_Rome"
LOOKS = {N.ac2data._h(n) for n in ("Material", "TextureSet", "TextureMap")}
# (Rome's world's tables of how its people behave - AI type, archetype, inventory, voices... - are needed: left out
# (sixth try), the guards came as civilians, attacked as one and fled.)


class _File:
    """A record of an archive read when it is wanted (forge_write.StoredFile's fields); `fix`: its payload changed
    once read."""

    def __init__(self, fh, entry, meta, offset, size, fix=None):
        self.entry, self.meta, self._fh, self._at, self._size, self._fix = entry, meta, fh, offset, size, fix
        self._header = self._payload = None

    def _read(self):
        self._fh.seek(self._at)
        self._header = self._fh.read(PAYLOAD_HEADER_SIZE)
        self._payload = self._fh.read(self._size)
        if self._fix is not None:
            self._payload = self._fix(self._payload)

    @property
    def header(self):
        if self._header is None:
            self._read()
        return self._header

    @property
    def payload(self):
        if self._payload is None:
            self._read()
        return self._payload


class Donor:
    """Rome's archive, its records by index (`files`, like forge_write.ArchiveImage's), read lazily. A context."""

    def __init__(self, path=None):
        self.path = path or N._stock(WORLD)
        self.forge = Forge(self.path)
        fh, self.files = self.forge._fh, []
        import forge as F
        at = self.forge.index_offset + F.DESCRIPTOR_OFFSET
        while at not in (0, 0xFFFFFFFFFFFFFFFF):
            fh.seek(at)
            count, entries, nxt, _, metas = struct.unpack_from("<I4xQQI4xQ", fh.read(F.DESCRIPTOR_SIZE))
            fh.seek(entries)
            e = fh.read(count * ENTRY_SIZE)
            fh.seek(metas)
            m = fh.read(count * META_SIZE)
            for i in range(count):
                entry = e[i * ENTRY_SIZE:(i + 1) * ENTRY_SIZE]
                offset, _, size = struct.unpack_from("<QII", entry)
                self.files.append(_File(fh, bytearray(entry), bytearray(m[i * META_SIZE:(i + 1) * META_SIZE]),
                                        offset, size, fix=self.whole))
            at = nxt
        self.keys = {N.templates.record_key(sf): sf for sf in self.files}
        self._world = None
        self.shared, self.named = {}, {}
        self._objects = self._links = None
        self.lookup = True                                  # (whole: other records' objects named -> those records)                    # (whole: Rome's world's objects to HOME, records they name)

    def world_rows(self):
        """The objects of Rome's world record: {id: (bytes, flag, class)}, and its links {record key: kind}."""
        if self._world is None:
            sf = next(sf for sf in self.files if N.templates.record_name(sf) == WORLD)
            sf._fix = None
            links, data, first, _ = C.unpack(bytes(sf.payload))
            rows = C.row_bytes(data, first)
            self._world = ({r[0]: (*rows[r[0]], r[2]) for r in N.templates.raw_objects(data, first)},
                           dict(struct.iter_unpack("<II", links[4:])))
            self._codec = N._Worlds().codec
        return self._world

    def _refs(self, b, kind):
        """The ids an object names: its handles, references and links (decoded); a mesh's or texture's (not
        decodable here), the looks among its every 4 bytes."""
        world, _ = self._world
        if kind not in N.BULK:
            try:
                nlen = struct.unpack_from("<I", b, 8)[0]
                tree = self._codec.decode(bytes(b[12 + nlen:]))
                out = set()

                def take(v):
                    for x in (getattr(v, "id", None), getattr(v, "link", None)):
                        if isinstance(x, (bytes, bytearray)) and len(x) == 4 and any(x):
                            out.add(int.from_bytes(x, "little"))
                duplicate.walk_values(tree.obj, take)
                return out
            except Exception:  # noqa: BLE001
                pass
        objects = self.objects()
        return {i for i in N._ids(b) if i in world and world[i][2] in LOOKS or i in objects and objects[i][1] in LOOKS}

    def objects(self):
        """The objects of Rome's records but its world and cells: {id: (record key, class)} (a look of one character
        may be in another's record: the captain's cape, in CR_E_Borgia_Leader)."""
        if self._objects is None:
            from . import ac2data as D
            self._objects = {}
            for key, sf in self.keys.items():
                name = N.templates.record_name(sf)
                if name in (WORLD, "GlobalMetaFile") or name.endswith("DataBlock"):
                    continue
                self.forge._fh.seek(sf._at + PAYLOAD_HEADER_SIZE)
                d, first = D.decompress_record(self.forge._fh.read(sf._size))
                for r in N.templates.raw_objects(d, first) if d is not None else ():
                    self._objects.setdefault(r[0], (key, r[2]))
        return self._objects

    def links_of(self):
        """How Rome's records link each record they name: {record key: kind}."""
        if self._links is None:
            self._links = {}
            for sf in self.files:
                self.forge._fh.seek(sf._at + PAYLOAD_HEADER_SIZE)
                n = struct.unpack("<I", self.forge._fh.read(4))[0]
                if n <= 100000:
                    self._links.update(struct.iter_unpack("<II", self.forge._fh.read(8 * n)))
        return self._links

    def whole(self, payload):
        """A record of Rome's with what of Rome's world it names put in it - its looks (materials, textures), the
        tables its character is built from (the guards' AI type, inventory, voice, colours...) - as the VR room's
        records have them; and the records those name, linked."""
        try:
            links, data, first, tail = C.unpack(bytes(payload))
        except Exception:  # noqa: BLE001 - not a data record: as it is
            return payload
        world, world_links = self.world_rows()
        rows = C.row_bytes(data, first)
        if not (set(rows) - set(self.shared)):              # (one of the world's own, gathered already)
            return payload
        kinds = {r[0]: r[2] for r in N.templates.raw_objects(data, first)}
        todo = set().union(*(self._refs(b, kinds[i]) for i, (b, _) in rows.items())) if rows else set()
        added, named = {}, set()
        while todo:
            i = todo.pop()
            if i in rows or i in self.shared:
                continue
            if i in world:
                b, flag, kind = world[i]
                self.shared[i] = (b, flag)
                todo |= self._refs(b, kind)
            elif i in world_links:
                self.named[i] = world_links[i]
            elif self.lookup and i in self.objects():      # (in another record of Rome's - the captain's cape, the
                key = self.objects()[i][0]                  #  Seeker's spear moves -: that record; from the asked
                self.named[key] = self.links_of().get(key, 1)   # characters only, not on: that is half of Rome)
        return payload

    def link_kind(self, key):
        """How the records that name `key` link to it (the second number of their links' pairs), or None."""
        for sf in self.files:
            if not N.templates.record_name(sf).endswith("DataBlock"):
                continue
            self.forge._fh.seek(sf._at + PAYLOAD_HEADER_SIZE)
            n = struct.unpack("<I", self.forge._fh.read(4))[0]
            if n > 100000:
                continue
            for i, kind in struct.iter_unpack("<II", self.forge._fh.read(8 * n)):
                if i == key:
                    return kind
        return None

    def close(self):
        self.forge.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _Both:
    """Rome's records and the VR room's: the room's where both have one (`files`, as copy_character_resources reads).
    The room's looks are whole (materials, textures inside) and show the guards' weapons in their sheaths; Rome's, with
    its world's looks in HOME, showed them only drawn (fifth to seventh tries)."""

    def __init__(self, rome, room):
        self.files = list(rome.files) + list(room.files)        # (the later wins)


def copy(image, keys, log=print):
    """Rome's records `keys` (and what they name) into a map, those it hasn't, and what of Rome's world they name into
    its HOME cell -> the keys copied."""
    have = {N.templates.record_key(sf) for sf in image.files}
    want = set(keys) - have
    if not want:
        return set()
    with Donor() as rome:
        missing = want - rome.keys.keys()
        if missing:
            raise ValueError(f"Not in Rome's archive either: {', '.join(f'{k:08X}' for k in sorted(missing))}")
        room = N.forge_write.ArchiveImage.read(N._stock(N.BASE))
        before, both, todo = len(image.files), _Both(rome, room), set(want)
        while todo:                                          # (the world's objects name records: those too)
            C.copy_character_resources(image, both, todo)
            rome.lookup = False
            have = {N.templates.record_key(sf) for sf in image.files}
            todo = {k for k in rome.named if k not in have and k in rome.keys}
        home = next(i for i, sf in enumerate(image.files) if N.templates.record_name(sf) == N.HOME)
        record = C.unpack(bytes(image.files[home].payload))
        there = C.row_bytes(record[1], record[2])
        rows = {i: r for i, r in rome.shared.items() if i not in there}
        if rows:
            links = {i: k for i, k in rome.named.items() if i in have}
            N.forge_write.set_payload(image, home, C.packed(C.add_rows(record, rows, (), links)))
        log(f"from Rome: {len(image.files) - before} records ({', '.join(N.templates.record_name(rome.keys[k]) for k in sorted(want))}), "
            f"{len(rows)} objects of Rome's world in HOME")
    return want
