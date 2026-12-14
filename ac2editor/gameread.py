"""The game an archive is from (Brotherhood, Revelations, AC2), for the read-only views (people, missions...): its object schema and codec.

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
    """'ACB', 'ACR', 'AC2' (or None: none of them)."""
    return {"acb_sp": "ACB", "acr_sp": "ACR", "ac2": "AC2"}.get(ac2data.detect_layout(path))


def ac2_exe():
    """The AC2 exe to read its schema from: the configured game's. (A wrapped exe - its real code appended, its PE
    sections tiny - has no descriptors to read: exe_schema_ac2.read_exe says so.)"""
    import os
    from . import ac2install
    exe = os.path.join(ac2install.live_dir("AC2"), "AssassinsCreedIIGame.exe")
    if not os.path.exists(exe):
        raise FileNotFoundError(f"No AC2 exe to read its schema from ({exe})")
    return exe


@functools.lru_cache(maxsize=1)
def ac2_schema():
    """AC2's object schema (ac3codec.exe_schema_ac2), cached as JSON by the exe's size and time."""
    import os
    from ac3codec import exe_schema_ac2, schema as model_json
    from ac3editor.mapdata import CACHE
    exe = ac2_exe()
    st = os.stat(exe)
    path = os.path.join(CACHE, "schema", f"AC2_{st.st_size}_{int(st.st_mtime)}_ac2layout_v1.json")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        model_json.save_json(exe_schema_ac2.read_exe(exe), path + ".tmp")
        os.replace(path + ".tmp", path)
    return model_json.load_json(path)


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


@functools.lru_cache(maxsize=None)
def _ac2():
    from ac3editor import mapdata as M
    schema = ac2_schema()
    return _Worlds(_Canon(M.Codec(schema), N._Worlds().schema.names), schema)


def worlds_for(path):
    """{codec, schema} to read `path` with (read only: an ACR or AC2 tree's fields renamed can't be written back)."""
    game = game_of(path)
    return _acr() if game == "ACR" else _ac2() if game == "AC2" else N._Worlds()
