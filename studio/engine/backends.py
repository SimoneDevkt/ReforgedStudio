"""Multi-game backend registry for Reforged Studio.

Each supported game edition (AC3/MP, AC2/SP, and future AC1/SP, ACB/SP, ACB/MP, ACR/SP, ACR/MP, AC4/MP)
registers a Backend implementing map discovery, scene opening, climbing overlay, building selection,
build+verify, install/restore, and live status.

`worker.py` and `maps.py` dispatch through `backends.for_archive(path)` and `backends.extra_maps()`
instead of hardcoding per-game `if` branches.
"""
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ac3editor import games, install, mapdata  # noqa: E402
from ac3editor.workspace import WORK  # noqa: E402
from ac2editor import ac2data, ac2install, scenebuild as ac2_scenebuild  # noqa: E402
import plan  # noqa: E402
import scene_cache  # noqa: E402


class Backend:
    """Base interface for one (game, edition) backend."""

    game = ""
    edition = ""
    kind = ""
    is_default = False
    climb_aside = False

    def profile(self):
        return games.profile(self.game, self.edition)

    def can(self, cap):
        return self.profile().can(cap)

    def capabilities(self):
        return dict(self.profile().data.get("capabilities") or {})

    def open_meta(self, path, title, cache, skipped):
        prof = self.profile()
        return dict(
            archive=path,
            title=title,
            cache=cache,
            skipped=skipped,
            game=prof.game,
            edition=prof.edition,
            game_title=prof.title,
            game_short=prof.short,
            game_exe_name=prof.exe_name,
            capabilities=self.capabilities(),
            readonly=not prof.can("build"),
        )

    def matches(self, path):
        return False

    def list_maps(self, title_fn):
        return []

    def open_map(self, path, title_fn, log=print):
        raise NotImplementedError

    def climb_data(self, path, log=print):
        raise RuntimeError(f"Climbing view is not supported for {self.profile().short} maps")

    def limits(self, path):
        """What can't be done to the map's objects, told before the build: {"ready", "objects": {uid: {"remove" / "copy":
        why}}}."""
        return dict(ready=True, objects={})

    def climb_preview(self, path, req, targets, log=print):
        """No generated climbing to preview on this game: every target comes back with no edges (the app reads
        "items")."""
        return dict(items=[dict(tag=t["tag"], edges=[], notes=[], shared="") for t in targets])

    def select_building(self, path, uids, current, removed, log=print):
        raise NotImplementedError

    def build_and_verify(self, req, log=print):
        raise RuntimeError(f"Build is not supported for {self.profile().short} maps")

    def install(self, dest, log=print):
        raise RuntimeError(f"Install is not supported for {self.profile().short} maps")

    def restore(self, archive, log=print):
        raise RuntimeError(f"Restore is not supported for {self.profile().short} maps")

    def status(self, archive):
        raise RuntimeError(f"Status is not supported for {self.profile().short} maps")


EFFECTS = "Animus effects"      # (as FAR)
OFF = "Switched off"            # (as FAR) what the game doesn't draw at first: flags of shops not yet bought, blockers of light
GRID = bytes.fromhex("d092f52e")    # the material of the white grid the Animus walls bring up (GFX_WhiteRoom_BlockConstruct)
FAR = " (seen from afar)"     # (main.cpp knows it: records named so start hidden)


