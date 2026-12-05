"""tools/climb_census.py: every climb system (GuidanceSystem) of a map archive, by the name of the entity holding it.

Used by studio/engine/plan.py to check a build's climb data as the engine reads it (ac3editor.climb.check / read).
Names are mapdata's: an Entity / EntityGroup by its own name, a group member as "<group>/<index in Entities>".
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from ac3editor import mapdata  # noqa: E402


def _systems_of(S, ent):
    for c in ent.fields.get("Components", []):
        g = mapdata._obj(c)
        if g is not None and S.name_of(g.type_hash) == "GuidanceSystem" and "GuidanceObjects" in g.fields:
            yield g.fields


def systems(archive):
    """-> (entity name, GuidanceSystem fields) for each climb system of every Entity / EntityGroup (and its group
    members) in `archive`, empty systems included."""
    S = mapdata.schema()
    C = mapdata.Codec(S)
    for _rec, name, t, body, _layer in mapdata.iter_objects_ex(archive):
        if len(body) < 6 or t not in S.types_by_hash or S.name_of(t) not in ("Entity", "EntityGroup"):
            continue
        try:
            o = C.decode(body).obj
        except Exception:  # noqa: BLE001 - undecodable (spawn points' hand-written serializers): no climb data read
            continue
        for f in _systems_of(S, o):
            yield name, f
        for i, r in enumerate(o.fields.get("Entities", [])):
            inner = mapdata._obj(r)
            if inner is not None:
                for f in _systems_of(S, inner):
                    yield f"{name}/{i}", f
