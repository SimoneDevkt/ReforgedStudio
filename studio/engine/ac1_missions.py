"""An AC1 singleplayer map's missions, read only, for Show > Missions... (handoff §51).

Produces the exact JSON shape consumed by studio/src/missions.inc (matching ac2editor/missionview.py):
    {"version": V, "language": lang, "missions": [...], "things": [...]}

AC1 has no FastLoad serializer schema in the executable, so this reader decodes the verified binary layouts directly
via ac1_native:
- DataPC.forge / AssassinsCreed: single 975-row tree of MissionItemList -> MissionItem* (every MissionItemList stores
  its ordered child UID array `<u32 count><count * u32 child_uid>` right before its 4 trailing bytes).
- DataPC.forge / Game Bootstrap Settings:
  * MagmaMgbFile (`Strings_MemoryBlock*_MGB`): 5 MAGMA language blocks (1=EN, 2=FR, 3=ES, 4=DE, 5=IT), each with
    `<u32 count>` at offset 825 followed by `<u32 string_id><u32 char_count><UTF-16LE>`.
  * MissionMemoryFile (`Memory Block 1..7`, `Shared Memory Block`): MissionMemorySection + 57-byte
    MissionMemoryObjective entries pairing MissionItem UIDs with official localized titles, objectives, clues, and
    stolen letters.
- Map .forge archives: Entity rows (world matrix via ac1_native.matrix, embedded Scene / TriggerZone / Go* components,
  and TriggerZone sphere/box wireframe outlines).
"""