class ScimitarSPBackend(Backend):
    """Native Scimitar v25 singleplayer backend (AC2, ACB, ...)."""

    layout = "ac2"

    def matches(self, path):
        return ac2data.detect_layout(path) == self.layout

    def list_maps(self, title_fn):
        out = []
        try:
            prof = self.profile()
            inst = prof.install()
        except Exception:  # noqa: BLE001
            return out
        section = prof.title
        seen_sizes = {}
        if inst.get("found"):
            for p in prof.map_files(inst["mp_dir"]):
                ap = os.path.abspath(p)
                base = os.path.basename(ap)
                try:
                    seen_sizes[base] = os.path.getsize(ap)
                except OSError:
                    seen_sizes[base] = -1
                out.append(dict(
                    path=ap,
                    title=title_fn(ap),
                    source=f"{prof.title} ({os.path.basename(ap)})",
                    kind=self.kind,
                    section=section,
                    tag=prof.short,
                    game=prof.game,
                    edition=prof.edition,
                    library=False,
                ))
        orig_dir = os.path.join(WORK, "originals", prof.game)
        if os.path.isdir(orig_dir):
            for base in sorted(os.listdir(orig_dir)):
                if not prof.is_map_file(base):
                    continue
                ap = os.path.abspath(os.path.join(orig_dir, base))
                try:
                    sz = os.path.getsize(ap)
                except OSError:
                    continue
                if base not in seen_sizes or seen_sizes[base] != sz:
                    out.append(dict(
                        path=ap,
                        title=f"{title_fn(ap)} [original]" if base in seen_sizes else title_fn(ap),
                        source=(f"{prof.title} original backup ({base})" if base in seen_sizes
                                else f"{prof.title}: not in the game yet ({base})"),
                        kind=self.kind,
                        section=section,
                        tag=f"{prof.short} orig" if base in seen_sizes else f"{prof.short} new",
                        game=prof.game,
                        edition=prof.edition,
                        library=False,
                    ))
        return sorted(out, key=lambda m: m["title"].lower())

    def open_map(self, path, title_fn, log=print):
        md = ac2data.load(path, log=log, layout=self.layout)
        if any(e.name == "VRR_Ground_Floor" for e in md.entities):     # (the VR Room and the maps made from it: what
            #                                                            its scripts and effects make, nowhere by itself)
            md.entities[:] = [e for e in md.entities if not ac2data.VR_MADE.match(e.name)]
        # The cell around all the others holds the low-detail stand-ins seen from afar (over the detailed cells, they
        # flicker) - and what is as large as the map: the Villa's whole ground. The stand-ins go to a record of their
        # own, which the app starts hidden.
        for e in md.entities:
            if "VisualOff" in e.components and e.mesh is not None:
                if e.shapes:            # (only its collision is there: the Apennines' roads, drawn, floated over the real ones)
                    e.mesh = None
                else:
                    e.record = OFF
            if e.mesh in md.mesh_extra and GRID in md.mesh_extra[e.mesh][2]:
                e.record = EFFECTS
        qcap = ac2data.quadtree_level0_cap(path)
        if qcap > 0:
            root = lambda e: e.record.startswith("Cell") and e.record[4:9].isdigit() and int(e.record[4:9]) >= qcap
            ground = self._ground(md, root)
            for e in md.entities:
                if root(e) and (
                        "LargeMeshChunk (coarse)" in e.components
                        or e.mesh in md.meshes and (self._bare(md, e.mesh) or self._stand_in(e.name, md.meshes[e.mesh][0])
                                                    and (self._lower(e.name, md.meshes[e.mesh][0])
                                                         or self._over(md, e, ground)))):
                    e.record += FAR
        cache = scene_cache.write(path, md, log=log, is_ac2=True, tag=self.layout + "_far6")
        meta = self.open_meta(path, title_fn(path), cache, md.skipped)
        meta["capabilities"]["fake_cell_min"] = 0
        return meta

    GROUND_CELL = 10.0

    @classmethod
    def _cells(cls, md, e):
        """The 10 m squares a model's vertices fall in, in the world."""
        M = np.asarray(e.matrix, np.float64).reshape(4, 4)
        v = np.asarray(md.meshes[e.mesh][1], np.float64)
        return {tuple(c) for c in np.floor((v @ M[:3, :2] + M[3, :2]) / cls.GROUND_CELL).astype(np.int64)}

    @classmethod
    def _ground(cls, md, root):
        """Where the detailed cells have anything (each model's footprint, as the squares under its box; not the few
        larger than 300 m), or None if they have nothing."""
        box = {}
        out = set()
        for e in md.entities:
            if e.mesh not in md.meshes or root(e):
                continue
            if e.mesh not in box:
                v = np.asarray(md.meshes[e.mesh][1], np.float64)
                lo, hi = v.min(0), v.max(0)
                box[e.mesh] = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
            M = np.asarray(e.matrix, np.float64).reshape(4, 4)
            w = box[e.mesh] @ M[:3, :2] + M[3, :2]
            a, b = np.floor(w.min(0) / cls.GROUND_CELL).astype(int), np.floor(w.max(0) / cls.GROUND_CELL).astype(int)
            if (b - a).max() * cls.GROUND_CELL > 300:
                continue
            out.update((x, y) for x in range(a[0], b[0] + 1) for y in range(a[1], b[1] + 1))
        return out or None

    @classmethod
    def _over(cls, md, e, ground):
        """Whether a stand-in of the root cell lies over the detailed ground, in place of what comes near (hidden, or
        it flickers over it); the landscape beyond the map - Rome's countryside outside the walls, its far hills and
        woods, named Fake / Matte too - is there only (the game draws it always). Without detailed ground: yes."""
        if ground is None:
            return True
        cells = cls._cells(md, e)
        return len(cells & ground) > 0.5 * len(cells)

    @staticmethod
    def _bare(md, mesh):
        """Whether a model is tall and without any picture: helpers the game doesn't draw (a cage 112 m high over the Villa)."""
        pics = [md.materials.get(m, (None, None))[1] for m in md.mesh_extra[mesh][2] if m]
        z = md.meshes[mesh][1][:, 2]
        return not any(pics) and float(z.max() - z.min()) > 30

    @staticmethod
    def _lower(name, mesh):
        """A lower detail of something the cells have (St Peter's back, LOD2, over the detailed one): hidden, wherever."""
        return bool(re.search(r"nullmesh|_LOD[1-9]", f"{name} {mesh}", re.I))

    @staticmethod
    def _stand_in(name, mesh):
        """By their names (AC2's have none but for a few: its stand-ins are coarse chunks)."""
        return bool(re.search(r"fake|matte|nullmesh|_LOD[1-9]", f"{name} {mesh}", re.I))

    def climb_data(self, path, log=print):
        return ac2data.climb_data(path, log=log, layout=self.layout)

    _climb_cache = {}

    def climb_preview(self, path, req, targets, log=print):
        """The climbing the AC2 / ACB build generates for placed library models ("generated" / "outside": the build
        treats both alike), drawn before building: ac2editor.scenebuild's own parts and edges, in world space (the
        build's placement: t = matrix translation - shift @ rotation). Copies and map objects: no edges here."""
        import climbview
        import library
        places = req.get("places") or []
        items = []
        for t in targets:
            rows, notes = [], []
            try:
                pl = places[t["index"]] if t.get("kind") == "place" and t.get("index", -1) < len(places) else None
                mode = library.climb_of(pl) if pl else "none"
                if pl and pl.get("solid", True) and mode in ("generated", "outside") \
                        and not pl["key"].startswith(("blend:", "gp:", "ground:")):
                    folder = library.ensure([pl["key"]], log=lambda *_a: None)[pl["key"]]
                    ck = (folder, mode)
                    if ck not in self._climb_cache:
                        if len(self._climb_cache) > 200:
                            self._climb_cache.pop(next(iter(self._climb_cache)))
                        self._climb_cache[ck] = ac2_scenebuild._load_asset_parts(folder, True, mode)
                    parts = self._climb_cache[ck]
                    M = np.asarray(pl["matrix"], np.float64).reshape(4, 4)
                    R = M[:3, :3]
                    world = []
                    for a in parts:
                        tp = M[3, :3] - a["shift"] @ R
                        for ea, eb, n0, n1, sub in a["edges"]:
                            world.append((np.asarray(ea) @ R + tp, np.asarray(eb) @ R + tp,
                                          np.asarray(n0) @ R, np.asarray(n1) @ R, sub))
                    rows = climbview._edge_rows(world)
                    if len(parts) > 1:
                        notes.append(f"Build cuts it into {len(parts)} pieces (edges along the cuts may differ)")
            except Exception as e:  # noqa: BLE001 - one object's failure is that object's note
                rows, notes = [], [f"{type(e).__name__}: {e}"]
            items.append(dict(tag=t["tag"], edges=rows, notes=notes, shared=""))
        return dict(items=items)

    def select_building(self, path, uids, current, removed, log=print):
        md = ac2data.load(path, log=lambda *_x: None, layout=self.layout)
        sinfo = dict(spawns={}, modes={})
        cur = {bytes.fromhex(k): np.array(v, dtype=np.float64).reshape(4, 4) for k, v in current.items()}
        sel = [bytes.fromhex(h) for h in uids]
        found = plan.building_of(md, sinfo, sel, cur, [bytes.fromhex(h) for h in removed])
        by_uid = {e.uid: e for e in md.entities}
        act = by_uid.get(sel[-1]) if sel else None
        key = (act.group or act.name) if act is not None else None
        return dict(uids=[u.hex() for u in found], key=key)

    def build_and_verify(self, req, log=print):
        res = ac2_scenebuild.build(req, log=log)
        new_mats = res.pop("_new_mats", None)
        new_shapes = res.pop("_new_shapes", None)
        ac2_moves = res.pop("_ac2_moves", None)
        ac2_removes = res.pop("_ac2_removes", None)
        ac2_copies = res.pop("_ac2_copies", None)
        ac2_carriers = res.pop("_ac2_carriers", None)
        for k in ("_carry", "_moved", "_plugs", "_riders", "_dropped"):
            res.pop(k, None)
        res["plugs"] = []
        ok, lines = ac2_scenebuild.verify(
            res["dest"], res.get("placed") or [], log=log,
            new_mats=new_mats, new_shapes=new_shapes,
            moves=ac2_moves, removes=ac2_removes, copies=ac2_copies, carriers=ac2_carriers,
        )
        res.update(verified=ok, checks=lines)
        return res

    def install(self, dest, log=print):
        out = dict(live=ac2install.install(dest, log=log, game=self.game))
        if self.game == "ACB":                       # (a new map's missions of the game: DataPC.forge made again)
            from ac2editor import natives
            datapc = natives.on_install(dest, log=log)
            if datapc:
                out["datapc"] = datapc
        return out

    def restore(self, archive, log=print):
        src, dest = ac2install.restore(os.path.basename(archive), game=self.game)
        out = dict(original=src, live=dest)
        if self.game == "ACB":
            from ac2editor import natives
            datapc = natives.on_restore(archive, log=log)
            if datapc:
                out["datapc"] = datapc
        return out

    def status(self, archive):
        return ac2install.status(archive, game=self.game)


