"""The singleplayer games' characters (Brotherhood, Revelations, AC2, AC1), read only, for the Characters workspace:
charview.py's answers (personas, character) for a singleplayer character. Brotherhood, Revelations and AC2 use the
same schema-decoded objects (gameread); AC1 delegates to ac1_chars.py (direct binary readers on Forge v25 LZO1X).

A character is an EntityBuilder (CR_E_Militia, CR_F_Rich, Ezio's...): a base Entity, then the BuildTables it applies
in order (its 0x83EB0717 list: CR_E_Militia_Visuel, ACR_M_Heads_ToughAndMean, ACR_Eyes color, Guards_FamiliyColors,
the AI's tables, Size_Male...), and rows of its own when it is a table itself (CR_F_Rich: a row per sub-builder,
CR_F_Rich_f_A..., weighted). Each table is rows of cells; the game picks a row by its weight (its RowSelector fixes
some: the guards' faction colours), and each cell sets a column: a GraphicObject (a LODSelector: the part), a
Skeleton, a TextureMap, a colour (16 bytes), or another BuildTable (followed the same way). A table's record holds
its parts' meshes, materials and textures (ACR_M_Heads_ToughAndMean: 22 heads, their skeletons, LOD0-3, maps).

The cells aren't in the schema (the codec reads a BuildRow's Table and Weight only): rows_of reads them from the
bytes - a row is <uid><BuildRow><01 table><f32 weight><u32 cells>, a cell <u32 column><u32 class><u16 0><u16 kind>
then by its kind (the property's type): 0x1C <u16 1><u32 object>; 0x00 1 byte; 0x06, 0x07, 0x0A, 0x19 4 bytes; 0x12
<u8><u32> (a link); 0x0D, 0x0E 16 bytes (a colour); 0x16 (an object: only in the sound tables) isn't read - a table
with one reads as no rows.

Shown: each part's LOD0 mesh in its bind pose (vertex format 0: q x 10 / 32767), moved into the character's frame
where it is modelled elsewhere (offsets: the bones' inverse binds), its diffuse map; the colours
(skin, eyes, the family's) aren't applied, the AI's tables aren't followed. The Look lists the tables with more than
one row that hold parts: a row chosen there is drawn instead of the game's (the heaviest, or the RowSelector's).

    python studio/engine/sp_chars.py personas
    python studio/engine/sp_chars.py character <id> [rows json]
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
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ac3editor.workspace import WORK  # noqa: E402

VERSION = 9
FIRST_ID = 1_000_000                                # (the Characters workspace's ids: AC3MP's personas are below)
GAME_IDS = {"ACB": 1_000_000, "ACR": 2_000_000, "AC2": 3_000_000, "AC1": 4_000_000}   # (each game's: game_of_id)
CACHE = os.path.join(WORK, "cache", "studio", "chars", "sp")


def _h(name):
    return zlib.crc32(name.encode("latin-1"))


T_BUILDER, T_TABLE, T_ROW = _h("EntityBuilder"), _h("BuildTable"), 0x348B28D6
T_GRAPHIC, T_SKELETON = _h("GraphicObject"), _h("Skeleton")
T_LOD, T_MESH, T_MATERIAL, T_TEXSET, T_TEXMAP = (_h(n) for n in ("LODSelector", "Mesh", "Material", "TextureSet",
                                                                 "TextureMap"))
INDEXED = {T_BUILDER, T_TABLE, T_LOD, T_MESH, T_MATERIAL, T_TEXSET, T_TEXMAP}
APPLIED, SELECTOR, SELECTION, SEL_ROW = "0x83EB0717", "0xBE2F95E0", "0x4C722EA0", "0x130EF17D"
NOT_LOOKS = ("_AI_", "ANIM", "VOICE", "FOLEY", "COLLISIONLAYER", "SIZE_")      # (tables not followed: no parts)
CELL_VALUE = {0x00: 1, 0x06: 4, 0x07: 4, 0x0A: 4, 0x0D: 16, 0x0E: 16, 0x12: 5, 0x19: 4}   # (by kind: its bytes)
GAMES = {"ACB": ("Brotherhood", lambda n: n == "DataPC.forge" or n.startswith("DataPC_ACR_")),
         "ACR": ("Revelations", lambda n: n == "DataPC.forge" or n.startswith(("DataPC_ACFE_", "DataPC_LGS_", "DataPC_EXO_"))),
         "AC2": ("AC2", lambda n: n.startswith("DataPC") and n not in ("DataPC_TitleScreen.forge",)
                 and not n.startswith("DataPC_extra"))}
KINDS = {                                           # (a name's start -> its kind, by game)
    "ACB": (("_Ezio", "Ezio"), ("CR_E_", "guards"), ("CR_Horse", "horses"), ("CR_C_", "courtesans"),
            ("CR_T_", "thieves"), ("CR_M_", "mercenaries"), ("CR_U_", "unique"), ("CR_G_", "gameplay"), ("CR_", "citizens")),
    "ACR": (("_CC_U_Ezio", "Ezio"), ("_CC_E_", "guards"), ("_CC_C_", "citizens"), ("_CC_G_", "gameplay"),
            ("_CC_U_", "unique"), ("_CC_MP_", "multiplayer personas"), ("_CC_", "other")),
    "AC2": (("CU_Ezio", "Ezio"), ("CE_", "guards"), ("CC_", "courtesans"), ("CT_", "thieves"), ("CM_", "mercenaries"),
            ("CU_", "unique"), ("CG_", "gameplay"), ("CF_", "citizens"), ("CS_", "citizens"), ("CV_", "citizens")),
}


def rows_of(body):
    """A BuildTable's or EntityBuilder's body -> [(row uid, weight, [(column, class, "ref", uid) | (column, class,
    "val", bytes)])] (the module's doc)."""
    k = body.find(struct.pack("<I", T_ROW))
    if k < 8:
        return []
    n = struct.unpack_from("<I", body, k - 8)[0]
    p, out = k - 4, []
    for _ in range(n):
        if p + 21 > len(body):
            break
        uid, cls = struct.unpack_from("<II", body, p)
        if cls != T_ROW:
            break
        weight, nc = struct.unpack_from("<fI", body, p + 13)
        p += 21
        cells = []
        for _ in range(nc):
            col, ccls, _z, kind = struct.unpack_from("<IIHH", body, p)
            if kind == 0x1C:
                cells.append((col, ccls, "ref", struct.unpack_from("<I", body, p + 14)[0]))
                p += 18
            elif kind in CELL_VALUE:
                cells.append((col, ccls, "val", bytes(body[p + 12:p + 12 + CELL_VALUE[kind]])))
                p += 12 + CELL_VALUE[kind]
            else:
                raise ValueError(f"a cell of kind 0x{kind:X} at {p}")
        out.append((uid, weight, cells))
    return out


def _rows(body):
    try:
        return rows_of(body)
    except (ValueError, struct.error):
        return []


# ------------------------------------------------------------------------------------------------ the index --

def _game_dir(game):
    from ac2editor import ac2install
    return ac2install.live_dir(game)


def _stamp(path):
    st = os.stat(path)
    return f"{st.st_size}_{int(st.st_mtime)}"


def _forges(game):
    d = _game_dir(game)
    want = GAMES[game][1]
    names = sorted(n for n in os.listdir(d) if n.endswith(".forge") and want(n))
    names.sort(key=lambda n: (n not in ("DataPC_ACR_Rome.forge", "DataPC_Firenze.forge"), n != "DataPC.forge", n))
                                                    # (Rome's, Florence's first: the most)
    return [os.path.join(d, n) for n in names]


def forge_index(path, log=print):
    """-> dict(builders [(name, uid)], where {uid: (record index, type)}) of one forge, cached by its size and time."""
    out = os.path.join(CACHE, f"{os.path.basename(path)}_{_stamp(path)}_v{VERSION}.pkl")
    if os.path.exists(out):
        with open(out, "rb") as fh:
            return pickle.load(fh)
    from ac2editor import ac2data as D
    from forge import Forge
    t0 = time.time()
    builders, where = [], {}
    with Forge(path) as forge:
        for i, rec in enumerate(forge.records):
            if rec.name == "GlobalMetaFile":
                continue
            d, first = D.decompress_record(forge.read(rec))
            if d is None:
                continue
            for oid, name, kind, _body in D.walk_record(d, first):
                if kind in INDEXED and oid not in where:
                    where[oid] = (i, kind)
                    if kind == T_BUILDER:
                        builders.append((name, oid))
    res = dict(builders=builders, where=where)
    os.makedirs(CACHE, exist_ok=True)
    with open(out + ".tmp", "wb") as fh:
        pickle.dump(res, fh)
    os.replace(out + ".tmp", out)
    log(f"characters: {os.path.basename(path)}: {len(builders)} characters ({time.time() - t0:.0f} s)")
    return res


def _kind(game, name):
    n = name.strip()
    return next((k for pre, k in KINDS[game] if n.startswith(pre) or (pre[0] == "_" and pre in n)), "other")


def game_of_id(pid):
    return max((g for g, first in GAME_IDS.items() if pid >= first), key=GAME_IDS.get, default=None)


def personas(game="ACB", log=print):
    """-> [dict(id, name, internal, kit, game, group, forge)]: every character of the game's maps, once (by name; the
    first map whose copy gives parts: Rome, then DataPC.forge, then the others by name)."""
    if game == "AC1":
        import ac1_chars
        return ac1_chars.personas(log=log)
    forges = _forges(game)
    from ac2editor import gameread
    gameread.worlds_for(forges[0])                  # (AC2's schema first: a wrapped exe stops here, nothing read)
    key = "_".join(_stamp(p) for p in forges)
    out = os.path.join(CACHE, f"personas_{game}_{zlib.crc32(key.encode()):08x}_v{VERSION}_l2.json")
    if os.path.exists(out):
        with open(out, encoding="utf-8") as fh:
            return json.load(fh)
    found = {}                                       # (name -> [(forge, uid)] in the forges' order)
    for p in forges:
        for name, uid in forge_index(p, log=log)["builders"]:
            found.setdefault(name, []).append((os.path.basename(p), uid))
    objs, rows, left = {}, [], 0
    for name, where in found.items():                # (the first copy whose tables give parts: leftovers - AC2's
        for forge, uid in where:                     # builders in Revelations, their tables gone - aren't listed)
            o = objs.get(forge) or objs.setdefault(forge, _Objects(game, forge, log=log))
            look = _Look(o, {})
            look.walk(uid)
            if look.parts:
                rows.append(dict(name=name.strip(), internal=name, kit=True, game=game, uid=uid, forge=forge,
                                 group=f"{GAMES[game][0]}: {_kind(game, name)} (read only)"))
                break
        else:
            left += 1
    rows.sort(key=lambda r: (r["group"], r["name"].lower()))
    for k, r in enumerate(rows):
        r["id"] = GAME_IDS[game] + k
    os.makedirs(CACHE, exist_ok=True)
    with open(out + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)
    os.replace(out + ".tmp", out)
    log(f"characters: {len(rows)} {GAMES[game][0]} characters in {len(forges)} archives ({left} without parts left out)")
    return rows


# ------------------------------------------------------------------------------------------------ the objects --

class _Objects:
    """Objects by uid, from the character's forge then DataPC.forge (the records read once)."""

    def __init__(self, game, forge_name, log=print):
        d = _game_dir(game)
        names = [forge_name] + ([] if forge_name == "DataPC.forge" else ["DataPC.forge"])
        self.forges = [os.path.join(d, n) for n in names]
        self.indexes = [forge_index(p, log=log) for p in self.forges]
        self.records = {}
        from ac2editor import gameread
        self.codec = gameread.worlds_for(self.forges[0]).codec     # (Revelations', AC2's: Brotherhood's field names)

    def _record(self, k, i):
        key = (k, i)
        if key not in self.records:
            from ac2editor import ac2data as D
            from forge import Forge
            from ac2editor import templates
            with Forge(self.forges[k]) as forge:
                d, first = D.decompress_record(forge.read(forge.records[i]))
            self.records[key] = {r[0]: (r[1], r[2], bytes(d[r[5] - 10:r[3] + r[4]]))
                                 for r in templates.raw_objects(d, first)}
        return self.records[key]

    def _find(self, uid):
        for k, ix in enumerate(self.indexes):
            w = ix["where"].get(uid)
            if w is not None:
                return self._record(k, w[0]).get(uid)
        return None

    def get(self, uid):
        """-> (name, type, body) - body as walk_record gives it (after the name) - or None."""
        got = self._find(uid)
        return None if got is None else got[:3]

    def tree(self, uid):
        """-> the object decoded (Brotherhood's codec) or None."""
        got = self._find(uid)
        if got is None:
            return None
        for body in (got[2], got[2][:-4]):           # (Revelations' meshes: a u32 after what its schema reads)
            try:
                return self.codec.decode(body).obj
            except Exception:  # noqa: BLE001
                continue
        return None


# ------------------------------------------------------------------------------------------------ a character --

class _Look:
    def __init__(self, objs, rows):
        self.objs, self.want = objs, rows
        self.tables, self.parts, self.fixed, self.seen = {}, [], {}, set()

    def _selector(self, uid):
        """The builder's RowSelector {table uid: row} and the tables it applies."""
        from ac2editor import npcview as V
        tree = self.objs.tree(uid)
        if tree is None:
            return {}, []
        fixed = {}
        for sel in V._many(tree.fields.get(SELECTOR)):
            for s in V._many(V._obj(sel).fields.get(SELECTION) if V._obj(sel) is not None else None):
                s = V._obj(s)
                if s is None:
                    continue
                row = s.fields.get(SEL_ROW)
                if isinstance(row, (bytes, bytearray)) and len(row) == 4:
                    fixed[V._uid(s.fields.get("Table"))] = struct.unpack("<I", row)[0]
        applied = [V._uid(x) for x in V._many(tree.fields.get(APPLIED))]
        return fixed, [u for u in applied if u]

    def visual(self, uid, depth=0):
        """Whether a table's rows hold parts (directly, or in the tables they name)."""
        got = self.objs.get(uid)
        if got is None or depth > 6 or any(w in got[0].upper() for w in NOT_LOOKS):
            return False
        for _u, _w, cells in _rows(got[2]):
            for _c, cls, how, ref in cells:
                if how == "ref" and cls == T_GRAPHIC:
                    return True
                if how == "ref" and cls in (T_TABLE, T_BUILDER) and self.visual(ref, depth + 1):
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
        applied = []
        if kind == T_BUILDER:
            fixed, applied = self._selector(uid)
            self.fixed.update(fixed)
        rows = _rows(body)
        if rows:
            default = self.fixed.get(uid)
            if default is None or default >= len(rows):
                default = max(range(len(rows)), key=lambda k: (rows[k][1], -k))
            pick = int(self.want.get(name, default))
            pick = pick if 0 <= pick < len(rows) else default
            if len(rows) > 1 and self.visual(uid):
                self.tables[name] = dict(rows=[dict(row=k, label=self._label(r, k), parts=sum(
                    1 for c in r[2] if c[2] == "ref" and c[1] == T_GRAPHIC)) for k, r in enumerate(rows)],
                    row=pick, default=default)
            for col, cls, how, ref in rows[pick][2]:
                if how != "ref":
                    continue
                if cls == T_GRAPHIC:
                    self.parts.append((name, ref))
                elif cls in (T_TABLE, T_BUILDER):
                    self.walk(ref, depth=depth + 1)
        for t in applied:
            self.walk(t, depth=depth + 1)

    def _label(self, row, k):
        names = []
        for _c, cls, how, ref in row[2]:
            if how == "ref" and cls in (T_GRAPHIC, T_TABLE, T_BUILDER):
                got = self.objs.get(ref)
                if got:
                    names.append(got[0])
        w = f"{100 * row[1]:.0f}%"
        return (", ".join(names[:3]) or "(no parts)") + f"  ({w})"


SKIN_SCALE = {"AC2": 16.0}     # (m per 32767 of a skinned vertex: 10 in Brotherhood and Revelations, 16 in AC2 - the
                               # same heads and bodies, MA_Brown_A, CG_Ufficiali_Body, are 1.600 times as big there)


def _mesh(body, game="ACB"):
    """ac2data._parse_mesh, a skinned mesh's positions in metres: vertex format 0 (32 bytes) and 1 (36: Revelations'
    beards, more after the UVs) both q x 10 / 32767 (AC2's x 16: SKIN_SCALE; the map reader takes 1 as a static
    format, scaled by w)."""
    import numpy as np
    from ac2editor import ac2data as D
    got = D._parse_mesh(body)
    md = body.find(D.B_MESH_DATA)
    if isinstance(got, str) or body[md + 5] not in (0, 1):
        return got
    scale = np.float32(SKIN_SCALE.get(game, 10.0) / 32767.0)
    stride = body[md + 6]
    p = md + 11 + 32 * struct.unpack_from("<I", body, md + 7)[0]
    p += 4 + 32 * struct.unpack_from("<I", body, p)[0]
    n = struct.unpack_from("<I", body, p)[0] // stride
    vb = np.frombuffer(body[p + 4:p + 4 + n * stride], np.uint8).reshape(n, stride)
    raw = vb[:, :6].copy().view("<i2").reshape(n, 3).astype(np.float32)
    return (raw * scale,) + tuple(got[1:])


def _s21(x):
    x &= 0x1FFFFF
    return x - 0x200000 if x & 0x100000 else x


def mesh_bones(tree):
    """A Mesh's Bones -> {bone id: (R (3, 3), t (3,))}: each one's PackedInitialMatrixInverse - two i16 x 3 axes J and
    K (/ 32767; the third J x K) and a translation packed in 64 bits, 3 x 21 bits signed (/ 65536 m)."""
    import numpy as np
    from ac2editor import npcview as V
    out = {}
    for b in V._many(tree.fields.get("Bones")) if tree is not None else ():
        b = V._obj(b)
        pm = V._obj(b.fields.get("PackedInitialMatrixInverse")) if b is not None else None
        if pm is None or not isinstance(b.fields.get("BoneID"), (bytes, bytearray)):
            continue
        f = pm.fields
        try:
            J = np.array([struct.unpack("<h", f[k])[0] for k in ("J0", "J1", "J2")], float) / 32767
            K = np.array([struct.unpack("<h", f[k])[0] for k in ("K0", "K1", "K2")], float) / 32767
            q = struct.unpack("<I", f["0x61D57592"])[0] | (struct.unpack("<I", f["0xF8DC2428"])[0] << 32)
        except (KeyError, struct.error):
            continue
        t = np.array([_s21(q), _s21(q >> 21), _s21(q >> 42)], float)
        out[struct.unpack("<I", b.fields["BoneID"])[0]] = (np.array([np.cross(J, K), J, K]), t)
    return out


FAR = 0.5          # (m: a move this long is always made - a body part away: hands 0.93, legs 0.57, neck 1.61, hair 1.71;
                   # a shorter one only when it brings the part nearer the parts placed)


def _near(pts, placed, rng):
    """The median distance from (a sample of) pts to the nearest of (a sample of) placed."""
    import numpy as np
    a = pts[rng.choice(len(pts), min(len(pts), 200), replace=False)]
    b = placed[rng.choice(len(placed), min(len(placed), 4000), replace=False)]
    return float(np.median(np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1)).min(1)))


