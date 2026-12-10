"""Reforged Studio's Revelations singleplayer library: the models of Revelations' singleplayer worlds (Masyaf,
Constantinople, Cappadocia, the memory sequences ...) as library assets to place in AC3 maps. Read from the user's own
Revelations install (its root folder: File > Settings), never shipped.

Revelations' singleplayer archives are the same container and object format as its multiplayer ones: ac3editor.mapdata
reads them as it reads an AC3 map, with the object schema of Revelations' own ACRSP.exe (mapdata.use_schema_of) in
place of AC3's. library.py's index and extract run in a child process per archive, which switches the schema
(use_schema) before it reads: meshes, UVs, colour textures, each model's own collision and its climb edges come out as
for an AC3 map's model (measured on Masyaf: 729 meshes, 470 textured materials, 465 collision shapes, 16,903 climb edges
in 8 s). Placed in an AC3 map, a model is built from its triangles like any library model (sceneport.build_scene).

Left out: models only the shared DataPC.forge holds (an entity of a world naming one shows nothing here), skinned and
animated meshes, effects.

    python studio/engine/acrlib.py maps         the install's singleplayer worlds
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ac3editor import games, mapdata  # noqa: E402

EXE = "ACRSP.exe"
WORLD = re.compile(r"^DataPC_(ACFE|LGS|EXO)_(.+)\.forge$")        # the singleplayer worlds (DataPC.forge is shared)
FRIENDLY = {"ACFE_Masyaf": "Masyaf", "ACFE_Constantinople": "Constantinople", "ACFE_Cappadocia": "Cappadocia",
            "ACFE_DenDefence": "Den defense", "ACFE_FinalTemple": "Final temple", "ACFE_PenroseIsland": "Animus island",
            "LGS_C01_Yerebatan": "Yerebatan cistern", "LGS_C02_MaidenTower": "Maiden's tower",
            "LGS_C03_ForumOfOx": "Forum of the Ox", "LGS_C04_Galata": "Galata tower", "LGS_C05_HagiaSophia": "Hagia Sophia",
            "LGS_C07_Prison": "Prison", "EXO_10A_TemplarChas": "Templar chase", "EXO_10B_Classic": "Classic",
            "EXO_11_AchmetChase": "Ahmet chase"}


def root():
    """Revelations' SP install folder, even when multiplayer is absent."""
    try:
        inst = games.profile("ACR", "SP").install()
        if inst.get("found"):
            return inst["mp_dir"]
        # Legacy configurations may store only the multiplayer directory.
        r = games.profile("ACR", "MP").install()["root"]
    except Exception:  # noqa: BLE001 - no profile / config: no Revelations
        return None
    return r if r and all(os.path.isfile(os.path.join(r, n)) for n in (EXE, "DataPC.forge")) else None


def is_acr(archive):
    """Only configured SP worlds, their backups, and Studio's verified SP builds."""
    from pathlib import Path
    from ac3editor.workspace import WORK
    r = root()
    p = Path(archive).resolve()
    if not r or not WORLD.fullmatch(p.name) or p.name.endswith("_dlc.forge"):
        return False
    if p.parent == Path(r).resolve() or p.parent == (Path(WORK) / "originals" / "ACR").resolve():
        return True
    return ((Path(WORK) / "builds" / "ACR" / "SP").resolve() in p.parents and
            (p.parent / "acr-sp-build.json").is_file())


def title(archive):
    m = WORLD.match(os.path.basename(archive))
    key = f"{m.group(1)}_{m.group(2)}" if m else os.path.basename(archive)
    return "Revelations: " + FRIENDLY.get(key, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", m.group(2) if m else key))


def sp_maps():
    """-> [dict(path, title, source, kind="sp")] of the install's singleplayer worlds (read when asked for, as AC3's
    singleplayer maps)."""
    r = root()
    if not r:
        return []
    out = []
    from ac3editor.workspace import WORK
    for n in sorted(os.listdir(r)):
        if WORLD.fullmatch(n) and not n.endswith("_dlc.forge"):
            p = os.path.join(r, n)
            saved = os.path.join(WORK, "originals", "ACR", n)
            if os.path.isfile(saved):
                p = saved
            out.append(dict(path=p, title=title(p), source="Revelations singleplayer (original)", kind="sp"))
    return out


def use_schema():
    """This (child) process decodes with Revelations' singleplayer schema from now on."""
    return mapdata.use_schema_of(os.path.join(root(), EXE))


def main(argv):
    if argv and argv[0] == "maps":
        print("Revelations:", root())
        for m in sp_maps():
            print(f"  {m['title']:34s} {os.path.getsize(m['path']) / 1e6:6.0f} MB  {m['path']}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