class AC2Backend(ScimitarSPBackend):
    """Native Scimitar v25 backend for Assassin's Creed II (singleplayer)."""

    game = "AC2"
    edition = "SP"
    kind = "ac2"
    layout = "ac2"

    def open_meta(self, path, title, cache, skipped):
        meta = super().open_meta(path, title, cache, skipped)
        meta["capabilities"]["navview"] = True         # (its navmesh's outline, shown: ac2editor.navread)
        try:                                           # (people and missions need AC2's schema: an unwrapped exe)
            from ac2editor import gameread
            gameread.ac2_exe()
            meta["capabilities"]["people"] = meta["capabilities"]["missions"] = True
        except Exception:  # noqa: BLE001
            pass
        return meta


class ACBSPBackend(ScimitarSPBackend):
    """Native Scimitar v25 backend for Assassin's Creed Brotherhood (singleplayer)."""

    game = "ACB"
    edition = "SP"
    kind = "acb_sp"
    layout = "acb_sp"

    def open_meta(self, path, title, cache, skipped):
        from ac2editor import newmap
        meta = super().open_meta(path, title, cache, skipped)
        meta["capabilities"]["crowd"] = newmap.is_new_archive(path)
        meta["capabilities"]["people"] = True          # (its guards and civilians, shown: ac2editor.npcview)
        meta["capabilities"]["missions"] = True        # (its missions, shown: ac2editor.missionview)
        meta["capabilities"]["navview"] = True         # (its navmesh's outline, shown: ac2editor.navread)
        return meta


