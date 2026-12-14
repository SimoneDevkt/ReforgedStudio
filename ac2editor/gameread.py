"""The game an archive is from, for the read-only views (people, missions...): its object schema and codec.

The views were written for Brotherhood (ac2editor.npcview, missionview: N._Worlds(), ACBSP.exe's schema). Revelations'
objects are the same classes, written the same way, but its exe names other fields: the same field is "Coordinator" in
one and 0x936281BD in the other, 0x6FE4800B in one and "Selector" in the other (each schema names the fields its exe's
strings and the Studio's code give it). So Revelations' trees are read with its own schema and their fields renamed as
Brotherhood's schema names them (by their hash) - the views work on them unchanged. Class names are the same hashes.
"""

import functools
import zlib

from . import ac2data, newmap as N


def game_of(path):
    """'ACB', 'ACR' (or None: neither)."""
    return {"acb_sp": "ACB", "acr_sp": "ACR"}.get(ac2data.detect_layout(path))


class _Canon:
    """A codec whose trees have Brotherhood's field names."""

    def __init__(self, codec, names):
        self.codec, self.names = codec, names

    def _key(self, k):
        h = int(k, 16) if k.startswith("0x") else zlib.crc32(k.encode("latin-1"))
        return self.names.get(h) or f"0x{h:08X}"

    def _rename(self, o, seen):
        if id(o) in seen:
            return
        seen.add(id(o))
        o.fields = {self._key(k): v for k, v in o.fields.items()}
        for v in o.fields.values():
            for x in (v if isinstance(v, list) else [v]):
                y = x if hasattr(x, "fields") else getattr(x, "obj", None)
                if y is not None and hasattr(y, "fields"):
                    self._rename(y, seen)

    def decode(self, body):
        tree = self.codec.decode(body)
        self._rename(tree.obj, set())
        return tree


class _Worlds:
    def __init__(self, codec, schema):
        self.codec, self.schema = codec, schema


@functools.lru_cache(maxsize=None)
def _acr():
    from . import acr
    acb = N._Worlds().schema
    return _Worlds(_Canon(acr.codec(), acb.names), acr.schema())


def worlds_for(path):
    """{codec, schema} to read `path` with (read only: an ACR tree's fields renamed can't be written back)."""
    return _acr() if game_of(path) == "ACR" else N._Worlds()
