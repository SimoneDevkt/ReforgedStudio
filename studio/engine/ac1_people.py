"""An AC1 map's people, read only, for the viewport (the people view's answer: ac2editor/npcview.py's format).

AC1 has no object schema the Studio can read (ac1_reflection: the exe's property tables aren't in serialization
order), so its objects aren't decoded. Its people come from "NPC traps": entities named NPCTrap_<culture>_<what>_<n>
(Damascus: 164 JarCarrier_Small, 84 CrateCarrier, 65 TroubleMaker, 62 Damas_Military_StationarySoldier_Easy, 52
Archer_Patrol, 30 Harasser, 15 BlockingSoldiers, 11 Patrollers, 10 Guard_Alone, 6 GuardPost_Large, GuardCircle,
Vigilante, Scholar...; their components GoGuardPatrolData, GoObjectCarrierData, GoGamePlayData...). Each is shown
where its entity stands, turned as it is, its kind and who it is read from its name. How many come, their paths and
the civilian areas aren't read yet.
"""

import json
import math
import os
import re
import time
import zlib

import numpy as np

import ac1_native

VERSION = 1
T_ENTITY = zlib.crc32(b"Entity")
KINDS = (                                       # (a word of the trap's name -> the people view's kind, who they are)
    ("GuardCircle", "other", "guards"), ("BlockingSoldiers", "blocking", "guards"), ("Patrol", "patrol", "guards"),
    ("StationarySoldier", "post", "guards"), ("GuardPost", "post", "guards"), ("Guard", "post", "guards"),
    ("Archer", "post", "guards"), ("Military", "post", "guards"),
    ("Vigilante", "vigilantes", "factions"), ("TroubleMaker", "harassers", "factions"), ("Harasser", "harassers", "factions"),
    ("Beggar", "harassers", "factions"), ("Carrier", "life", "civilians"), ("Scholar", "life", "civilians"),
)


def _what(name):
    """NPCTrap_Muslim_Damas_Military_StationarySoldier_Easy_068 -> ("post", "guards", "Military StationarySoldier Easy")."""
    core = re.sub(r"_\d+$", "", name)
    core = re.sub(r"^NPCTrap_", "", core)
    label = " ".join(w for w in core.split("_") if w not in ("Muslim", "Christian", "Damas", "Acre", "Jerus", "Jerusalem"))
    for word, kind, side in KINDS:
        if word in core:
            return kind, side, label
    return "other", "civilians", label


def read(path, log=print):
    t0 = time.time()
    groups = []
    for _rec, rows in ac1_native.read_records(path):
        for row in rows:
            if row.kind != T_ENTITY or not (row.name or "").startswith("NPCTrap_"):
                continue
            try:
                m = ac1_native.matrix(row.body)
            except Exception:  # noqa: BLE001
                continue
            kind, side, label = _what(row.name)
            at = [round(float(v), 2) for v in m[3, :3]]
            facing = round(math.degrees(math.atan2(-float(m[1, 0]), float(m[1, 1]))), 1)
            groups.append(dict(name=row.name, logic=label, kind=kind, at=at, facing=facing, count=1,
                               people={label: 1}, places=[at], side=side))
    log(f"people of {os.path.basename(path)}: {len(groups)} NPC traps ({time.time() - t0:.0f} s)")
    return dict(version=VERSION, groups=groups, areas=[])


def cached(path, log=print):
    from ac3editor.mapdata import CACHE
    st = os.stat(path)
    cp = os.path.join(CACHE, f"{os.path.basename(path)}_{st.st_size}_{int(st.st_mtime)}_ac1people_v{VERSION}.json")
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as fh:
            return json.load(fh)
    out = read(path, log=log)
    os.makedirs(CACHE, exist_ok=True)
    with open(cp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(cp + ".tmp", cp)
    return out


if __name__ == "__main__":
    import sys
    from collections import Counter
    r = read(sys.argv[1])
    print(Counter((g["kind"], g["side"]) for g in r["groups"]).most_common())
    print(r["groups"][:2], np)
