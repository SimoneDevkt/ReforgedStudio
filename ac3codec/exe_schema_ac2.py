"""Assassin's Creed II's object schema read out of its exe (AssassinsCreedIIGame.exe), as exe_schema.py reads AC3's
and Brotherhood's: the same neutral model (exe_schema's module doc), from AC2's own descriptor layout.

AC2's descriptors (3,224 in the unwrapped exe; a wrapped one - its real code appended, the PE's sections tiny - has
none to read) are AC1's kind, not AC3's. From the word holding the class's name (p):
    p-32 property table (VA)   p-28 number of properties   p-24 enum table (VA)   p-20 number of enums
    p+0 name (VA)   p+4 base type hash   p+8 type hash (crc32 of the name)   p+12 instance size   p+16 type flags
    p+52 0x7FFF7FFF
The property table is AC3's: 32-byte records {flags, name hash, object hash, type word, position, getter, setter, 0};
their serialization order comes from the .data pointers to them, as in AC3 (exe_schema.serial_order). An enum
entry is 16 bytes {values (VA), count, enum hash, name (VA)} (AC3's: 10), its values 12 bytes each {name (VA),
i32 value, u32 name hash}.
"""

import struct
import zlib

from . import exe_schema as E

NAME_AT_MARKER = 52              # the marker's offset from the name's word
ENUM_ENTRY, ENUM_VALUE = 16, 12


class Descriptor(E.Descriptor):
    def __init__(self, pe, p):                       # (not E.Descriptor's: AC2's words)
        b = pe.data
        name_va, base, h, size, flags = struct.unpack_from("<5I", b, p)
        table, count, enums, enum_count = struct.unpack_from("<4I", b, p - 32)
        self.off, self.va = p - 32, pe.va(p - 32)   # (the descriptor's first word: its property table's pointer)
        self.table, self.enum_table = table, enums
        self.base, self.type_hash, self.size, self.flags = base, h, size, flags
        self.count, self.enum_count = count, enum_count
        self.name = pe.cstring(name_va)
        self.records, self.order, self.enum_hashes = [], None, []


def find_descriptors(pe):
    raw, size = pe.section(".data")
    b, out, k = pe.data, [], pe.data.find(E.MARKER, raw)
    while 0 <= k < raw + size:
        p = k - NAME_AT_MARKER
        if p % 4 == 0 and p >= raw + 32:
            name_va, _base, h = struct.unpack_from("<3I", b, p)
            name = pe.cstring(name_va) if pe.off(name_va) is not None else None
            if name and zlib.crc32(name.encode("latin-1")) == h:
                table, count = struct.unpack_from("<2I", b, p - 32)
                if count < 4096 and (not count or pe.off(table) is not None):
                    out.append(Descriptor(pe, p))
        k = b.find(E.MARKER, k + 1)
    return out


def read_enum(pe, off):
    """-> (enum hash, [(value, name hash)]) of the 16-byte entry at `off`, or None."""
    if off + ENUM_ENTRY > len(pe.data):
        return None
    values, count, h, _name = struct.unpack_from("<4I", pe.data, off)
    vo = pe.off(values) if values else None
    if vo is None or not 0 < count < 4096 or vo + ENUM_VALUE * count > len(pe.data):
        return None
    return h, [struct.unpack_from("<iI", pe.data, vo + ENUM_VALUE * i + 4) for i in range(count)]


def find_enum(pe, h, region):
    """A global enum's entry, by its hash (the word after the values pointer and count) -> its values or None."""
    raw, size = region
    key = struct.pack("<I", h)
    k = pe.data.find(key, raw)
    while 0 <= k < raw + size:
        r = read_enum(pe, k - 8) if (k - 8) % 4 == 0 else None
        if r and r[0] == h:
            return r[1]
        k = pe.data.find(key, k + 1)
    return None


def read_exe(path, extra_names=(), report=None):
    """-> AC2's schema model (exe_schema.read_exe's, from AC2's descriptor layout)."""
    with open(path, "rb") as fh:
        pe = E.PE(fh.read())
    descs = find_descriptors(pe)
    if not descs:
        raise ValueError(f"{path}: no AC2 class descriptors (a wrapped exe? use the game's unwrapped one)")
    for d in descs:
        E.read_records(pe, d)
    recs = {va for d in descs for va, _p in d.records} | {d.va for d in descs}
    refs = E.pointer_index(pe, recs)
    for d in descs:
        E.serial_order(d, refs)
    types = {}
    for d in descs:
        if d.type_hash in types:
            continue                                 # (a second descriptor for the same class: the first kept)
        types[d.type_hash] = {"name": d.name, "base": d.base, "flags": d.flags,
                              "props": [list(p) for _va, p in d.records]}
        if d.flags & E.DYNAMIC:
            types[d.type_hash]["dynamic"] = True
    enums = {}
    for d in descs:
        o = pe.off(d.enum_table) if d.enum_table else None
        for i in range(d.enum_count if o is not None and d.enum_count < 256 else 0):
            r = read_enum(pe, o + ENUM_ENTRY * i)
            if r:
                enums.setdefault(r[0], {"raw": r[1]})
                d.enum_hashes.append(r[0])
    missing = []
    region = pe.section(".data")
    for h in sorted(E.enum_refs(types, E.enum_kind(types, set(enums))) - set(enums)):
        vals = find_enum(pe, h, region)
        if vals is None:
            missing.append(h)
        else:
            enums[h] = {"raw": vals}
    model = {"types": types, "enums": enums, "names": {}}
    E.resolve_names(model, descs, E.exe_strings(pe.data) | set(extra_names))
    if report is not None:
        from collections import Counter
        report.update({"descriptors": len(descs), "order": dict(Counter(d.order for d in descs)),
                       "enums": len(enums), "enums_not_found": len(missing), "names": len(model["names"])})
    return model
