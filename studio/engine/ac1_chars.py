"""Assassin's Creed 1 (Director's Cut) characters, read only, for the Characters workspace: charview.py's answers
(personas, character), plugged into sp_chars.py under GAME_IDS["AC1"] = 4_000_000.

AC1 has no FastLoad serialization schema in its exe, so this module reads the measured binary layouts directly using
ac1_native (Forge v25, LZO1X via ac3lzo.dll):

* EntityBuilders (~120 characters in DataPC_Common.forge and the city/mission archives: guards, citizens, assassins,
  horses...): BuildColumns (for DiffuseTexture / DiffuseMap material overrides), BuildRows (cell kind 0x1C is a bare
  4-byte UID with no 2-byte tag, kind 0x03 is 1 byte), then <u32 next_col><u32 base_entity><u32 n_applied><uids...>.
  Unlike AC2/ACB/ACR, AC1's base Entity often holds body parts of its own (e.g. HORSE_Body on Zx_Horses,
  CMMA_Knight_Body on CMMA_Leader, AMMA_Fedayin_Ranks on Fedayin) alongside Visuals and Skeletons added by the
  BuildTables.
* Standalone character Entities (not used as any EntityBuilder's base): Altair (Rank 0..9 in DataPC.forge), Present
  Day (PRCM_Jack = Desmond, PRCF_Lucy, PRCM_Vidic), Al Mualim (UCMA_Sinan), Malik, Robert de Sable, King Richard,
  Maria and every assassination target. Their parts come from Visual (0xEC658D29) and Cloth (0xE33044BA) components,
  with MaterialOverride (0x49FCD7BF: old_mat -> new_mat) swaps applied (Altair's meshes use *_Empty placeholder
  materials swapped on the Entity).
* Exact Skeleton rest-pose skinning: every skinned/cloth AC1 mesh (32-byte vertices: xyz i16 * 16 / 32767, uv i16 /
  2048, hw bone indices at +24, weights at +28, per-submesh bone palette after the two primitive lists, and 76-byte
  MeshBone records 0x9EF0E7A1 with uncompressed 4x4 float32 row-major inverse bind matrices) is skinned onto the
  character's merged Skeleton hierarchy (Entity SkeletonComponent + BuildTable Skeleton cells, forward kinematics from
  Bone parent + BoneInitialTransforms LocalPosition / LocalRotation), then turned +90 deg about Z (y, -x, z) so the
  character faces the Studio camera. Any unskinned part falls back to exact MeshBone rigid alignment.

    python studio/engine/ac1_chars.py personas
    python studio/engine/ac1_chars.py character <id> [rows json]
"""
import json
import os
import pickle
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (REPO, HERE, os.path.join(REPO, "forgelib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ac1_native  # noqa: E402
from ac3editor.workspace import WORK  # noqa: E402

GAME = "AC1"
FIRST_ID = 4_000_000
INDEX_VERSION = 2
VERSION = 4
CACHE = os.path.join(WORK, "cache", "studio", "chars", "sp")

H = ac1_native.H
T_BUILDER = H("EntityBuilder")
T_TABLE = H("BuildTable")
T_COL = H("BuildColumn")
T_ROW = H("BuildRow")
T_ENTITY = H("Entity")
T_GRAPHIC = H("GraphicObject")
T_SKELETON = H("Skeleton")
T_BONE = H("Bone")
T_BIT = H("BoneInitialTransforms")
T_LOD = H("LODSelector")
T_LOD_DESC = H("LODDescriptor")
T_MESH = H("Mesh")
T_MESH_BONE = H("MeshBone")
T_COMPILED_MESH = H("CompiledMesh")
T_MATERIAL = H("Material")
T_TEXSET = H("TextureSet")
T_TEXSPEC = H("TextureMapSpec")
T_TEXMAP = H("TextureMap")
T_TEXBASE = H("TextureBase")
T_VISUAL = H("Visual")
T_CLOTH = H("Cloth")
T_SKEL_COMP = H("SkeletonComponent")
T_MAT_OVERRIDE = 0x49FCD7BF                         # (<uid><0x49FCD7BF><old_mat><new_mat> inside Entity)
T_PROP_ELEM = 0x1A8750BA                            # (PropertyPath property-hash step inside BuildColumn)
T_MAT_SEL = 0xBC5B87AF                              # (Material / MaterialTemplate selector inside BuildColumn)
DIFFUSE_PROPS = {H("DiffuseTexture"), H("DiffuseMap")}
INDEXED = {T_BUILDER, T_TABLE, T_ENTITY, T_SKELETON, T_LOD, T_MESH, T_MATERIAL, T_TEXSET, T_TEXSPEC, T_TEXMAP}
CELL_VALUE = {0x00: 1, 0x03: 1, 0x06: 4, 0x07: 4, 0x0A: 4, 0x0D: 16, 0x0E: 16, 0x12: 4, 0x19: 4}
NOT_LOOKS = ("_AI_", "ANIM", "VOICE", "FOLEY", "COLLISIONLAYER", "SIZE_", "REACTIONS_FACIALS",
             "PICKPOCKET", "FRENCH", "ENGLISH", "ARABIC", "GERMAN", "ISMEDIUM", "ARCHER_AND_RANGE")

# Standalone Entities (with SkeletonComponent + Visual) whose name identifies a real character (filters out animated
# trees, doors, city gates, flags, birds, books, chairs, boats, boxes, feathers, bows, and distant Arsuf LOD sprites).
CHAR_ENTITY_PREFIXES = (
    "UCMA_", "PRCM_", "PRCF_", "ACFA_", "ACMA_", "AMMA_", "AMCA_", "ANMA_",
    "CCFA_", "CCMA_", "CCFF_", "CCMF_", "CCMT_", "CMMA_", "CNFT_", "CNMA_", "CNMT_",
    "MCFA_", "MCMA_", "MCFF_", "MCMF_", "MCMT_", "MMMA_", "MNFT_", "MNMA_", "MNMT_",
    "Garnier_patient", "M52_S30_Rower",
    "M05_S17_Horse_Robert", "Scene_m45_s30_HorseRichard",
)

SKIP_FORGES = {"DataPC_Extra.forge", "DataPC_LoadingRoom2.forge", "DataPC_Map_Menu.forge"}
FORGE_ORDER = {
    "DataPC.forge": 0,
    "DataPC_Common.forge": 1,
    "DataPC_Present_Room.forge": 2,
    "DataPC_Assassination_Talal.forge": 3,
    "DataPC_Masyaf.forge": 4,
    "DataPC_Damascus.forge": 5,
    "DataPC_Acre.forge": 6,
    "DataPC_Jerusalem.forge": 7,
    "DataPC_Arsuf.forge": 8,
    "DataPC_SolomonTemple.forge": 9,
}

B_ROW = struct.pack("<I", T_ROW)
B_COL = struct.pack("<I", T_COL)
B_PROP = struct.pack("<I", T_PROP_ELEM)
B_MATSEL = struct.pack("<I", T_MAT_SEL)
B_MAT_OVERRIDE = struct.pack("<I", T_MAT_OVERRIDE)
B_VISUAL = struct.pack("<I", T_VISUAL)
B_CLOTH = struct.pack("<I", T_CLOTH)
B_SKEL_COMP = struct.pack("<I", T_SKEL_COMP)
B_BONE = struct.pack("<I", T_BONE)
B_BIT = struct.pack("<I", T_BIT)
B_CM = struct.pack("<I", T_COMPILED_MESH)
B_MB = struct.pack("<I", T_MESH_BONE)


def _u32(b, off):
    return struct.unpack_from("<I", b, off)[0]


def _game_dir():
    from ac2editor import ac2install
    return ac2install.live_dir(GAME)


def _stamp(path):
    st = os.stat(path)
    return f"{st.st_size}_{int(st.st_mtime)}"


def _forges():
    d = _game_dir()
    names = [n for n in os.listdir(d)
             if n.endswith(".forge") and not n.startswith("DataPC_StreamedSounds") and n not in SKIP_FORGES]
    names.sort(key=lambda n: (FORGE_ORDER.get(n, 50), n))
    return [os.path.join(d, n) for n in names]


def _kind(name):
    n = name.strip()
    nu = n.upper()
    if nu.startswith("UCMA_ALTAIR"):
        return "Altair"
    if nu.startswith(("PRCM_", "PRCF_", "UCMA_SUIT_GUY")):
        return "present day"
    if "HORSE" in nu:
        return "horses"
    if nu.startswith(("CMMA_", "MMMA_")) or (
        nu.startswith("UCMA_") and any(w in nu for w in ("GUARD", "MERCENARY"))
    ):
        return "guards"
    if nu.startswith(("UCMA_ASSASSIN_", "AMMA_", "AMCA_", "ACMA_BUREAU_", "ANMA_")):
        return "assassins"
    if nu.startswith("UCMA_") and not any(w in nu for w in ("GARNIER_NURSE", "GARNIER_PATIENT", "JUBAIR_STUDENT")):
        return "unique"
    if nu.startswith(("ACFA_", "ACMA_", "ACXX_")):
        return "assassins"
    if nu.startswith(("CCFA_", "CCMA_", "CCFF_", "CCMF_", "CCMT_", "CCXX_",
                      "MCFA_", "MCMA_", "MCFF_", "MCMF_", "MCXX_", "MFCA_",
                      "CNFT_", "CNMA_", "CNMF_", "CNMT_", "MNFT_", "MNMA_", "MNMT_",
                      "UCMA_GARNIER_", "UCMA_JUBAIR_STUDENT", "GARNIER_PATIENT", "M52_S30_ROWER")):
        return "citizens"
    return "other"


# ------------------------------------------------------------------------------------------------ binary parsers --

def parse_table(body):
    """AC1 BuildTable / EntityBuilder body -> (col_diffuse, rows, tail):
    * col_diffuse: {col_id: (target_mat_uid, target_tpl_uid)} for TextureBase columns setting DiffuseTexture/DiffuseMap
    * rows: [(row_uid, weight, [(col, cls, 'ref', uid) | (col, cls, 'val', bytes)])]
    * tail: bytes after the rows (for EntityBuilder: <u32 next_col><u32 base_entity><u32 n_applied><u32...>)."""
    k = body.find(B_ROW)
    if k < 8:
        return {}, [], b""
    col_diffuse = {}
    cols_raw = body[9:k - 8]
    offs, p = [], 0
    while (p := cols_raw.find(B_COL, p)) >= 0:
        offs.append(p)
        p += 4
    for i, o in enumerate(offs):
        if o < 4:
            continue
        end = offs[i + 1] - 4 if i + 1 < len(offs) else len(cols_raw)
        seg = cols_raw[o - 4:end]
        if len(seg) < 29:
            continue
        ccls, _z, kind, _z2 = struct.unpack_from("<IHHI", seg, len(seg) - 12)
        if ccls != T_TEXBASE or kind != 0x1C:
            continue
        col_id = _u32(seg, len(seg) - 29)
        ph, q = [], 0
        while (q := seg.find(B_PROP, q)) >= 0:
            if q + 8 <= len(seg):
                ph.append(_u32(seg, q + 4))
            q += 4
        if not any(h in DIFFUSE_PROPS for h in ph):
            continue
        ms = seg.find(B_MATSEL)
        if ms >= 0 and ms + 16 <= len(seg):
            col_diffuse[col_id] = (_u32(seg, ms + 8), _u32(seg, ms + 12))
    n = _u32(body, k - 8)
    pos, rows = k - 4, []
    for _ in range(n):
        if pos + 21 > len(body):
            break
        uid, cls = struct.unpack_from("<II", body, pos)
        if cls != T_ROW:
            break
        weight, nc = struct.unpack_from("<fI", body, pos + 13)
        pos += 21
        cells = []
        for _ in range(nc):
            if pos + 12 > len(body):
                return col_diffuse, rows, b""
            col, ccls, _z, kind = struct.unpack_from("<IIHH", body, pos)
            if kind == 0x1C:
                if pos + 16 > len(body):
                    return col_diffuse, rows, b""
                cells.append((col, ccls, "ref", _u32(body, pos + 12)))
                pos += 16
            elif kind in CELL_VALUE:
                sz = CELL_VALUE[kind]
                if pos + 12 + sz > len(body):
                    return col_diffuse, rows, b""
                cells.append((col, ccls, "val", bytes(body[pos + 12:pos + 12 + sz])))
                pos += 12 + sz
            else:
                return col_diffuse, rows, b""
        rows.append((uid, weight, cells))
    return col_diffuse, rows, body[pos:]


def builder_tail(tail):
    """EntityBuilder tail -> (base_entity_uid, [applied_table_uids])."""
    if len(tail) < 12:
        return 0, []
    _nxt, base_uid, n_app = struct.unpack_from("<III", tail, 0)
    if n_app > 256 or 12 + 4 * n_app > len(tail):
        return base_uid, []
    return base_uid, [u for u in struct.unpack_from(f"<{n_app}I", tail, 12) if u]


def entity_parts(body, objs=None):
    """AC1 Entity body -> ([graphic_uids], {old_mat_uid: new_mat_uid}, [skeleton_uids]):
    * graphic_uids from Visual (0xEC658D29) and Cloth (0xE33044BA) components (<hash><0x01><uid>);
    * material swaps from MaterialOverride entries (<uid><0x49FCD7BF><old_mat><new_mat>);
    * skeleton_uids referenced inside SkeletonComponent (when objs is given)."""
    parts, seen = [], set()
    for pat in (B_VISUAL, B_CLOTH):
        p = 73
        while (p := body.find(pat, p)) >= 0:
            if p + 9 <= len(body) and body[p + 4] == 1:
                uid = _u32(body, p + 5)
                if uid and uid not in seen:
                    seen.add(uid)
                    parts.append(uid)
            p += 4
    swaps = {}
    p = 73
    while (p := body.find(B_MAT_OVERRIDE, p)) >= 0:
        if p + 12 <= len(body):
            old_m, new_m = struct.unpack_from("<II", body, p + 4)
            if old_m and new_m:
                swaps[old_m] = new_m
        p += 4
    skels, seen_s = [], set()
    if objs is not None:
        sc = body.find(B_SKEL_COMP, 73)
        if sc >= 0:
            hi = min(len(body) - 3, sc + 800)
            for off in range(sc + 4, hi):
                u = _u32(body, off)
                if u and u not in seen_s and objs.kind_of(u) == T_SKELETON:
                    seen_s.add(u)
                    skels.append(u)
    return parts, swaps, skels


def _lod_candidates(body):
    return [_u32(body, p + 4) for p in range(17, len(body) - 7) if _u32(body, p) == T_LOD_DESC]


def _quat_to_mat(x, y, z, w):
    import numpy as np
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def parse_skeleton(body):
    """AC1 Skeleton -> (root_bone_id, {bone_id: (P_global (3,), Q_global (3, 3))}) via forward kinematics over
    Bone parent pointers and BoneInitialTransforms LocalPosition / LocalRotation (child Skeletons like Altair_Head
    leave GlobalPosition unbaked on Bone[1], whereas LocalPosition/LocalRotation are always exact)."""
    import numpy as np
    bones, p = [], 9
    while (p := body.find(B_BONE, p)) >= 0:
        if p < 4 or p + 9 > len(body):
            break
        obj_uid = _u32(body, p - 4)
        bid = _u32(body, p + 4)
        ptag = body[p + 8]
        parent_uid = _u32(body, p + 9) if ptag == 2 and p + 13 <= len(body) else 0
        q = body.find(B_BIT, p + 8, p + 32)
        if q >= 0 and q + 68 <= len(body):
            lp = np.frombuffer(body[q + 36:q + 48], "<f4").astype(np.float64).copy()
            qx, qy, qz, qw = struct.unpack_from("<4f", body, q + 52)
            bones.append((obj_uid, bid, parent_uid, lp, _quat_to_mat(qx, qy, qz, qw)))
        p += 4
    if not bones:
        return None, {}
    by_obj, out = {}, {}
    for obj_uid, bid, parent_uid, lp, lq in bones:
        if parent_uid and parent_uid in by_obj:
            P0, Q0 = by_obj[parent_uid]
            P, Q = P0 + Q0 @ lp, Q0 @ lq
        else:
            P, Q = lp, lq
        by_obj[obj_uid] = (P, Q)
        out[bid] = (P, Q)
    return bones[0][1], out


def merge_skeletons(skels):
    """Merge a character's main and attachment Skeletons into one global rest-pose dict {bone_id: (P, Q)}."""
    skels = [s for s in skels if s[1]]
    if not skels:
        return {}
    skels.sort(key=lambda s: -len(s[1]))
    pose = dict(skels[0][1])
    rem = list(skels[1:])
    for _ in range(4):
        nxt = []
        for root_bid, bones in rem:
            if root_bid in pose:
                P0, Q0 = pose[root_bid]
                for bid, (P, Q) in bones.items():
                    pose.setdefault(bid, (P0 + Q0 @ P, Q0 @ Q))
            else:
                nxt.append((root_bid, bones))
        if len(nxt) == len(rem):
            break
        rem = nxt
    for _rb, bones in rem:
        for bid, pq in bones.items():
            pose.setdefault(bid, pq)
    return pose


def _mesh(body):
    """Decode AC1 Mesh (static 24-byte or skinned/cloth 32-byte) -> (verts f32, tris u32, uv f32, prim i32,
    mat_uids [int], skin dict|None) or error str."""
    import numpy as np
    hits, p = [], 9
    while (p := body.find(B_CM, p)) >= 0:
        if p + 44 <= len(body):
            sec, fmt, stride, vb, ib, wide, _, cnt, _, _ = struct.unpack_from("<10I", body, p + 4)
            if (fmt == 22 and stride in (24, 32) and vb > 0 and vb % stride == 0 and ib % 2 == 0 and wide == 0
                    and cnt > 0 and p + 44 + vb + ib + 20 * cnt <= p + 8 + sec <= len(body)):
                hits.append(p)
        p += 4
    if len(hits) != 1:
        return f"unknown AC1 mesh framing ({len(hits)} CompiledMesh hits)"
    cm = hits[0]
    _sec, _fmt, stride, vb, ib, _wide, _, cnt, _, _ = struct.unpack_from("<10I", body, cm + 4)
    start = cm + 44
    end = start + vb + ib
    nv = vb // stride
    if stride == 24:
        v = np.frombuffer(body[start:start + vb], "<i2").reshape(nv, 12)
        xyz = (v[:, :3].astype(np.float64) * np.abs(v[:, 3:4].astype(np.float64)) / (8 * 32767)).astype(np.float32)
        uv = v[:, 10:12].astype(np.float32) / 2048.0
    else:
        v = np.frombuffer(body[start:start + vb], "<i2").reshape(nv, 16)
        xyz = (v[:, :3].astype(np.float64) * (16.0 / 32767.0)).astype(np.float32)
        uv = v[:, 10:12].astype(np.float32) / 2048.0
    ix = np.frombuffer(body[start + vb:end], "<u2").astype(np.uint32)
    prims, ts, prim = [], [], []
    for j in range(cnt):
        typ, base, nvp, st, nt = struct.unpack_from("<5I", body, end + j * 20)
        if typ != 4 or st + nt * 3 > len(ix):
            return f"unsupported AC1 primitive type {typ}"
        prims.append((base, nvp))
        t = ix[st:st + 3 * nt].reshape(-1, 3)
        if t.size and int(t.max()) >= nv:
            return "invalid AC1 mesh index"
        keep = (t[:, 0] != t[:, 1]) & (t[:, 0] != t[:, 2]) & (t[:, 1] != t[:, 2])
        if keep.any():
            ts.append(t[keep])
            prim.append(np.full(int(keep.sum()), j, np.int32))
    if not ts:
        return "no triangles"
    mp = len(body) - 5 - 4 * cnt
    if mp < 4 or _u32(body, mp - 4) != cnt:
        return "unknown AC1 material list"
    mats = [_u32(body, mp + 4 * j) for j in range(cnt)]

    # Skinned mesh bones + per-submesh hardware-to-mesh bone palette
    skin = None
    if stride == 32:
        mbones = []
        k = body.find(B_MB, 9, cm)
        if k >= 17:
            nb = _u32(body, k - 8)
            if 0 < nb <= 256 and k - 4 + 76 * nb <= cm:
                for i in range(nb):
                    off = k - 4 + 76 * i
                    if _u32(body, off + 4) != T_MESH_BONE:
                        mbones = []
                        break
                    bid = _u32(body, off + 8)
                    mat = np.frombuffer(body[off + 12:off + 76], "<f4").reshape(4, 4).astype(np.float64)
                    mbones.append((bid, mat[:3, :3].copy(), mat[3, :3].copy()))
        if mbones:
            vraw = np.frombuffer(body[start:start + vb], np.uint8).reshape(nv, stride)
            hw = vraw[:, 24:28].astype(np.int64)
            wgt = vraw[:, 28:32].astype(np.float64) / 255.0
            pal_p = end + 2 * 20 * cnt
            idx_map = np.zeros((nv, 4), np.int64)
            pal_ok = True
            for base, nvp in prims:
                if pal_p + 7 > len(body) or body[pal_p:pal_p + 2] != b"\x03\x01":
                    pal_ok = False
                    break
                npal = body[pal_p + 2]
                if npal == 0 or pal_p + 7 + npal > len(body):
                    pal_ok = False
                    break
                pal = np.frombuffer(body[pal_p + 7:pal_p + 7 + npal], np.uint8).astype(np.int64)
                pal_p += 7 + npal
                sl = slice(base, base + nvp)
                idx_map[sl] = pal[np.clip(hw[sl], 0, npal - 1)]
            skin = dict(bones=mbones, index=idx_map if pal_ok else None, weight=wgt if pal_ok else None)
    return xyz, np.concatenate(ts), uv, np.concatenate(prim), mats, skin


def _skin_part(verts, skin, pose):
    """Skin a part onto the merged Skeleton pose -> posed (n, 3) float32, or None if bones are missing."""
    import numpy as np
    if skin is None or skin["index"] is None or not pose:
        return None
    v = np.asarray(verts, np.float64)
    idx, wgt = skin["index"], skin["weight"]
    out = np.zeros_like(v)
    tot = np.zeros(len(v))
    for bi, (bid, R, t) in enumerate(skin["bones"]):
        sel = (idx == bi) & (wgt > 0)
        rows = np.nonzero(sel.any(1))[0]
        if not len(rows):
            continue
        if bid not in pose:
            return None
        P, Q = pose[bid]
        wld = (v[rows] @ R + t) @ Q.T + P
        w = (wgt[rows] * sel[rows]).sum(1)
        out[rows] += wld * w[:, None]
        tot[rows] += w
    ok = tot > 1e-6
    if not ok.any():
        return None
    out[ok] /= tot[ok][:, None]
    out[~ok] = v[~ok]
    return out.astype(np.float32)


def _pose_parts(parts, skins, pose):
    """Skin every part that fits the merged Skeleton pose; fall back to exact MeshBone rigid alignment for any
    part whose bones aren't in the skeleton (no FAR threshold: AC1 MeshBone matrices are exact)."""
    import numpy as np
    posed_v = [_skin_part(p["verts"], sk, pose) for p, sk in zip(parts, skins)]
    any_skinned = any(v is not None for v in posed_v)

    # For any unskinned part, try matching a shared bone against the already-posed skeleton (exact rigid placement)
    # or against other parts' MeshBones.
    if any_skinned:
        for k, (p, sk) in enumerate(zip(parts, skins)):
            if posed_v[k] is not None or sk is None:
                continue
            shared = [(bid, R, t) for bid, R, t in sk["bones"] if bid in pose]
            if shared:
                # p_world = (v @ R + t) @ Q.T + P = v @ (R @ Q.T) + (t @ Q.T + P)
                bid, R, t = shared[0]
                P, Q = pose[bid]
                M = R @ Q.T
                d = t @ Q.T + P
                posed_v[k] = (np.asarray(p["verts"], np.float64) @ M + d).astype(np.float32)
        # Rotate +90 deg around Z: AC1 skeletons face +X (arms along Y), Studio camera looks from -Y (arms along X)
        for k, p in enumerate(parts):
            v = posed_v[k]
            if v is not None:
                p["verts"] = np.column_stack([v[:, 1], -v[:, 0], v[:, 2]]).astype(np.float32)
        return

    # Pure MeshBone rigid fallback (only when a character has no Skeleton at all)
    n = len(parts)
    bdicts = [{bid: (R, t) for bid, R, t in sk["bones"]} if sk else {} for sk in skins]
    tfs = [(np.eye(3), np.zeros(3)) for _ in range(n)]
    if n:
        first = max(range(n), key=lambda k: float(np.ptp(parts[k]["verts"][:, 2])) if len(parts[k]["verts"]) else 0.0)
        ref = dict(bdicts[first])
        todo = set(range(n)) - {first}
        while todo:
            k = max(todo, key=lambda j: (sum(1 for b in bdicts[j] if b in ref), -j))
            todo.discard(k)
            bones = bdicts[k]
            shared = [b for b in bones if b in ref]
            if shared and len(parts[k]["verts"]):
                rot = ref[shared[0]][0] @ bones[shared[0]][0].T
                if np.abs(rot - np.eye(3)).max() < 0.02:
                    rot = np.eye(3)
                d = np.median([ref[b][0] @ (bones[b][1] - ref[b][1]) for b in shared], axis=0)
                tfs[k] = (rot, d)
            rot, d = tfs[k]
            for b, (R, t) in bones.items():
                ref.setdefault(b, (rot @ R, t - (R.T @ rot.T @ d)))
    for p, (rot, d) in zip(parts, tfs):
        p["verts"] = (np.asarray(p["verts"], np.float64) @ rot.T + d).astype(np.float32)


# ------------------------------------------------------------------------------------------------ the index --

def forge_index(path, log=print):
    """-> dict(builders [(name, uid)], entities [(name, uid)], where {uid: (record_index, kind)}) of one AC1 forge."""
    out = os.path.join(CACHE, f"ac1_{os.path.basename(path)}_{_stamp(path)}_v{INDEX_VERSION}.pkl")
    if os.path.exists(out):
        with open(out, "rb") as fh:
            return pickle.load(fh)
    from forge import Forge
    t0 = time.time()
    builders, entities, where = [], [], {}
    with Forge(path) as forge:
        for i, rec in enumerate(forge.records):
            if rec.name == "GlobalMetaFile":
                continue
            try:
                rs = ac1_native.rows(ac1_native.decode_chunked(forge.read(rec)))
            except Exception:  # noqa: BLE001
                continue
            for r in rs:
                if r.uid is None or r.kind not in INDEXED:
                    continue
                oid = int.from_bytes(r.uid, "little")
                if oid not in where:
                    where[oid] = (i, r.kind)
                    if r.kind == T_BUILDER:
                        builders.append((r.name, oid))
                    elif (r.kind == T_ENTITY and len(r.body) > 73
                          and r.body.find(B_SKEL_COMP, 73) >= 0 and r.body.find(B_VISUAL, 73) >= 0):
                        entities.append((r.name, oid))
    res = dict(builders=builders, entities=entities, where=where)
    os.makedirs(CACHE, exist_ok=True)
    with open(out + ".tmp", "wb") as fh:
        pickle.dump(res, fh)
    os.replace(out + ".tmp", out)
    log(f"characters: {os.path.basename(path)}: {len(builders)} builders, {len(entities)} entities ({time.time() - t0:.0f} s)")
    return res


class _Objects:
    """AC1 objects by uid, from the character's forge then DataPC_Common.forge and DataPC.forge."""

    def __init__(self, forge_name, log=print):
        d = _game_dir()
        names = [forge_name]
        for shared in ("DataPC_Common.forge", "DataPC.forge"):
            if shared not in names and os.path.exists(os.path.join(d, shared)):
                names.append(shared)
        self.forges = [os.path.join(d, n) for n in names]
        self.indexes = [forge_index(p, log=log) for p in self.forges]
        self.records = {}

    def _record(self, k, i):
        key = (k, i)
        if key not in self.records:
            from forge import Forge
            with Forge(self.forges[k]) as forge:
                rs = ac1_native.rows(ac1_native.decode_chunked(forge.read(forge.records[i])))
            self.records[key] = {int.from_bytes(r.uid, "little"): (r.name, r.kind, r.body)
                                 for r in rs if r.uid is not None}
        return self.records[key]

    def get(self, uid):
        if not uid:
            return None
        for k, ix in enumerate(self.indexes):
            w = ix["where"].get(uid)
            if w is not None:
                return self._record(k, w[0]).get(uid)
        return None

    def kind_of(self, uid):
        for ix in self.indexes:
            w = ix["where"].get(uid)
            if w is not None:
                return w[1]
        return None


# ------------------------------------------------------------------------------------------------ walking a look --

class _Look:
    def __init__(self, objs, rows):
        self.objs, self.want = objs, rows
        self.tables, self.parts, self.skels, self.seen = {}, [], [], set()
        self.base_entities = []
        self.mat_tex, self.tpl_tex = {}, {}

    def visual(self, uid, depth=0):
        got = self.objs.get(uid)
        if got is None or depth > 6 or any(w in got[0].upper() for w in NOT_LOOKS):
            return False
        col_diff, rows, _tail = parse_table(got[2])
        for _u, _w, cells in rows:
            for col, cls, how, ref in cells:
                if how != "ref" or not ref:
                    continue
                if cls == T_GRAPHIC:
                    return True
                if cls == T_TEXBASE and col in col_diff:
                    return True
                if cls in (T_TABLE, T_BUILDER) and self.visual(ref, depth + 1):
                    return True
        return False

    def walk(self, uid, depth=0):
        if uid in self.seen or depth > 12:
            return
        self.seen.add(uid)
        got = self.objs.get(uid)
        if got is None:
            return
        name, kind, body = got
        if any(w in name.upper() for w in NOT_LOOKS):
            return
        col_diff, rows, tail = parse_table(body)
        applied = []
        if kind == T_BUILDER:
            base_uid, applied = builder_tail(tail)
            if base_uid:
                self.base_entities.append((name, base_uid))
        if rows:
            default = max(range(len(rows)), key=lambda k: (rows[k][1], -k))
            pick = int(self.want.get(name, default))
            pick = pick if 0 <= pick < len(rows) else default
            if len(rows) > 1 and self.visual(uid):
                self.tables[name] = dict(
                    rows=[dict(row=k, label=self._label(r, col_diff),
                               parts=sum(1 for c in r[2] if c[2] == "ref" and c[1] == T_GRAPHIC and c[3]))
                          for k, r in enumerate(rows)],
                    row=pick, default=default)
            for col, cls, how, ref in rows[pick][2]:
                if how != "ref" or not ref:
                    continue
                if cls == T_GRAPHIC:
                    self.parts.append((name, ref))
                elif cls == T_SKELETON:
                    self.skels.append(ref)
                elif cls == T_TEXBASE and col in col_diff:
                    mat_u, tpl_u = col_diff[col]
                    if mat_u:
                        self.mat_tex[mat_u] = ref
                    elif tpl_u:
                        self.tpl_tex[tpl_u] = ref
                elif cls in (T_TABLE, T_BUILDER):
                    self.walk(ref, depth=depth + 1)
        for t in applied:
            self.walk(t, depth=depth + 1)

    def _label(self, row, col_diff):
        names = []
        for col, cls, how, ref in row[2]:
            if how == "ref" and ref and (cls in (T_GRAPHIC, T_TABLE, T_BUILDER) or (cls == T_TEXBASE and col in col_diff)):
                got = self.objs.get(ref)
                if got:
                    names.append(got[0])
        w = f"{100 * row[1]:.0f}%"
        return (", ".join(names[:3]) or "(no parts)") + f"  ({w})"


def _resolve_parts(objs, kind, uid, rows=None):
    """-> (parts [(slot, graphic_uid)], tables dict, mat_swaps dict, mat_tex dict, tpl_tex dict, skel_uids [int])."""
    parts, seen_refs, skels, seen_sk = [], set(), [], set()
    mat_swaps, mat_tex, tpl_tex, tables = {}, {}, {}, {}

    def add_skel(su):
        if su and su not in seen_sk and objs.kind_of(su) == T_SKELETON:
            seen_sk.add(su)
            skels.append(su)

    if kind == "builder":
        look = _Look(objs, rows or {})
        look.walk(uid)
        tables, mat_tex, tpl_tex = look.tables, look.mat_tex, look.tpl_tex
        for _slot, euid in look.base_entities:
            egot = objs.get(euid)
            if egot is None:
                continue
            ep, sw, es = entity_parts(egot[2], objs)
            mat_swaps.update(sw)
            for su in es:
                add_skel(su)
            for ref in ep:
                if ref not in seen_refs and objs.kind_of(ref) in (T_LOD, T_MESH):
                    seen_refs.add(ref)
                    parts.append((egot[0], ref))
        for su in look.skels:
            add_skel(su)
        for slot, ref in look.parts:
            if ref not in seen_refs and objs.kind_of(ref) in (T_LOD, T_MESH):
                seen_refs.add(ref)
                parts.append((slot, ref))
    else:
        egot = objs.get(uid)
        if egot is not None:
            ep, mat_swaps, es = entity_parts(egot[2], objs)
            for su in es:
                add_skel(su)
            for ref in ep:
                if ref not in seen_refs and objs.kind_of(ref) in (T_LOD, T_MESH):
                    seen_refs.add(ref)
                    parts.append((egot[0], ref))
    return parts, tables, mat_swaps, mat_tex, tpl_tex, skels


def _has_mesh(objs, ref):
    got = objs.get(ref)
    if got is None:
        return False
    if got[1] == T_MESH:
        return True
    if got[1] == T_LOD:
        return any(objs.kind_of(c) == T_MESH for c in _lod_candidates(got[2]))
    return False


# ------------------------------------------------------------------------------------------------ personas --

def personas(log=print):
    """-> [dict(id, name, internal, kit, game, group, forge, uid, char_kind)]: every AC1 character (EntityBuilders
    and standalone character Entities), once by name, cached."""
    forges = _forges()
    if not forges:
        raise FileNotFoundError("no AC1 .forge archives found")
    key = "_".join(_stamp(p) for p in forges)
    out = os.path.join(CACHE, f"personas_{GAME}_{zlib.crc32(key.encode()):08x}_v{VERSION}.json")
    if os.path.exists(out):
        with open(out, encoding="utf-8") as fh:
            return json.load(fh)
    found_eb, found_ent = {}, {}
    for p in forges:
        ix = forge_index(p, log=log)
        fn = os.path.basename(p)
        for name, uid in ix["builders"]:
            if "(do not use)" in name.lower() or name.startswith("Accessory_"):
                continue
            found_eb.setdefault(name.strip(), []).append((fn, uid))
        for name, uid in ix["entities"]:
            nm = name.strip()
            if nm.startswith(CHAR_ENTITY_PREFIXES):
                found_ent.setdefault(nm, []).append((fn, uid))

    objs_cache = {}
    def get_objs(fn):
        o = objs_cache.get(fn)
        if o is None:
            o = objs_cache[fn] = _Objects(fn, log=log)
        return o

    rows, used_base_uids, seen_names, left = [], set(), set(), 0
    for name, where in found_eb.items():
        for fn, uid in where:
            o = get_objs(fn)
            got = o.get(uid)
            if got is not None:
                _cd, _rw, tail = parse_table(got[2])
                bu, _ap = builder_tail(tail)
                if bu:
                    used_base_uids.add(bu)
            parts, _t, _sw, _mt, _tt, _sk = _resolve_parts(o, "builder", uid)
            if any(_has_mesh(o, ref) for _, ref in parts):
                rows.append(dict(name=name, internal=name, kit=True, game=GAME, uid=uid, forge=fn,
                                 char_kind="builder", group=f"AC1: {_kind(name)} (read only)"))
                seen_names.add(name.lower())
                break
        else:
            left += 1

    for name, where in found_ent.items():
        if name.lower() in seen_names:
            continue
        if any(uid in used_base_uids for _, uid in where):
            continue
        for fn, uid in where:
            o = get_objs(fn)
            parts, _t, _sw, _mt, _tt, _sk = _resolve_parts(o, "entity", uid)
            if any(_has_mesh(o, ref) for _, ref in parts):
                rows.append(dict(name=name, internal=name, kit=True, game=GAME, uid=uid, forge=fn,
                                 char_kind="entity", group=f"AC1: {_kind(name)} (read only)"))
                seen_names.add(name.lower())
                break
        else:
            left += 1

    g_order = {"Altair": 0, "unique": 1, "assassins": 2, "present day": 3,
               "guards": 4, "citizens": 5, "horses": 6, "other": 7}
    rows.sort(key=lambda r: (g_order.get(_kind(r["name"]), 9), r["group"], r["name"].lower()))
    for k, r in enumerate(rows):
        r["id"] = FIRST_ID + k
    os.makedirs(CACHE, exist_ok=True)
    with open(out + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)
    os.replace(out + ".tmp", out)
    log(f"characters: {len(rows)} AC1 characters in {len(forges)} archives ({left} without parts left out)")
    return rows


# ------------------------------------------------------------------------------------------------ textures --

def _resolve_texmap(objs, uid):
    """TextureMapSpec or TextureMap uid -> (name, uid, body) of the TextureMap, or None."""
    got = objs.get(uid)
    if got is None:
        return None
    if got[1] == T_TEXSPEC:
        target = ac1_native.texture_spec_target(got[2])
        if not target:
            return None
        tuid = int.from_bytes(target, "little")
        got = objs.get(tuid)
        if got is None or got[1] != T_TEXMAP:
            return None
        return got[0], tuid, got[2]
    if got[1] == T_TEXMAP:
        return got[0], uid, got[2]
    return None


def _write_dds(tmap, folder):
    if tmap is None:
        return None
    _name, tuid, body = tmap
    path = os.path.join(folder, f"{tuid:08x}.dds")
    if not os.path.exists(path):
        raw = ac1_native.dds(body)
        if raw is None:
            return None
        os.makedirs(folder, exist_ok=True)
        with open(path + ".tmp", "wb") as fh:
            fh.write(raw)
        os.replace(path + ".tmp", path)
    return path


def _texture(objs, mat_uid, folder, mat_swaps, mat_tex, tpl_tex):
    """AC1 Material -> (its name, its diffuse map's DDS path or None)."""
    mat_uid = mat_swaps.get(mat_uid, mat_uid)
    got = objs.get(mat_uid)
    if got is None or got[1] != T_MATERIAL or len(got[2]) < 17:
        return None, None
    mname, _k, mbody = got
    tpl_uid = _u32(mbody, 9)
    if mat_uid in mat_tex:
        p = _write_dds(_resolve_texmap(objs, mat_tex[mat_uid]), folder)
        if p:
            return mname, p
    ts_uid = _u32(mbody, 13)
    ts = objs.get(ts_uid) if ts_uid else None
    tmaps = []
    if ts is not None and ts[1] == T_TEXSET and len(ts[2]) >= 45:
        for off in range(9, 45, 4):
            ru = _u32(ts[2], off)
            tm = _resolve_texmap(objs, ru) if ru else None
            if tm is not None:
                tmaps.append(tm)
    pick = next((m for m in tmaps if "diffuse" in m[0].lower()), None)
    if pick is None and tmaps:
        first = tmaps[0]
        if not any(w in first[0].lower() for w in ("normal", "specular", "bump", "height", "mask")):
            pick = first
    if pick is not None:
        p = _write_dds(pick, folder)
        if p:
            return mname, p
    inline = []
    for off in range(17, len(mbody) - 3):
        u = _u32(mbody, off)
        k = objs.kind_of(u)
        if k in (T_TEXSPEC, T_TEXMAP):
            tm = _resolve_texmap(objs, u)
            if tm is not None:
                inline.append(tm)
    pick = next((m for m in inline if "diffuse" in m[0].lower()), None) or next(
        (m for m in inline if not any(w in m[0].lower() for w in ("normal", "specular", "blood", "mask"))), None)
    if pick is not None:
        p = _write_dds(pick, folder)
        if p:
            return mname, p
    if tpl_uid in tpl_tex:
        p = _write_dds(_resolve_texmap(objs, tpl_tex[tpl_uid]), folder)
        if p:
            return mname, p
    return mname, None


# ------------------------------------------------------------------------------------------------ a character --

def character(pid, rows=None, log=print):
    """-> charview.character's dict for an AC1 character (read only: readonly=True)."""
    import numpy as np
    t0 = time.time()
    who = next((p for p in personas(log=log) if p["id"] == pid), None)
    if who is None:
        raise ValueError(f"no AC1 character {pid}")
    rows = {k: int(v) for k, v in (rows or {}).items()}
    sig = zlib.crc32(json.dumps(rows, sort_keys=True).encode())
    safe = "".join(c if c.isalnum() or c in " _-." else "_" for c in who["name"]).strip() or f"ac1_{pid}"
    folder = os.path.join(CACHE, GAME, safe)
    res = os.path.join(folder, f"character_{sig:08x}_v{VERSION}.json")
    if os.path.exists(res):
        with open(res, encoding="utf-8") as fh:
            return json.load(fh)
    objs = _Objects(who["forge"], log=log)
    raw_parts, tables, mat_swaps, mat_tex, tpl_tex, skel_uids = _resolve_parts(
        objs, who.get("char_kind", "builder"), who["uid"], rows)
    skels = []
    for su in skel_uids:
        sg = objs.get(su)
        if sg is not None and sg[1] == T_SKELETON:
            skels.append(parse_skeleton(sg[2]))
    pose = merge_skeletons(skels)
    parts, textures, tex_index, info, skins = [], [], {}, [], []
    tex_folder = os.path.join(CACHE, GAME, "textures")
    for slot, ref in raw_parts:
        obj = objs.get(ref)
        if obj is None:
            continue
        if obj[1] == T_LOD:
            muid = next((c for c in _lod_candidates(obj[2]) if objs.kind_of(c) == T_MESH), None)
            mesh = objs.get(muid) if muid else None
        elif obj[1] == T_MESH:
            mesh = obj
        else:
            continue
        if mesh is None:
            continue
        got = _mesh(mesh[2])
        if isinstance(got, str):
            log(f"characters: {obj[0]}: {got}")
            continue
        verts, tris, uv, prim, mats, skin = got
        names, part_tex = [], []
        for m in mats:
            mname, path = _texture(objs, m, tex_folder, mat_swaps, mat_tex, tpl_tex) if m else (None, None)
            if path and path not in tex_index:
                tex_index[path] = len(textures)
                textures.append(path)
            names.append((mname or "(no material)", tex_index.get(path, -1)))
            if path:
                part_tex.append(os.path.basename(path))
        prim = np.asarray(prim)
        tri_mat = np.clip(prim, 0, max(len(names) - 1, 0)) if names else np.zeros(len(tris), np.int64)
        if not names:
            names = [("(no material)", -1)]
        skins.append(skin)
        parts.append(dict(name=obj[0].strip(), verts=verts, uv=uv, tris=tris, tri_mat=tri_mat, mats=names))
        info.append(dict(slot=slot.strip(), row=tables.get(slot, {}).get("row", 0), file=obj[0].strip(), table=slot,
                         triangles=int(len(tris)), textures=part_tex))
    if not parts:
        raise ValueError(f"{who['name']}: no parts found")
    _pose_parts(parts, skins, pose)
    os.makedirs(folder, exist_ok=True)
    scene = os.path.join(folder, f"character_{sig:08x}_v{VERSION}.ac3s")
    import charview
    charview._write_scene(scene, parts, textures)
    out = dict(scene=scene, parts=info, part_names=[p["file"] for p in info], part_slots=[p["slot"] for p in info],
               tables={k: v["rows"] for k, v in tables.items()}, table_order=list(tables),
               rows={k: v["row"] for k, v in tables.items()}, triangles=sum(p["triangles"] for p in info),
               textures=len(textures), seconds=round(time.time() - t0, 1), build=who["forge"], readonly=True,
               game=GAME, weapon=None, colour_edit=None)
    with open(res + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    os.replace(res + ".tmp", res)
    log(f"characters: {who['name']}: {len(parts)} parts, {out['triangles']} triangles ({out['seconds']} s)")
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "personas":
        for r in personas():
            print(r["id"], r["group"], r["name"], r["forge"])
    elif len(a) >= 2 and a[0] == "character":
        r = character(int(a[1]), json.loads(a[2]) if len(a) > 2 else None)
        print(json.dumps({k: v for k, v in r.items() if k != "parts"}, indent=1)[:3000])
        for p in r["parts"]:
            print(f"  {p['slot']:40s} {p['file']:40s} {p['triangles']:6d} {p['textures']}")
    else:
        print(__doc__)