def offsets(meshes):
    """[(vertices, {bone: (R, t)})] -> each mesh's (rotation (3, 3), move (3,)) into the character's frame: its
    vertices v go to rotation @ v + move. Most parts are modelled in that frame; some (the Universal hands, legs,
    necks, hair, eyes - shared by bodies of other sizes) are modelled elsewhere, their bones' inverse binds saying
    so: a bone's local point is R^T p + t in each part, so a part's point q is, in the frame,
    R0 (R^T q + t - t0) = (R0 R^T) q + R0 (t - t0) (R0, t0: the bone in the parts placed). The frame is the tallest
    part's; each other part, taken in the order of the bones it shares with those placed, turns by its first shared
    bone's R0 R^T and moves by the median of R0 (t - t0) over them - a short move (under FAR) only when it brings the
    part nearer the parts placed: some parts are bound on a slightly other pose but modelled in place (Desmond's head
    and hands, 0.21 m off by their binds) - and its other bones join, brought into the frame."""
    import numpy as np
    n = len(meshes)
    out = [(np.eye(3), np.zeros(3)) for _ in range(n)]
    if not n:
        return out
    rng = np.random.default_rng(0)
    first = max(range(n), key=lambda k: float(np.ptp(meshes[k][0][:, 2])) if len(meshes[k][0]) else 0.0)
    ref = dict(meshes[first][1])
    placed = [np.asarray(meshes[first][0], np.float64)]
    todo = set(range(n)) - {first}
    while todo:
        k = max(todo, key=lambda j: (sum(1 for b in meshes[j][1] if b in ref), -j))
        todo.discard(k)
        pts = np.asarray(meshes[k][0], np.float64)
        bones = meshes[k][1]
        shared = [b for b in bones if b in ref]
        if shared and len(pts):
            rot = ref[shared[0]][0] @ bones[shared[0]][0].T
            if np.abs(rot - np.eye(3)).max() < 0.02:
                rot = np.eye(3)
            d = np.median([ref[b][0] @ ((bones[b][1] - ref[b][1]) / 65536.0) for b in shared], axis=0)
            if np.linalg.norm(d) <= 0.005 and rot is not None and np.array_equal(rot, np.eye(3)):
                pass
            elif np.linalg.norm(d) > FAR or not np.array_equal(rot, np.eye(3)):
                out[k] = (rot, d)
            else:
                body = np.concatenate(placed)
                if _near(pts @ rot.T + d, body, rng) < _near(pts, body, rng):
                    out[k] = (rot, d)
        rot, d = out[k]
        for b, (R, t) in bones.items():
            ref.setdefault(b, (rot @ R, t - 65536.0 * (R.T @ rot.T @ d)))
        if len(pts):
            placed.append(pts @ rot.T + d)
    return out
    rng = np.random.default_rng(0)
    first = max(range(n), key=lambda k: float(np.ptp(meshes[k][0][:, 2])) if len(meshes[k][0]) else 0.0)
    ref = dict(meshes[first][1])
    placed = [np.asarray(meshes[first][0], np.float64)]
    todo = set(range(n)) - {first}
    while todo:
        k = max(todo, key=lambda j: (sum(1 for b in meshes[j][1] if b in ref), -j))
        todo.discard(k)
        pts = np.asarray(meshes[k][0], np.float64)
        shared = [b for b in meshes[k][1] if b in ref]
        if shared and len(pts):
            d = np.median([meshes[k][1][b][0] @ ((meshes[k][1][b][1] - ref[b][1]) / 65536.0) for b in shared], axis=0)
            if np.linalg.norm(d) > FAR:
                moves[k] = d
            elif np.linalg.norm(d) > 0.005:
                body = np.concatenate(placed)
                if _near(pts + d, body, rng) < _near(pts, body, rng):
                    moves[k] = d
        for b, (R, t) in meshes[k][1].items():
            ref.setdefault(b, (R, t - 65536.0 * (R.T @ moves[k])))
        if len(pts):
            placed.append(pts + moves[k])
    return moves
    first = max(range(n), key=lambda k: float(np.ptp(meshes[k][0][:, 2])) if len(meshes[k][0]) else 0.0)
    ref = dict(meshes[first][1])
    todo = set(range(n)) - {first}
    while todo:
        k = max(todo, key=lambda j: (sum(1 for b in meshes[j][1] if b in ref), -j))
        todo.discard(k)
        shared = [b for b in meshes[k][1] if b in ref]
        if not shared:
            continue
        d = np.median([meshes[k][1][b][0] @ ((meshes[k][1][b][1] - ref[b][1]) / 65536.0) for b in shared], axis=0)
        moves[k] = d if np.linalg.norm(d) > MOVED else np.zeros(3)
        for b, (R, t) in meshes[k][1].items():
            ref.setdefault(b, (R, t - 65536.0 * (R.T @ moves[k])))
    return moves


