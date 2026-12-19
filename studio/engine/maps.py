"""The maps Reforged Studio offers: the release's map archives, maps saved by tools/add_map.py, AC3's own seven.

The same list as the Blender panel's (ac3editor.blender_ui._known_maps, which imports bpy and so can't be used here).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO = os.path.dirname(HERE)
REPO = os.path.dirname(STUDIO)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from ac3editor.workspace import WORK  # noqa: E402  (the workspace: builds, caches)
from ac3editor import games, mapdata  # noqa: E402

FRIENDLY = {"ACFE_Souk": "Souk", "ACFE_Constantinople": "Galata", "ACFE_Antioch": "Antioch",
            "ACFE_Jerusalem": "Jerusalem", "ACFE_Dyers": "Dyers", "ACFE_Imperial": "Imperial", "ACFE_Juderia": "Juderia",
            "ACFE_Rhodes": "Rhodes", "AC2MP_Forli": "Forli", "AC2MP_Alhambra": "Alhambra",
            "AC3MP_FortMathieu": "Fort St-Mathieu", "AC3MP_Charlestown": "Charlestown", "AC2MP_SanMarco": "San Marco",
            "AC3MP_Martinique": "Martinique", "AC3MP_Boston_Harbou": "Boston Harbour",
            "AC3MP_Charlestown_dlc": "Charlestown", "AC3MP_Martinique_dlc": "Martinique", "ACGA_KINGSTON_MAP": "Kingston",
            "ACGA_Pirate_Headqua": "Pirate Headquarters", "ACR_Rome_Multi": "Rome", "ACGA_Secret_Pirate_": "Secret Pirate",
            "LGS01_Duomo": "Duomo (LGS01)", "LGS02_Palazzo_Medic": "Palazzo Medici (LGS02)",
            "LGS03_Gimignano": "San Gimignano Tomb (LGS03)", "LGS04_Novella": "Santa Maria Novella (LGS04)",
            "LGS05_Forli_Citadel": "Forli Citadel (LGS05)", "LGS06_Frari": "Frari (LGS06)",
            "LGS07_San_Marco": "San Marco Basilica (LGS07)", "LGS08_ArsenalShipya": "Arsenal Shipyard (LGS08)",
            "LGS09_Monteregionni": "Monteriggioni Crypt (LGS09)", "LGS10_Visitazione": "Visitazione (LGS10)",
            "Toscana": "Toscana (San Gimignano)", "Firenze": "Firenze", "Venezia": "Venezia",
            "Villa": "Monteriggioni (Villa)", "Wetlands": "Romagna / Forli", "Mountains": "Appennini (Mountains)",
            "Roma": "Roma (Vatican)", "Abstergo": "Abstergo", "Hideout": "Hideout",
            "Altair_Memory": "Altair Memory (Acre)", "WhiteRoom": "White Room",
            "ACR_Rome": "Roma (Open World)", "ACR_Villa_Past": "Monteriggioni (Past)",
            "ACR_Villa_Present": "Monteriggioni (2012)", "ACR_Spain": "Viana (Spain)",
            "ACR_Firenze": "Firenze (Cristina)", "ACR_Venezia": "Venezia (Cristina)",
            "ACR_VR_Room": "Virtual Training (VR Room)", "ACR_AnimusTutorial": "Animus Tutorial",
            "EXO_01_MachineGun": "Leonardo: Machine Gun (EXO01)", "EXO_02_NavalCannon": "Leonardo: Naval Cannon (EXO02)",
            "EXO_03_LeoBomber": "Leonardo: Flying Machine (EXO03)", "EXO_04_Tank": "Leonardo: Tank (EXO04)",
            "LGS301_Auditore_Cry": "Auditore Crypt (LGS301)", "LGS302_Catacombs": "Catacombs (LGS302)",
            "LGS303_Baths_Of_Tra": "Baths of Trajan (LGS303)", "LGS304_TrajanMarket": "Trajan's Market (LGS304)",
            "LGS305_Coliseum": "Colosseum Lair (LGS305)", "LGS306_CloacaMaxima": "Cloaca Maxima (LGS306)",
            "LGS307_Aqueducts": "Aqueducts (LGS307)", "LGS308_LateranPalac": "Lateran Palace (LGS308)",
            "LGS309_OldStPeter": "Old St. Peter's (LGS309)", "LGS310_Coliseum2012": "Colosseum 2012 (LGS310)",
            "LGS311_Belriguardo": "Belriguardo (LGS311)", "LGS312_Catacombs": "Catacombs 2 (LGS312)"}
TARGET = games.target()                     # (the game the Studio edits: its stock maps, shared archives, map prefixes)
STOCK_MAPS = TARGET.stock_maps
NOT_MAPS = TARGET.shared
PREFIXES = TARGET.prefixes


def title(path):
    base = os.path.basename(path)
    key = base[7:-6] if base.startswith("DataPC_") and base.endswith(".forge") else base
    if key in FRIENDLY:
        return FRIENDLY[key]
    for p in PREFIXES:
        if key.startswith(p):
            key = key[len(p):]
            break
    key = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key.replace("_", " "))       # MtStMichel -> Mt St Michel
    return re.sub(r"\s+", " ", key).strip()


def known_maps():
    """-> [dict(path, title, source, kind)]: the release's maps (what the game runs - AC3's own ones too where the release
    changed them), maps saved by tools/add_map.py, then AC3's untouched originals (a reference: building from one and
    installing it drops what the release changed in that map)."""
    stock, ported = [], []
    try:
        import paths  # forgelib
        pristine = getattr(paths, "_PRISTINE_SET", paths.AC3_PRISTINE)      # (a reference install only)
    except Exception:  # noqa: BLE001
        pristine = None
    for m in STOCK_MAPS:
        p = os.path.join(pristine, TARGET.stock_file(m)) if pristine else ""
        if p and os.path.exists(p):
            stock.append(dict(
                path=p, title=title(p), source="AC3 original (untouched reference copy)", kind="AC3",
                section="AC3 originals (untouched - a reference)", tag="original",
                game="AC3", edition="MP", library=False,
            ))
    from ac3editor import install
    rel = install._release_files()
    if rel:                                    # a release list (release_set.json): the release's maps
        for base, src in sorted(rel.items()):
            if not base.endswith(".forge") or base in NOT_MAPS or not os.path.exists(src):
                continue
            src_dir = os.path.basename(os.path.dirname(src))
            ported.append(dict(
                path=os.path.abspath(src), title=title(src),
                source=f"release ({src_dir})", kind="release",
                section="Assassin's Creed III multiplayer", tag=src_dir,
                game="AC3", edition="MP", library=True,
            ))
    else:                                      # none: the game folder's own maps (their kept originals once installed over)
        live = install.LIVE
        for base in sorted(os.listdir(live)) if os.path.isdir(live) else []:
            if not TARGET.is_map_file(base):
                continue
            src = install.original_of(base)
            src = src if os.path.exists(src) else os.path.join(live, base)
            is_live = src.startswith(live)
            ported.append(dict(
                path=os.path.abspath(src), title=title(src),
                source="the game's" if is_live else "the game's (kept original)", kind="release",
                section="Assassin's Creed III multiplayer", tag="AC3" if is_live else "kept original",
                game="AC3", edition="MP", library=True,
            ))
    have = {os.path.basename(m["path"]) for m in ported}
    orig = os.path.join(WORK, "originals")
    for base in sorted(os.listdir(orig)) if os.path.isdir(orig) else []:
        if base.endswith(".forge") and base not in have:
            p = os.path.join(orig, base)
            ported.append(dict(
                path=p, title=title(p), source="saved original (tools/add_map.py)", kind="saved",
                section="Assassin's Creed III multiplayer", tag="saved",
                game="AC3", edition="MP", library=True,
            ))
    try:                                       # singleplayer areas converted in the Studio
        import sparea
        spa = sparea.built()
        for m in spa:
            m.setdefault("section", "From singleplayer areas")
            m.setdefault("tag", "SP area")
            m.setdefault("game", "AC3")
            m.setdefault("edition", "MP")
            m.setdefault("library", True)
    except Exception:  # noqa: BLE001
        spa = []
    try:                                       # other games' maps imported in the Studio
        import mapimport
        imp = mapimport.built()
        for m in imp:
            m.setdefault("section", "Imported from other games")
            m.setdefault("tag", "imported")
            m.setdefault("game", "AC3")
            m.setdefault("edition", "MP")
            m.setdefault("library", True)
    except Exception:  # noqa: BLE001
        imp = []
    import backends
    extra = backends.extra_maps(title)
    from ac3editor import mpmaps
    for path, item in mpmaps.projects():
        extra.append(dict(path=str(path), title=item.title, source=f"AC3MP mod {item.slot:08x}",
                          kind="AC3", section="AC3 multiplayer mods", tag="mod",
                          game="AC3", edition="MP", library=False))
    return extra + sorted(ported, key=lambda m: m["title"].lower()) + imp + spa + stock    # (AC1, AC2, ACB, ACR, then AC3MP)


def ac2_maps():
    """Backwards-compatible helper returning Assassin's Creed II maps from the registered AC2 backend."""
    import backends
    for b in backends.extra_backends():
        if b.game == "AC2":
            return b.list_maps(title)
    return []
