"""Brotherhood's phrases by id (UIString 0xE24F9AA8): LocalizationPackage_<language> in DataPC.forge.

The record, once decompressed, holds after the hash B58983D2 and 4 bytes of length, all big-endian:
u16 a, u16 n pairs, n x (u16 x, u16 y), u16 groups, groups x (u32 first id, u32 data, u32 table). A table: u16 count,
u16 end of the first phrase, count x (u16 id - first, u16 end); the phrases one after the other from `data`. A phrase
is symbols: a byte < a is one; 255, the u16 after; otherwise (b << 8 | next) - ((a & 255) * 256 - a). Symbol t is pair
t + 1: y 0, the letter x; else symbol y then symbol x (handoff §23).
"""

import os
import pickle
import struct

from . import ac2data as D
from forge import Forge

HASH = bytes.fromhex("b58983d2")


def decode(data):
    """{id: phrase} of a decompressed LocalizationPackage record."""
    b = data[data.index(HASH) + 8:]
    u = lambda o: struct.unpack_from(">H", b, o)[0]  # noqa: E731
    a, n = u(0), u(2)
    pairs = [(u(4 + 4 * k), u(6 + 4 * k)) for k in range(n)]
    memo = {}

    def sym(k):
        if k not in memo:
            x, y = pairs[k]
            memo[k] = chr(x) if y == 0 else sym(y) + sym(x)
        return memo[k]

    o = 4 + n * 4
    groups = u(o)
    o += 2
    out = {}
    for q in range(groups):
        first, dat, tab = struct.unpack_from(">3I", b, o + 12 * q)
        count = u(tab)
        ids, ends = [first], [u(tab + 2)]
        for k in range(count):
            if tab + 8 + 4 * k > len(b):
                break
            ids.append(first + u(tab + 4 + 4 * k))
            ends.append(u(tab + 6 + 4 * k))
        start = 0
        for i, end in zip(ids, ends):
            p, s, chunk = 0, [], b[dat + start:dat + end]
            start = end
            try:
                while p < len(chunk):
                    t = chunk[p]
                    p += 1
                    if t >= a:
                        if t == 255:
                            t = chunk[p] << 8 | chunk[p + 1]
                            p += 2
                        else:
                            t = (t << 8 | chunk[p]) - ((a & 255) * 256 - a)
                            p += 1
                    s.append(sym(t + 1))
            except (IndexError, RecursionError):
                s.append("<?>")
            out.setdefault(i, "".join(s))
    return out


def phrases(archive, language="English", cache=None):
    """{id: phrase} of a language in a DataPC.forge (cached in `cache`, a folder, when given)."""
    st = os.stat(archive)
    cpath = cache and os.path.join(cache, f"loc_{language}_{st.st_size}_{int(st.st_mtime)}.pkl")
    if cpath and os.path.exists(cpath):
        with open(cpath, "rb") as f:
            return pickle.load(f)
    with Forge(archive) as f:
        rec = next((r for r in f.records if r.name == f"LocalizationPackage_{language}"), None)
        if rec is None:
            raise KeyError(f"no {language} phrases in {os.path.basename(archive)}")
        data, _ = D.decompress_record(f.read(rec))
    out = decode(bytes(data))
    if cpath:
        os.makedirs(cache, exist_ok=True)
        with open(cpath, "wb") as f:
            pickle.dump(out, f)
    return out