def _texture(objs, mat_uid, folder):
    """A material -> (its name, its diffuse map's DDS path or None)."""
    from ac2editor import ac2data as D
    got = objs.get(mat_uid)
    if got is None:
        return None, None
    set_id = D._parse_material(got[2])
    ts = objs.get(int.from_bytes(set_id, "little")) if set_id else None
    maps = [objs.get(int.from_bytes(m, "little")) + (int.from_bytes(m, "little"),)
            for m in (D._parse_texture_set(ts[2]) if ts else []) if objs.get(int.from_bytes(m, "little"))]
    pick = next((m for m in maps if "Diffuse" in m[0]), None) or next(
        (m for m in maps if "Normal" not in m[0] and "Specular" not in m[0] and "Mask" not in m[0]), None)
    if pick is None:
        return got[0], None
    path = os.path.join(folder, f"{pick[3]:08x}.dds")
    if not os.path.exists(path):
        dds = D._dds_bytes(pick[2])
        if dds is None:
            return got[0], None
        os.makedirs(folder, exist_ok=True)
        with open(path + ".tmp", "wb") as fh:
            fh.write(dds)
        os.replace(path + ".tmp", path)
    return got[0], path


def character(pid, rows=None, log=print):
    """-> charview.character's dict for a singleplayer character (read only: readonly=True)."""
    game = game_of_id(pid)
    if game == "AC1":
        import ac1_chars
        return ac1_chars.character(pid, rows=rows, log=log)
    from ac2editor import ac2data as D
    import numpy as np
    t0 = time.time()
    who = next((p for p in personas(game, log=log) if p["id"] == pid), None) if game else None
    if who is None:
        raise ValueError(f"no singleplayer character {pid}")
    rows = {k: int(v) for k, v in (rows or {}).items()}
    sig = zlib.crc32(json.dumps(rows, sort_keys=True).encode())
    folder = os.path.join(CACHE, who["game"], who["name"])
    res = os.path.join(folder, f"character_{sig:08x}_v{VERSION}.json")
    if os.path.exists(res):
        with open(res, encoding="utf-8") as fh:
            return json.load(fh)
    objs = _Objects(who["game"], who["forge"], log=log)
    look = _Look(objs, rows)
    look.walk(who["uid"])
    parts, textures, tex_index, info, frames = [], [], {}, [], []
    tex_folder = os.path.join(CACHE, who["game"], "textures")
    for table, ref in look.parts:
        lod = objs.get(ref)
        if lod is None:
            continue
        mesh_uid = D._parse_lod_selector(lod[2]) if lod[1] == T_LOD else None
        muid = int.from_bytes(mesh_uid, "little") if mesh_uid else ref
        mesh = objs.get(muid) if mesh_uid else (lod if lod[1] == T_MESH else None)
        if mesh is None:
            continue
        got = _mesh(mesh[2], who["game"])
        if isinstance(got, str):
            log(f"characters: {lod[0]}: {got}")
            continue
        verts, tris, uv, prim, mats = got
        names, part_tex, mat_of = [], [], {}
        for m in mats:
            uid = int.from_bytes(m, "little") if m else 0
            mname, path = _texture(objs, uid, tex_folder) if uid else (None, None)
            if path and path not in tex_index:
                tex_index[path] = len(textures)
                textures.append(path)
            mat_of[len(names)] = len(names)
            names.append((mname or "(no material)", tex_index.get(path, -1)))
            if path:
                part_tex.append(os.path.basename(path))
        prim = np.asarray(prim)
        tri_mat = np.clip(prim, 0, max(len(names) - 1, 0)) if names else np.zeros(len(tris), np.int64)
        if not names:
            names = [("(no material)", -1)]
        frames.append((verts, mesh_bones(objs.tree(muid))))
        parts.append(dict(name=lod[0].strip(), verts=verts, uv=uv, tris=tris, tri_mat=tri_mat, mats=names))
        info.append(dict(slot=table.strip(), row=look.tables.get(table, {}).get("row", 0), file=lod[0].strip(), table=table,
                         triangles=int(len(tris)), textures=part_tex))
    if not parts:
        raise ValueError(f"{who['name']}: no parts found")
    for p, (rot, mv) in zip(parts, offsets(frames)):
        p["verts"] = (p["verts"] @ rot.T + mv).astype(np.float32)
    os.makedirs(folder, exist_ok=True)
    scene = os.path.join(folder, f"character_{sig:08x}_v{VERSION}.ac3s")
    import charview
    charview._write_scene(scene, parts, textures)
    out = dict(scene=scene, parts=info, part_names=[p["file"] for p in info], part_slots=[p["slot"] for p in info],
               tables={k: v["rows"] for k, v in look.tables.items()}, table_order=list(look.tables),
               rows={k: v["row"] for k, v in look.tables.items()}, triangles=sum(p["triangles"] for p in info),
               textures=len(textures), seconds=round(time.time() - t0, 1), build=who["forge"], readonly=True,
               game=who["game"], weapon=None, colour_edit=None)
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