class AC3Backend(Backend):
    """Default Scimitar MP backend for Assassin's Creed III multiplayer."""

    game = "AC3"
    edition = "MP"
    kind = "release"
    is_default = True

    def matches(self, path):
        return True

    def open_map(self, path, title_fn, log=print):
        # If the game's live file has a test build installed over it, open the kept original instead
        name = os.path.basename(path)
        if os.path.normcase(os.path.dirname(path)) == os.path.normcase(os.path.abspath(install.LIVE)):
            kept = install.original_of(name)
            if os.path.exists(kept) and not install.is_original(name):
                log(f"{name}: the game has a test build installed - opening the kept original ({kept})")
                path = os.path.abspath(kept)
        md = mapdata.load(path, log=log)
        from ac3editor import blankmap, mpmaps
        custom = mpmaps.is_map(path)
        if custom or blankmap.is_arena(md):
            # The NPC props are resources, never placements on the arena floor.
            md.entities[:] = [e for e in md.entities if not blankmap.template_only(e)]
            cache = scene_cache.write(path, md, log=log)
            if not custom:
                return self.open_meta(path, "Arena", cache, md.skipped)
            item = mpmaps.identity(path)
            meta = self.open_meta(path, item.title, cache, md.skipped)
            meta["capabilities"].update(install=False, live=False)
            meta.update(mpworld=item.slot, package=os.path.join(os.path.dirname(path), "AC3MP_Mods", item.package))
            return meta
        cache = scene_cache.write(path, md, log=log)
        return self.open_meta(path, title_fn(path), cache, md.skipped)

    def climb_data(self, path, log=print):
        import climbview
        return climbview.climb_data(path)

    def climb_preview(self, path, req, targets, log=print):
        import climbpreview
        return climbpreview.preview(path, req, targets)

    def select_building(self, path, uids, current, removed, log=print):
        md = plan.ground_of(path)[0]
        sinfo = plan.spawns_of(path)
        cur = {bytes.fromhex(k): np.array(v, dtype=np.float64).reshape(4, 4) for k, v in current.items()}
        sel = [bytes.fromhex(h) for h in uids]
        found = plan.building_of(md, sinfo, sel, cur, [bytes.fromhex(h) for h in removed])
        by_uid = {e.uid: e for e in md.entities}
        act = by_uid.get(sel[-1]) if sel else None
        key = (act.group or act.name) if act is not None else None
        return dict(uids=[u.hex() for u in found], key=key)

    def build_and_verify(self, req, log=print):
        res = plan.build(req, log=log)
        carry, moved = res.pop("_carry"), res.pop("_moved")
        plugs = res.pop("_plugs", None)
        res["plugs"] = [
            dict(z=round(z, 2), kind=kind, cells=[[round(x, 2), round(y, 2)] for x, y in pts[:6000]])
            for pts, z, kind in (plugs or [])
        ]
        ok, lines, found = plan.verify(
            req, res["dest"], log=log, carry=carry, moved=moved, placed=res.get("placed"),
            added=res.get("added"), riders=res.pop("_riders", None), plugs=plugs,
            dropped=res.pop("_dropped", None),
        )
        res.update(verified=ok, checks=lines)
        if found is not None:
            res["holes"] = {k: [[round(v, 2) for v in p] for p in found[k][:4000]] for k in ("visible", "collision")}
        from ac3editor import mpmaps
        if ok and mpmaps.is_map(req["archive"]):
            res.update(mpmaps.export(req["archive"], res["dest"], log))
        return res

    def install(self, dest, log=print):
        from ac3editor import mpmaps
        if mpmaps.is_map(dest):
            raise ValueError("Copy the exported package into AC3MP_Mods")
        return dict(live=install.install(dest))

    def restore(self, archive, log=print):
        from ac3editor import mpmaps
        if mpmaps.is_map(archive):
            raise ValueError("AC3MP packages do not replace original maps")
        src, dest = install.restore(os.path.basename(archive))
        return dict(original=src, live=dest)

    def status(self, archive):
        name = os.path.basename(archive)
        live = os.path.join(install.LIVE, name)
        release = install.original_of(name)
        original = install.is_original(name)
        if not os.path.exists(release):
            release = live

        def same(p, q):
            return os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(q))

        from_release = same(release, archive) or (same(live, archive) and original)
        return dict(
            live=live, exists=os.path.exists(live), original=original, release=release,
            game=os.path.dirname(install.LIVE),
            exe=os.path.join(os.path.dirname(install.LIVE), self.profile().exe_name),
            from_release=from_release,
        )