import json
import math
import os
import re
import struct
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(os.path.dirname(_HERE))
for _p in (_REPO, os.path.join(_REPO, "forgelib"), os.path.join(_REPO, "forgelib", "maps"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ac1_native  # noqa: E402

VERSION = 1

H = ac1_native.H
T_ENTITY = H("Entity")
T_WORLD = H("World")
T_DATABLOCK = H("GridCellDataBlock")
T_MAGMA = H("MagmaMgbFile")
T_MMF = H("MissionMemoryFile")
T_MM_SECTION = H("MissionMemorySection")
T_MM_OBJECTIVE = H("MissionMemoryObjective")
T_LIST = H("MissionItemList")

# Embedded tags inside MissionItem bodies
TAG_MM_SECTION = struct.pack("<I", T_MM_SECTION)
TAG_MM_OBJECTIVE = struct.pack("<I", T_MM_OBJECTIVE)
TAG_MAP_MARKER = struct.pack("<I", H("MapMarker"))
TAG_DATA_BLOCK = struct.pack("<I", H("MissionDataBlock"))
TAG_DATA_SCENE = struct.pack("<I", H("MissionDataScene"))
TAG_DATA_ENTICER = struct.pack("<I", H("MissionDataEnticer"))
TAG_DATA_TZONE = struct.pack("<I", H("MissionDataTriggerZone"))
TAG_DATA_FLAG = struct.pack("<I", H("MissionDataFlag"))
TAG_DATA_KIOSK = struct.pack("<I", H("MissionDataKiosk"))
TAG_DATA_CROWD = struct.pack("<I", H("MissionDataCrowdFlow"))
TAG_DATA_JUBAIR = struct.pack("<I", H("MissionDataJubairClone"))
TAG_DATA_REACT = struct.pack("<I", H("MissionDataReactTarget"))

# Embedded tags inside map Entity bodies
TAG_SCENE = struct.pack("<I", H("Scene"))
TAG_TZONE = struct.pack("<I", H("TriggerZone"))
TAG_TCOMP = struct.pack("<I", H("TriggerComponent"))
TAG_PATROL = struct.pack("<I", H("GoGuardPatrolData"))
TAG_POST = struct.pack("<I", H("GoGuardPostData"))
TAG_INFOGIVER = struct.pack("<I", H("GoFreeMissionInformationGiverData"))
TAG_GAMEPLAY = struct.pack("<I", H("GoGamePlayData"))
TAG_MARKER_COMP = struct.pack("<I", H("MapMarkerComponent"))
TAG_CHECKPOINT = struct.pack("<I", H("Checkpoint"))

# Language name -> MAGMA language index
LANG_IDS = {
    "english": 1, "en": 1,
    "french": 2, "fr": 2,
    "spanish": 3, "es": 3,
    "german": 4, "de": 4,
    "italian": 5, "it": 5,
}

# MissionItem class hash -> (display step kind, viewport role, viewport logic label)
ITEM_CLASSES = {
    H("MissionItemList"): ("Group", "object", ""),
    H("MissionItemMM"): ("Assassination", "coordinator", "Assassination"),
    H("MissionItemMMJubair"): ("Assassination", "coordinator", "Assassination"),
    H("MissionItemPickPocket"): ("Pickpocket", "coordinator", "Pickpocket"),
    H("MissionItemEavesDropping"): ("Eavesdropping", "coordinator", "Eavesdropping"),
    H("MissionItemInterrogation"): ("Interrogation", "coordinator", "Interrogation"),
    H("MissionItemInformerAssassination"): ("Informer Assassination", "coordinator", "Informer"),
    H("MissionItemInformerAssassinationArcher"): ("Informer Archers", "coordinator", "Informer"),
    H("MissionItemInformerFreeRun"): ("Informer Free Run", "coordinator", "Informer"),
    H("MissionItemInformerEscort"): ("Informer Escort", "coordinator", "Informer"),
    H("MissionItemInformerFlag"): ("Informer Flags", "coordinator", "Informer"),
    H("MissionItemInformerKiosk"): ("Informer Kiosk", "coordinator", "Informer"),
    H("MissionItemInitBureau"): ("Bureau (Init)", "coordinator", "Bureau"),
    H("MissionItemPreBureau"): ("Bureau (Pre-Assassination)", "coordinator", "Bureau"),
    H("MissionItemWhileBureau"): ("Bureau (During)", "coordinator", "Bureau"),
    H("MissionItemPostBureau"): ("Bureau (Report)", "coordinator", "Bureau"),
    H("MissionItemAlMualim"): ("Al Mualim", "coordinator", "Al Mualim"),
    H("MissionItemHighestPoint"): ("Viewpoint", "coordinator", "Viewpoint"),
    H("MissionItemFreeMission"): ("Save Citizen", "coordinator", "Save Citizen"),
    H("MissionItemVigilantes"): ("Vigilantes", "coordinator", "Vigilantes"),
    H("MissionItemScholars"): ("Scholars", "coordinator", "Scholars"),
    H("MissionItemSceneSequencer"): ("Scene", "scene", ""),
    H("MissionItemTutorial"): ("Tutorial", "scene", ""),
    H("MissionItemGlobal"): ("Global", "object", ""),
    H("MissionItemCountOr"): ("Condition", "object", ""),
    H("MissionItemChangeWorld"): ("Change World", "zone", ""),
    H("MissionItemGoEnticer"): ("Enticer", "spawner", ""),
    H("ReactTarget"): ("React Target", "coordinator", "Target"),
}

# Preferred group ordering in the Missions tree
GROUP_ORDER = (
    "Game Start",
    "Memory Block 1", "Memory Block 2", "MB02 - Side Quest",
    "Memory Block 3", "MB03 - Side Quest",
    "Memory Block 4", "MB04 - Side Quest",
    "Memory Block 5", "MB05 - Side Quest",
    "Memory Block 6", "MB06 - Side Quest",
    "Memory Block 7",
    "Kingdom",
    "Present",
    "M08_Day1", "Present - While MB01",
    "M15_Day2", "Present - While MB02",
    "M28_Day3", "Present - While MB03",
    "M47_Day4", "Present - While MB04",
    "M60_Day5", "Present - While MB05",
    "M70_Day6", "Present - While MB06",
    "M72_Day7", "Present - While MB07",
    "Contextual Tutorials",
    "ActivateTeleportChoice",
    "ActivateMasyafFlags",
)


def _uid(row):
    return int.from_bytes(row.uid, "little") if row.uid else 0


def _datapc(archive):
    """Locate AC1's DataPC.forge beside the archive, else in the configured AC1 installation."""
    here = os.path.join(os.path.dirname(os.path.abspath(archive)), "DataPC.forge")
    if os.path.exists(here):
        return here
    import ac1_sp
    inst = ac1_sp.installation()
    if inst:
        cand = os.path.join(inst["mp_dir"], "DataPC.forge")
        if os.path.exists(cand):
            return cand
    raise FileNotFoundError("AC1 DataPC.forge not found")


def _clean_text(s):
    """Normalize MAGMA localized text for compact UI display."""
    s = s.replace("\\/", "/").replace("\\%", "%").strip()
    s = re.sub(r"[ \t]*\n[ \t]*", " ", s)
    s = re.sub(r" {2,}", " ", s)
    return s


def _load_strings(rows_gbs, lang_id):
    """Extract {string_id: text} from all Strings_*_MGB MagmaMgbFile entries for lang_id (1..5)."""
    out = {}
    for r in rows_gbs:
        if r.kind != T_MAGMA or not (r.name or "").startswith("Strings_"):
            continue
        b = r.body
        for m in re.finditer(b"MAGMA", b):
            mp = m.start()
            if mp < 8:
                continue
            lid, csz = struct.unpack_from("<II", b, mp - 8)
            if lid != lang_id or mp + csz > len(b) or csz < 829:
                continue
            ch = b[mp : mp + csz]
            cnt = struct.unpack_from("<I", ch, 825)[0]
            cur = 829
            for _ in range(cnt):
                if cur + 8 > len(ch):
                    break
                sid, slen = struct.unpack_from("<II", ch, cur)
                end = cur + 8 + slen * 2
                if slen > 8192 or end > len(ch):
                    break
                out[sid] = ch[cur + 8 : end].decode("utf-16le", "replace")
                cur = end
    return out


def _load_memory_meta(rows_gbs, strings):
    """Parse MissionMemoryFile records -> (item_notes, section_items).

    item_notes:    {item_uid: {"section": title, "category": str, "texts": [str, ...], "about": str}}
    section_items: [(section_title, trigger_uid, [objective_item_uids])]
    """
    item_notes = {}
    sections = []
    for r in rows_gbs:
        if r.kind != T_MMF:
            continue
        b = r.body
        # Locate all MissionMemorySection headers
        sec_offs = []
        pos = 0
        while True:
            p = b.find(TAG_MM_SECTION, pos)
            if p < 0 or p + 12 > len(b):
                break
            sid, trig_uid = struct.unpack_from("<II", b, p + 4)
            sec_offs.append((p, _clean_text(strings.get(sid, "")), trig_uid))
            pos = p + 4
        # Locate all MissionMemoryObjective records (57 bytes each)
        pos = 0
        sec_objs = {i: [] for i in range(len(sec_offs))}
        while True:
            p = b.find(TAG_MM_OBJECTIVE, pos)
            if p < 0 or p + 56 > len(b):
                break
            pos = p + 4
            flds = struct.unpack_from("<13I", b, p + 4)
            item_uid = flds[1]
            if not item_uid:
                continue
            # Which section owns this objective?
            sec_idx = -1
            for i, (sp, _st, _tu) in enumerate(sec_offs):
                if sp < p:
                    sec_idx = i
            sec_title = sec_offs[sec_idx][1] if sec_idx >= 0 else ""
            if sec_idx >= 0:
                sec_objs[sec_idx].append(item_uid)

            cat = _clean_text(strings.get(flds[0], ""))
            brief = _clean_text(strings.get(flds[4], ""))
            quote = _clean_text(strings.get(flds[6], ""))
            summary = _clean_text(strings.get(flds[7], ""))
            letter = _clean_text(strings.get(flds[10], ""))

            # Filter boilerplate status strings ("Memory Unlocked", "Assassination Complete -", template "%1%")
            texts = []
            for t in (summary, quote, brief, letter):
                if not t or "%1%" in t:
                    continue
                low = t.lower()
                if low in ("memory unlocked", "memoria sbloccata", "mémoire débloquée",
                           "memoria desbloqueada", "erinnerung freigeschaltet"):
                    continue
                if low.endswith("complete -") or low.endswith("complete") or low.endswith("completata -"):
                    continue
                if t not in texts:
                    texts.append(t)
            # Keep compact clue/summary texts on the step (max 2 concise lines; skip huge full letters >280 chars unless nothing else)
            compact = [t for t in texts if len(t) <= 280][:2] or ([texts[0][:280] + "..."] if texts else [])
            about = texts[0] if texts else ""
            prev = item_notes.get(item_uid)
            if prev is None or len(compact) > len(prev["texts"]):
                item_notes[item_uid] = dict(section=sec_title, category=cat, texts=compact, about=about)
        for i, (_sp, stitle, trig_uid) in enumerate(sec_offs):
            if stitle and (trig_uid or sec_objs[i]):
                sections.append((stitle, trig_uid, sec_objs[i]))
    return item_notes, sections


def _list_children(row, by_uid):
    """Extract ordered child rows of a MissionItemList (`<u32 n><n * u32 child_uid>`, possibly followed by extra arrays)."""
    if row.kind != T_LIST or len(row.body) < 8:
        return []
    b = row.body
    own_u = _uid(row)
    best = []
    # Scan for `<u32 n><n * u32 uid>` where every uid is a distinct MissionItem in AssassinsCreed
    end_limit = len(b) - 8
    for off in range(0, end_limit + 1):
        n = struct.unpack_from("<I", b, off)[0]
        if n < 1 or n > 256 or off + 4 + 4 * n > len(b):
            continue
        uids = struct.unpack_from(f"<{n}I", b, off + 4)
        if all(u in by_uid and u != own_u for u in uids) and len(set(uids)) == n:
            if n >= len(best):
                best = [by_uid[u] for u in uids]
    return best


def _item_refs(body):
    """Extract structured map references from a MissionItem body:
    (entity_or_comp_uids, datablock_pairs[(world_uid, db_uid)], markers[(icon, ent_uid, world_uid, x, y)]).
    """
    uids = []
    seen = set()

    def add(u):
        if u and u != 0xFFFFFFFF and u not in seen:
            seen.add(u)
            uids.append(u)

    # MapMarker: <tag><u32 icon><u32 0><u32 entity_uid><u32 world_uid><f32 x><f32 y>
    markers = []
    pos = 0
    while True:
        p = body.find(TAG_MAP_MARKER, pos)
        if p < 0 or p + 28 > len(body):
            break
        icon, _z, ent_u, w_u, mx, my = struct.unpack_from("<IIIIff", body, p + 4)
        add(ent_u)
        if math.isfinite(mx) and math.isfinite(my):
            markers.append((icon, ent_u, w_u, mx, my))
        pos = p + 4

    # MissionDataScene: <tag><u32 ent_uid><u32 0><u32 0><u32 scene_uid>
    pos = 0
    while True:
        p = body.find(TAG_DATA_SCENE, pos)
        if p < 0 or p + 20 > len(body):
            break
        ent_u, _a, _b, sc_u = struct.unpack_from("<IIII", body, p + 4)
        add(ent_u)
        add(sc_u)
        pos = p + 4

    # MissionDataEnticer / MissionDataTriggerZone / MissionDataFlag / MissionDataKiosk / ...: <tag><u32 ent_uid>
    for tag in (TAG_DATA_ENTICER, TAG_DATA_TZONE, TAG_DATA_FLAG, TAG_DATA_KIOSK,
                TAG_DATA_CROWD, TAG_DATA_JUBAIR, TAG_DATA_REACT):
        pos = 0
        while True:
            p = body.find(tag, pos)
            if p < 0 or p + 8 > len(body):
                break
            u = struct.unpack_from("<I", body, p + 4)[0]
            if u >= 0x10000:
                add(u)
            pos = p + 4

    # MissionDataBlock: <tag><u32 world_uid><u32 db_uid>
    dblocks = []
    pos = 0
    while True:
        p = body.find(TAG_DATA_BLOCK, pos)
        if p < 0 or p + 12 > len(body):
            break
        w_u, db_u = struct.unpack_from("<II", body, p + 4)
        if w_u and db_u:
            dblocks.append((w_u, db_u))
        pos = p + 4

    return uids, dblocks, markers


def _zones(body, m):
    """Extract TriggerZone sphere/box outlines in world space: [x0, y0, z0, x1, y1, z1, ...].

    AC1 TriggerZone (0xCF153BBA) layout (measured across all 12 maps, verified against BoundingVolume):
      +4:  owner_uid (u32)
      +8:  kind (u32: 1 = sphere, 3 = box)
      +12: sphere_center (3f) + pad (1f)
      +28: sphere_radius (f32)
      +32: local_mat4 (16f, row-vector)
      +128: box_center (3f) + pad (1f)
      +144: box_half (3f)
    """
    out = []

    def world(p, local_m=None):
        x, y, z = p
        if local_m is not None:
            lx = local_m[0] * x + local_m[4] * y + local_m[8] * z + local_m[12]
            ly = local_m[1] * x + local_m[5] * y + local_m[9] * z + local_m[13]
            lz = local_m[2] * x + local_m[6] * y + local_m[10] * z + local_m[14]
            x, y, z = lx, ly, lz
        return (
            float(m[0, 0] * x + m[1, 0] * y + m[2, 0] * z + m[3, 0]),
            float(m[0, 1] * x + m[1, 1] * y + m[2, 1] * z + m[3, 1]),
            float(m[0, 2] * x + m[1, 2] * y + m[2, 2] * z + m[3, 2]),
        )

    def seg(a, b, lm=None):
        wa, wb = world(a, lm), world(b, lm)
        out.extend(round(v, 2) for v in (*wa, *wb))

    def ring(c, r, axes, lm=None, n=28):
        pts = []
        for k in range(n + 1):
            t = 2.0 * math.pi * k / n
            u, v = math.cos(t) * r, math.sin(t) * r
            pts.append((c[0] + u * axes[0][0] + v * axes[1][0],
                        c[1] + u * axes[0][1] + v * axes[1][1],
                        c[2] + u * axes[0][2] + v * axes[1][2]))
        for a, b in zip(pts, pts[1:]):
            seg(a, b, lm)

    X, Y, Z = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    pos = 0
    while True:
        p = body.find(TAG_TZONE, pos)
        if p < 0 or p + 32 > len(body):
            break
        pos = p + 4
        kind = struct.unpack_from("<I", body, p + 8)[0]
        if kind == 1:
            cx, cy, cz = struct.unpack_from("<3f", body, p + 12)
            r = struct.unpack_from("<f", body, p + 28)[0]
            if all(math.isfinite(v) for v in (cx, cy, cz, r)) and 0.1 <= r <= 500.0:
                c = (cx, cy, cz)
                ring(c, r, (X, Y))
                ring(c, r, (X, Z))
                ring(c, r, (Y, Z))
        elif kind == 3 and p + 156 <= len(body):
            lm = struct.unpack_from("<16f", body, p + 32)
            if not (all(math.isfinite(v) for v in lm) and abs(lm[15] - 1.0) < 0.05):
                lm = None
            cx, cy, cz = struct.unpack_from("<3f", body, p + 128)
            hx, hy, hz = struct.unpack_from("<3f", body, p + 144)
            if all(math.isfinite(v) for v in (cx, cy, cz, hx, hy, hz)) and all(0.05 <= v <= 500.0 for v in (hx, hy, hz)):
                corner = lambda i, j, k: (cx + i * hx, cy + j * hy, cz + k * hz)  # noqa: E731
                for i in (-1, 1):
                    for j in (-1, 1):
                        seg(corner(i, j, -1), corner(i, j, 1), lm)
                        seg(corner(-1, i, j), corner(1, i, j), lm)
                        seg(corner(i, -1, j), corner(i, 1, j), lm)
    return out


def _entity_role(body):
    """Infer an entity's mission role, logic label, and scene stage count from its embedded components."""
    if TAG_PATROL in body:
        return "coordinator", "Guard patrol", 0
    if TAG_POST in body:
        return "coordinator", "Guard post", 0
    if TAG_INFOGIVER in body:
        return "coordinator", "Informer", 0
    if TAG_SCENE in body:
        stages = body.count(TAG_CHECKPOINT)
        return "scene", "", stages
    if TAG_MARKER_COMP in body:
        return "marker", "", 0
    if TAG_TZONE in body or TAG_TCOMP in body:
        return "zone", "", 0
    if TAG_GAMEPLAY in body:
        return "coordinator", "Gameplay", 0
    return None


def _inner_uids(body):
    """Collect 4-byte UIDs directly preceding known embedded component type hashes (`00 <uid:u32> <type_hash>`)."""
    out = set()
    for tag in (TAG_SCENE, TAG_TCOMP, TAG_TZONE, TAG_PATROL, TAG_POST, TAG_INFOGIVER, TAG_GAMEPLAY, TAG_MARKER_COMP):
        pos = 0
        while True:
            p = body.find(tag, pos)
            if p < 0:
                break
            if p >= 5 and body[p - 5] == 0:
                u = struct.unpack_from("<I", body, p - 4)[0]
                if u >= 0x10000:
                    out.add(u)
            pos = p + 4
    return out


def _split_section_title(sec_title):
    """'Tamir - Damascus' -> ('Tamir', 'Damascus'); 'Memory Block 1' -> ('Memory Block 1', '')."""
    if " - " in sec_title:
        title, place = sec_title.split(" - ", 1)
        return title.strip(), place.strip()
    return sec_title.strip(), ""


def _read_named_records(archive, names):
    """Decompress only the requested record names from an AC1 v25 Forge (avoids decoding the entire DataPC.forge)."""
    from forge import Forge
    want = set(names)
    out = {}
    with Forge(str(archive)) as f:
        ac1_native.need(f.version == 25, "Not a v25 archive")
        for rec in f.records:
            if rec.name in want:
                out[rec.name] = ac1_native.rows(ac1_native.decode_chunked(f.read(rec)))
                if len(out) == len(want):
                    break
    return out


def read(path, language="English", log=print):
    """Read an AC1 map's missions from DataPC.forge + the map archive."""
    t0 = time.time()
    datapc = _datapc(path)
    lang_id = LANG_IDS.get((language or "English").lower(), 1)

    recs_dp = _read_named_records(datapc, ("Game Bootstrap Settings", "AssassinsCreed"))
    rows_gbs = recs_dp.get("Game Bootstrap Settings", [])
    rows_ac = recs_dp.get("AssassinsCreed", [])
    if not rows_ac:
        raise RuntimeError("AssassinsCreed mission tree not found in AC1 DataPC.forge")

    strings = _load_strings(rows_gbs, lang_id)
    if not strings and lang_id != 1:
        strings = _load_strings(rows_gbs, 1)
    item_notes, sections = _load_memory_meta(rows_gbs, strings)

    by_uid = {_uid(r): r for r in rows_ac if r.uid}
    root = next((r for r in rows_ac if r.name == "AssassinsCreed" and r.kind == T_LIST), None)
    if root is None:
        raise RuntimeError("Root MissionItemList 'AssassinsCreed' missing")

    # Build child lists & parent map across the entire mission tree
    children = {u: _list_children(r, by_uid) for u, r in by_uid.items() if r.kind == T_LIST}
    parent = {}
    for pu, chs in children.items():
        for ch in chs:
            cu = _uid(ch)
            if cu and cu not in parent:
                parent[cu] = pu

    # Top-level groups = children of root 'AssassinsCreed'; missions = children of each group (or standalone root leaves)
    root_u = _uid(root)
    mission_nodes = []  # [(group_name, mission_row)]
    for top in children.get(root_u, []):
        tu = _uid(top)
        if top.kind == T_LIST and children.get(tu):
            for ch in children[tu]:
                mission_nodes.append((top.name, ch))
        else:
            mission_nodes.append(("General", top))

    # Map each mission_node UID to its official localized section title/place via MissionMemorySection objectives
    mission_uids = {_uid(m) for _g, m in mission_nodes}
    mission_section = {}  # mission_uid -> (title, place)

    def ancestor_mission(u):
        cur = u
        seen = set()
        while cur and cur not in seen:
            if cur in mission_uids:
                return cur
            seen.add(cur)
            cur = parent.get(cur, 0)
        return 0

    for sec_title, trig_u, obj_uids in sections:
        # Count which mission_node owns the majority of this section's objectives
        counts = {}
        for ou in obj_uids:
            am = ancestor_mission(ou)
            if am:
                counts[am] = counts.get(am, 0) + 1
        target_m = max(counts, key=counts.get) if counts else ancestor_mission(trig_u)
        if target_m and target_m not in mission_section:
            mission_section[target_m] = _split_section_title(sec_title)

    # Pre-extract structured refs and raw u32s for every mission item
    parsed_refs = {}
    for u, r in by_uid.items():
        parsed_refs[u] = _item_refs(r.body)

    # Scan the map archive once: collect World UIDs, GridCellDataBlock UIDs, and all relevant Entities
    world_uids = set()
    dblock_names = {}   # db_uid -> rec.name
    # Collect all structured UIDs mentioned anywhere in AssassinsCreed
    all_mission_uids = set()
    for u, (ruids, dbs, _mks) in parsed_refs.items():
        all_mission_uids.update(ruids)

    things = []
    own = {}            # entity_uid -> thing_idx
    inside = {}         # inner_comp_uid -> thing_idx
    rec_things = {}     # rec_name -> [thing_idx, ...]

    for rec, rows in ac1_native.read_records(path):
        is_cell = rec.name.startswith("Cell")
        for r in rows:
            u = _uid(r)
            if r.kind == T_WORLD:
                world_uids.add(u)
            elif r.kind == T_DATABLOCK:
                dblock_names[u] = rec.name
            elif r.kind == T_ENTITY:
                inner = _inner_uids(r.body)
                hit = (u in all_mission_uids) or bool(inner & all_mission_uids)
                role_info = _entity_role(r.body)
                # Keep entities referenced by missions, plus role-bearing entities in non-Cell mission DataBlocks
                if not hit and (is_cell or role_info is None):
                    continue
                try:
                    m = ac1_native.matrix(r.body)
                except Exception:  # noqa: BLE001
                    continue
                role, logic, stages = role_info or ("object", "", 0)
                th = dict(
                    name=r.name or f"Entity_{u:08X}",
                    record=rec.name,
                    role=role,
                    logic=logic,
                    at=[round(float(v), 2) for v in m[3, :3]],
                )
                if stages:
                    th["stages"] = stages
                zone = _zones(r.body, m)
                if zone:
                    th["zone"] = zone
                idx = len(things)
                things.append(th)
                if u:
                    own[u] = idx
                for iu in inner:
                    if iu != u:
                        inside.setdefault(iu, idx)
                if not is_cell:
                    rec_things.setdefault(rec.name, []).append(idx)

    index = {**inside, **own}
    index.pop(0, None)

    # Walk each mission subtree to build steps, link pieces in this map, and upgrade piece roles/labels from MissionItem kind
    def build_mission(group_name, mrow):
        mu = _uid(mrow)
        steps = []
        mine = set()
        linked_recs = set()
        about_parts = []
        visited = set()

        def walk(r, depth):
            u = _uid(r)
            if u in visited:
                return
            visited.add(u)
            kind_name, item_role, item_logic = ITEM_CLASSES.get(r.kind, ("Item", "object", ""))
            ruids, dbs, markers = parsed_refs.get(u, ([], [], []))

            # Records linked by MissionDataBlock for THIS world
            for w_u, db_u in dbs:
                if w_u in world_uids and db_u in dblock_names:
                    rn = dblock_names[db_u]
                    if not rn.startswith("Cell"):
                        linked_recs.add(rn)

            # Resolve map entities referenced by this item (exact structured references only)
            matched = []
            for ref_u in ruids:
                if ref_u in index:
                    matched.append(index[ref_u])
            # Deduplicate preserving order
            matched = list(dict.fromkeys(matched))

            # Fallback to MapMarker 2D coordinates if marker cites this world but entity wasn't found
            if not matched:
                for _icon, ent_u, w_u, mx, my in markers:
                    if w_u in world_uids:
                        if ent_u in index:
                            matched.append(index[ent_u])
                        else:
                            idx = len(things)
                            things.append(dict(
                                name=r.name or kind_name,
                                record="",
                                role="marker",
                                logic=item_logic,
                                at=[round(mx, 2), round(my, 2), 0.0],
                            ))
                            matched.append(idx)

            mine.update(matched)

            # Upgrade generic piece role/logic using the MissionItem's gameplay meaning (Pickpocket, Viewpoint, etc.)
            if item_role == "coordinator" and item_logic:
                for idx in matched:
                    th = things[idx]
                    if th["role"] in ("object", "scene", "zone", "marker") or not th["logic"]:
                        th["role"] = "coordinator"
                        th["logic"] = item_logic

            note = item_notes.get(u)
            texts = list(note["texts"]) if note else []
            if note and note["about"]:
                # Prefer Pre-Assassination briefing / target bio over short post-kill messages
                prio = 2 if r.kind == H("MissionItemPreBureau") else (1 if r.kind in (H("MissionItemMM"), H("MissionItemMMJubair")) else 0)
                about_parts.append((prio, len(note["about"]), note["about"]))

            if r.kind == T_LIST:
                chs = children.get(u, [])
                sub_start = len(steps)
                if depth > 0:
                    steps.append(dict(d=depth - 1, kind="Group", label=r.name,
                                      thing=matched[0] if matched else -1, texts=texts))
                for ch in chs:
                    walk(ch, depth + 1)
                # Drop empty sub-groups that had no map pieces and no kept children
                if depth > 0 and len(steps) == sub_start + 1 and not matched and not texts:
                    steps.pop()
            else:
                # Only include leaf steps that have a piece in this map (or belong to a mission with pieces in this map)
                in_this_world = bool(matched) or any(w_u in world_uids for w_u, _db in dbs) or any(
                    w_u in world_uids for _ic, _eu, w_u, _x, _y in markers)
                if in_this_world:
                    steps.append(dict(
                        d=max(0, depth - 1),
                        kind=kind_name,
                        label=r.name,
                        thing=matched[0] if matched else -1,
                        texts=texts,
                    ))

        walk(mrow, 0)

        # Also attach role-bearing pieces from linked non-Cell DataBlocks
        for rn in sorted(linked_recs):
            mine.update(rec_things.get(rn, ()))

        if not mine:
            return None

        title, place = mission_section.get(mu, ("", ""))
        if not title and mu in item_notes and item_notes[mu]["section"]:
            title, place = _split_section_title(item_notes[mu]["section"])
        if title and ("Side Quest" in mrow.name or "Side Quest" in group_name):
            title = f"{title} - Side Quests"
        # If a standalone leaf mission (like Al-Mualim 1) has its own note, use its category/name cleanly
        if not about_parts and mu in item_notes and item_notes[mu]["about"]:
            about_parts.append((1, len(item_notes[mu]["about"]), item_notes[mu]["about"]))
        about_text = max(about_parts)[2] if about_parts else ""
        # If steps is empty (e.g. only DataBlock pieces matched), add one summary step pointing to the first piece
        if not steps:
            first_th = min(mine)
            kname = ITEM_CLASSES.get(mrow.kind, ("Mission", "object", ""))[0]
            steps.append(dict(d=0, kind=kname, label=mrow.name, thing=first_th, texts=[]))

        return dict(
            name=mrow.name,
            group=group_name,
            title=title,
            about=about_text,
            place=place,
            reward=0,
            working="",
            records=sorted(linked_recs),
            steps=steps,
            things=sorted(mine),
        )

    out = []
    for gname, mrow in mission_nodes:
        m = build_mission(gname, mrow)
        if m is not None:
            out.append(m)

    # Sort missions by group (Studio's TreeNodeEx merges consecutive missions sharing m.group)
    rank = {g: i for i, g in enumerate(GROUP_ORDER)}
    out.sort(key=lambda m: (rank.get(m["group"], len(GROUP_ORDER)), m["group"], m["name"]))

    # Compact `things` to only those referenced by at least one mission in this map
    used = sorted({k for m in out for k in m["things"]} | {s["thing"] for m in out for s in m["steps"] if s["thing"] >= 0})
    remap = {old: new for new, old in enumerate(used)}
    compact_things = [things[i] for i in used]
    for m in out:
        m["things"] = [remap[i] for i in m["things"]]
        for s in m["steps"]:
            if s["thing"] >= 0:
                s["thing"] = remap[s["thing"]]

    log(f"AC1 missions of {os.path.basename(path)}: {len(out)} missions, {len(compact_things)} pieces "
        f"({time.time() - t0:.1f} s)")
    return dict(version=VERSION, language=language, missions=out, things=compact_things)


def cached(path, language="English", log=print):
    """read(), kept in the workspace's cache by the archive's size and mtime."""
    from ac3editor.mapdata import CACHE
    st = os.stat(path)
    cp = os.path.join(
        CACHE,
        f"{os.path.basename(path)}_{st.st_size}_{int(st.st_mtime)}_ac1missions_{language}_v{VERSION}.json",
    )
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as fh:
            return json.load(fh)
    out = read(path, language, log=log)
    os.makedirs(CACHE, exist_ok=True)
    with open(cp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(cp + ".tmp", cp)
    return out


if __name__ == "__main__":
    import sys
    from collections import Counter
    lang = sys.argv[2] if len(sys.argv) > 2 else "English"
    res = read(sys.argv[1], lang)
    print("Groups:", Counter(m["group"] for m in res["missions"]).most_common())
    print("Roles:", Counter((t["role"], t["logic"]) for t in res["things"]).most_common(20))
    print("Zones:", sum(1 for t in res["things"] if "zone" in t))
    for m in res["missions"][:5]:
        print(f"  [{m['group']}] {m['title'] or m['name']} ({m['name']}) place={m['place']!r} pieces={len(m['things'])} steps={len(m['steps'])}")
        for s in m["steps"][:8]:
            thn = res["things"][s["thing"]]["name"] if s["thing"] >= 0 else ""
            print("    ", "  " * s["d"], s["kind"], ":", s["label"], "->", thn, s["texts"][:1])