class ACRSPBackend(Backend):
    """Native Revelations SP editor with verified experimental static edits."""

    game = "ACR"
    edition = "SP"
    kind = "acr_sp"
    climb_aside = True              # (a child process reads it: the worker can answer other requests meanwhile)

    def matches(self, path):
        import acrlib
        return acrlib.is_acr(path)

    def can(self, cap):
        if cap in ("build", "install"):
            return os.environ.get("REFORGED_ACR_EXPERIMENTAL", "1") != "0"
        return super().can(cap)

    def capabilities(self):
        caps = super().capabilities()
        caps.update(build=self.can("build"), install=self.can("install"))
        return caps

    def list_maps(self, title_fn):
        import acrlib
        prof = self.profile()
        return [dict(m, kind=self.kind, section=prof.title, tag=prof.short,
                     game=self.game, edition=self.edition, library=False)
                for m in acrlib.sp_maps()]

    def open_map(self, path, title_fn, log=print):
        import acrlib
        import acr_sp
        import acr_sp_edit
        # Like AC3/AC2, do not base an edit on a previously installed test build.
        if not acr_sp_edit.inside(path, os.path.join(WORK, "builds", "ACR", "SP")):
            path = os.fspath(acr_sp_edit.original_path(path))
        result = acr_sp.run_viewer("open", path, log=log)
        meta = self.open_meta(path, acrlib.title(path), result["cache"], result["skipped"])
        meta["readonly"] = not self.can("build") or acr_sp_edit.inside(path, os.path.join(WORK, "builds", "ACR", "SP"))
        meta["capabilities"]["people"] = True          # (Brotherhood's views read its objects too: ac2editor.gameread)
        meta["capabilities"]["missions"] = True
        meta["capabilities"]["navview"] = True
        return meta

    def climb_data(self, path, log=print):
        # (a city's takes a minute to read: kept)
        import hashlib
        import json
        import acr_sp
        st = os.stat(path)
        key = f"v1|{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}"
        kept = os.path.join(WORK, "cache", "ACR", "climb", hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")
        if os.path.exists(kept):
            with open(kept, encoding="utf-8") as f:
                return json.load(f)
        out = acr_sp.run_viewer("climb", path, log=log)
        os.makedirs(os.path.dirname(kept), exist_ok=True)
        with open(kept + ".tmp", "w", encoding="utf-8") as f:
            json.dump(out, f, separators=(",", ":"))
        os.replace(kept + ".tmp", kept)
        return out

    def select_building(self, path, uids, current, removed, log=print):
        import acr_sp
        return acr_sp.run_viewer("select_building", path, log=log,
                                 uids=uids, current=current, removed=removed)

    def limits(self, path):
        import hashlib
        import acrlib
        import limits
        exe = os.path.join(acrlib.root(), acrlib.EXE)
        key = "v1" + "".join(f"|{p}|{os.path.getsize(p)}|{os.stat(p).st_mtime_ns}" for p in (os.path.abspath(path), exe))
        out = os.path.join(WORK, "cache", "ACR", "limits", hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")
        return limits.ask(out, [os.path.join(HERE, "acr_sp.py"), "limits", os.path.abspath(path), out])

    _climb_cache = {}
    climb_preview = ScimitarSPBackend.climb_preview

    def build_and_verify(self, req, log=print):
        import acr_build
        if not self.can("build"):
            raise RuntimeError("Experimental ACR SP builds are disabled")
        return acr_build.build_request(req, log=log)

    def install(self, dest, log=print):
        import acr_sp_edit
        return acr_sp_edit.install_build(dest, log=log)

    def restore(self, archive, log=print):
        import acr_sp_edit
        return acr_sp_edit.restore_original(archive)

    def status(self, archive):
        import acr_sp_edit
        return acr_sp_edit.status(archive)


_DEFAULT = AC3Backend()
_BACKENDS = [ACRSPBackend(), AC2Backend(), ACBSPBackend()]


def register(backend):
    """Register a non-default game backend ahead of the default AC3 fallback."""
    _BACKENDS.append(backend)


def extra_backends():
    return list(_BACKENDS)


GAME_ORDER = ("AC1", "AC2", "ACB", "ACR")         # (the Maps list's order, from the top; AC3 multiplayer after them)


def extra_maps(title_fn):
    """The other games' maps, game by game in GAME_ORDER (not _BACKENDS' order: that one picks an archive's backend)."""
    out = []
    rank = {g: k for k, g in enumerate(GAME_ORDER)}
    for b in sorted(_BACKENDS, key=lambda b: rank.get(b.game, len(rank))):
        out.extend(b.list_maps(title_fn))
    return out


def for_archive(path):
    """Resolve the Backend responsible for a given .forge archive path."""
    ap = os.path.abspath(path)
    for b in _BACKENDS:
        if b.matches(ap):
            return b
    return _DEFAULT


class AC1SPBackend(Backend):
    """AC1 Director's Cut native SP editor."""

    game = "AC1"
    edition = "SP"
    kind = "ac1_sp"
    climb_aside = True

    def can(self, cap):
        if cap in ("build", "install"):
            import ac1_sp
            return ac1_sp.experimental()
        return super().can(cap)

    def matches(self, path):
        import ac1_sp
        return ac1_sp.is_ac1(path) or ac1_sp.is_build_output(path)

    def list_maps(self, title_fn):
        import ac1_sp
        return ac1_sp.list_maps()

    def open_map(self, path, title_fn, log=print):
        import ac1_sp
        if ac1_sp.is_build_output(path):
            raise RuntimeError("AC1 experimental builds are offline outputs; open the original map")
        import ac1_install
        path = os.fspath(ac1_install.original_path(path))
        result = ac1_sp.run_viewer("open", path, log=log)
        log(f"AC1: {result['visible']} visible entities, {result['editable']} experimental edit targets")
        meta = self.open_meta(path, ac1_sp.world_name(path), result["cache"], result["skipped"])
        meta["capabilities"].update(build=ac1_sp.experimental(), install=ac1_sp.experimental())
        meta["capabilities"].update(people=True, navview=True, missions=True)    # (read only: ac1_people.py, navread.py, ac1_missions.py)
        meta["readonly"] = not ac1_sp.experimental()
        return meta

    def build_and_verify(self, req, log=print):
        import ac1_sp
        import ac1_install
        if not ac1_sp.is_ac1(req["archive"]):
            raise RuntimeError("Open an original AC1 map first")
        return ac1_install.build_request(req, log=log)

    def select_building(self, path, uids, current, removed, log=print):
        """The whole group of each selected object."""
        import ac1_groups
        import ac1_native
        sel = set(uids); out = list(uids); key = None
        for _rec, rows in ac1_native.read_records(path):
            for r in rows:
                if r.kind == ac1_native.H("EntityGroup"):
                    inside = [m.uid.hex() for m in ac1_groups.members(r)]
                    if sel & set(inside):
                        out += [u for u in inside if u not in out]
                        key = key or r.name
        return dict(uids=[u for u in out if u not in removed], key=key)

    def limits(self, path):
        import ac1_sp
        return ac1_sp.limits(path)

    # (the build makes Library models the same way: ac2editor.scenebuild's parts and edges)
    _climb_cache = {}
    climb_preview = ScimitarSPBackend.climb_preview

    def climb_data(self, path, log=print):
        import ac1_sp
        return ac1_sp.run_viewer("climb", path, log=log)

    def install(self, dest, log=print):
        import ac1_install
        return ac1_install.install(dest, log=log)

    def restore(self, archive, log=print):
        import ac1_install
        return ac1_install.restore(archive)

    def status(self, archive):
        import ac1_install
        return ac1_install.status(archive)


# AC1 must be recognized before the AC2/ACB v25 heuristic sniffers.
_BACKENDS.insert(0, AC1SPBackend())


def require_cap(path, cap, label):
    """Return the Backend for `path` if it declares capability `cap`, else raise RuntimeError."""
    b = for_archive(path)
    if not b.can(cap):
        raise RuntimeError(f"{label} is not supported for {b.profile().short} maps")
    return b
