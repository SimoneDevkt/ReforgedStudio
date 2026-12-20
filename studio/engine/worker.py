"""Reforged Studio's engine process: the app starts it and talks to it over stdin / stdout, one JSON object per line.

    request:  {"id": 1, "cmd": "open", ...}
    replies:  {"log": "text"}                                  any number, while the command runs
              {"id": 1, "ok": true, "result": {...}}           or {"id": 1, "ok": false, "error": "text"}

Commands: hello, maps, open {archive}, select_building {archive, uids, current, removed}, build {request: see
plan.py}, install {dest}, restore {archive}, status {archive}, library {prefer: map title} (the asset library's index
state: indexes missing maps in the background), assets {keys} (the asset scene the app draws library models from),
nav {archive} (the crowds' navmesh), blend {archive} (blend groups and the stock ones to place), climb {archive}
(climbable edges), climb_preview {archive, request, targets} (the climbing Build will generate), mapsettings {archive} / mapsettings_preview {archive, settings} (the Map panel: lighting, kill
height, view distance), boundaries {archive} / gameplay {archive} / map_check {archive, request} (spawn points per
mode, boundaries, gameplay objects), plus the character and SP-area commands below, quit. Everything the engine prints goes to the app as
log lines (stdout carries only the protocol).

    python studio/engine/worker.py          (the app runs this; by hand: type requests, one per line)
"""
import json
import os
import subprocess
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ac3editor.workspace import WORK  # noqa: E402  (the workspace: builds, caches)
PROTOCOL = 1
_out = open(sys.stdout.fileno(), "w", encoding="utf-8", newline="\n", closefd=False)
_lock = threading.Lock()


def send(obj):
    line = json.dumps(obj, ensure_ascii=False)
    with _lock:
        _out.write(line + "\n")
        _out.flush()


def log(*parts):
    send({"log": " ".join(str(p) for p in parts)})


class _LogStream:
    """sys.stdout / sys.stderr while the engine runs: whole lines become log messages."""

    def __init__(self):
        self.buf = ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                log(line.rstrip())
        return len(s)

    def flush(self):
        pass


sys.stdout = _LogStream()

import numpy as np  # noqa: E402

import backends  # noqa: E402
import library  # noqa: E402
import maps  # noqa: E402
import plan  # noqa: E402
import scene_cache  # noqa: E402
from ac3editor import games, install, mapdata  # noqa: E402


def cmd_hello(_a):
    T = games.target()
    return dict(protocol=PROTOCOL, repo=REPO, python=sys.version.split()[0], game=T.key, game_title=T.title)


def cmd_maps(_a):
    return dict(maps=maps.known_maps())


def cmd_open(a):
    path = os.path.abspath(a["archive"])
    return backends.for_archive(path).open_map(path, maps.title, log=log)


_indexer = None


def cmd_library(a):
    """The release's maps (and saved ones) with their library index files; missing ones are indexed in the
    background, `prefer` (a map title) first."""
    global _indexer
    if _indexer is None:
        _indexer = library.Indexer(log=log)
    import acrlib
    import ac1_sp
    import splib
    ac1_maps = [dict(m, kind="sp", title="AC1: " + m["title"]) for m in ac1_sp.list_maps()]
    ms = [m for m in maps.known_maps() if m.get("library", m["kind"] != "AC3")] + splib.sp_maps() + acrlib.sp_maps() + ac1_maps
    return _indexer.state(ms, prefer=a.get("prefer"), wanted=set(a.get("sp_wanted", [])))


def cmd_personas(_a):
    """The game's personas (charview.py, in a child process), then the singleplayer games' characters (sp_chars.py,
    read only; ids from sp_chars.FIRST_ID)."""
    import charview
    import sp_chars
    found, err = [], None
    try:
        found = charview.run_child(["personas"], log=log).get("personas", [])
    except Exception as e:  # noqa: BLE001  (no AC3MP set: the singleplayer games' still)
        err = e
    for game in sp_chars.GAME_IDS:
        try:
            found += [dict(p, uid=None) for p in sp_chars.personas(game, log=log)]
        except Exception as e:  # noqa: BLE001  (that game not set, or not read)
            log(f"characters: {game}'s not read ({e})")
    if not found and err is not None:
        raise err
    return dict(personas=found)


def cmd_character(a):
    """One persona's default look and weapon as a scene cache the app draws."""
    import charview
    import sp_chars
    if int(a["persona"]) >= sp_chars.FIRST_ID:                     # (a singleplayer game's: read only)
        return sp_chars.character(int(a["persona"]), a.get("rows") or {}, log=log)
    return charview.run_child(["character", str(int(a["persona"])), json.dumps(a.get("rows") or {}),
                               json.dumps(a.get("colours") or {}), json.dumps(a.get("meshes") or {}),
                               json.dumps(a.get("weapons") or {}), json.dumps(a.get("materials") or {})], log=log)


# character edits built into a test DataPC (<workspace>/characters/<name>/), installed and put back
CHAR_INSTALLED = os.path.join(WORK, "characters", "installed.json")


def _char_installed():
    """-> the build installed in the game (its name), while the live DataPC is still the file it put there."""
    try:
        rec = json.load(open(CHAR_INSTALLED, encoding="utf-8"))
        st = os.stat(os.path.join(install.LIVE, "DataPC.forge"))
        return rec["name"] if (st.st_size, int(st.st_mtime)) == (rec["size"], rec["mtime"]) else None
    except (OSError, ValueError, KeyError):
        return None


def cmd_char_build(a):
    import charedit
    return charedit.run_child(["build", str(int(a["persona"])), json.dumps(a.get("colours") or {}), a["name"],
                               json.dumps(a.get("meshes") or {}), json.dumps(a.get("weapons") or {}),
                               json.dumps(a.get("materials") or {}), json.dumps(a.get("new_looks") or []),
                               json.dumps(a.get("new_weapons") or [])], log=log)


def cmd_ingest(_a):
    """Read the user's game once after setup (maps, personas, the id census) - a child process."""
    import subprocess
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "ingest.py"), "--json"], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = []
    t = threading.Thread(target=lambda: out.extend(p.stdout.read().splitlines()), daemon=True)
    t.start()
    last = ""
    for line in p.stderr:
        if line.strip():
            log(line.rstrip())
            last = line.rstrip()
    p.wait()
    t.join()
    lines = [x for x in out if x.strip()]
    if p.returncode or not lines:
        raise RuntimeError(last or "reading the game failed")
    return json.loads(lines[-1])


def cmd_char_materials(a):
    """{part} -> its materials, their values (named) and maps."""
    import charedit
    return charedit.run_child(["materials", a["part"]], log=log)


def cmd_char_material_preview(a):
    """{part, edits (its materials'), yaw, pitch, mesh (an imported glTF spec), highlight} -> a PNG of the part lit."""
    import charedit
    return charedit.run_child(["matpreview", json.dumps(a)], log=log)


def cmd_char_weapons(a):
    """{persona} -> its weapon items and the models of each class it could wear (charweapon.items)."""
    import charedit
    return charedit.run_child(["weapons", str(int(a["persona"]))], log=log)


# a part's mesh out to Blender (glTF) and the edited one back
def cmd_char_export(a):
    """{persona, part} -> the part's .glb (charmesh.export, a child) + the edited .glb Blender writes beside it."""
    import charedit
    res = charedit.run_child(["export", str(int(a["persona"])), a["part"]], log=log)
    res.update(_edited(a["part"]))
    res["worn_by"] = sorted({w["persona"] for w in charedit.wearers().get(a["part"], [])})
    return res


def _edited(part):
    import charmesh
    folder = os.path.join(charmesh.OUT, part)
    p = os.path.join(folder, part + "_edit.glb")
    return dict(folder=folder, edited=p if os.path.exists(p) else None,
                edited_time=time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p))) if os.path.exists(p) else None)


def cmd_char_edited(a):
    """{part} -> where its edited .glb is, if Blender has written one."""
    return _edited(a["part"])


def blender_exe():
    """AC3STUDIO_BLENDER, else the newest Blender under Program Files."""
    import glob
    env = os.environ.get("AC3STUDIO_BLENDER")
    if env and os.path.exists(env):
        return env
    try:
        import paths                                  # (the config's "blender")
        if getattr(paths, "BLENDER", "") and os.path.exists(paths.BLENDER):
            return paths.BLENDER
    except Exception:  # noqa: BLE001
        pass
    found = sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"))
    return found[-1] if found else None


def cmd_char_blender(a):
    """{glb} -> Blender opened on it: the default scene emptied, the part imported, saved as <part>_edit.blend so its
    File > Export > glTF suggests <part>_edit.glb (the name the Studio looks for)."""
    import subprocess
    exe = blender_exe()
    if not exe:
        raise FileNotFoundError("no Blender found (set AC3STUDIO_BLENDER to blender.exe)")
    glb = a["glb"]
    blend = glb[:-4] + "_edit.blend"
    if os.path.exists(blend):
        args = [exe, blend]
    else:
        expr = ("import bpy\n"
                "for o in list(bpy.data.objects): bpy.data.objects.remove(o)\n"
                f"bpy.ops.import_scene.gltf(filepath={glb!r})\n"
                f"bpy.ops.wm.save_as_mainfile(filepath={blend!r})\n")
        args = [exe, "--python-expr", expr]
    subprocess.Popen(args, cwd=os.path.dirname(glb))
    return dict(blender=exe, blend=blend)


def cmd_char_builds(_a):
    import charedit
    return dict(builds=charedit.builds(), installed=_char_installed(), out=charedit.OUT)


def cmd_char_delete(a):
    import charedit
    if _char_installed() == a["name"]:
        raise ValueError(f"{a['name']} is in the game: put the release's DataPC back first")
    return charedit.delete(a["name"])


def cmd_char_install(a):
    import charedit
    b = next((x for x in charedit.builds() if x["name"] == a["name"]), None)
    if b is None or not b.get("exists"):
        raise ValueError(f"no build {a['name']!r}")
    files = b.get("files") or [b["dest"]]               # (DataPC_extra too where the build added files there)
    lives = [install.install(f) for f in files]
    st = os.stat(lives[0])
    json.dump(dict(name=b["name"], size=st.st_size, mtime=int(st.st_mtime), dest=b["dest"],
                   files=[os.path.basename(f) for f in files]), open(CHAR_INSTALLED, "w", encoding="utf-8"))
    return dict(live=lives[0], lives=lives, installed=b["name"])


def cmd_char_restore(_a):
    try:
        names = json.load(open(CHAR_INSTALLED, encoding="utf-8")).get("files") or ["DataPC.forge"]
    except (OSError, ValueError):
        names = ["DataPC.forge"]
    for n in names:
        if n != "DataPC.forge":
            install.restore(n)
    src, dest = install.restore("DataPC.forge")
    try:
        os.remove(CHAR_INSTALLED)
    except OSError:
        pass
    return dict(original=src, live=dest)


def cmd_animation(a):
    """The persona's look skinned by a clip (default: its menu idle) -> an .ac3anim the app plays."""
    import charview
    return charview.run_child(["animation", str(int(a["persona"])), json.dumps(a.get("rows") or {}), a.get("clip") or "",
                               json.dumps(a.get("meshes") or {}), json.dumps(a.get("materials") or {})], log=log)


def cmd_sp_maps(_a):
    """The install's SP maps and the hosts an area can go onto."""
    import splib
    import sparea
    return dict(maps=splib.sp_maps(), hosts=list(sparea.HOSTS))


def cmd_sp_overview(a):
    import sparea
    return sparea.overview(a["sp_map"], log=log)


def cmd_sp_preview(a):
    import sparea
    return sparea.preview(a["sp_map"], a["box"], log=log)


def cmd_sp_build(a):
    """The SP-area conversion (a child process; minutes) -> its result (dest: the new map's archive)."""
    import sparea
    return sparea.run_child(a["request"], log=log)


def cmd_import_maps(_a):
    """The other games' installs and their maps with an import recipe."""
    import mapimport
    return mapimport.catalogue(log=log)


def cmd_import_build(a):
    """A map imported from another game (a child process; minutes) -> its result (dest: the new map's archive)."""
    import mapimport
    return mapimport.run_child(a["request"], log=log)


def cmd_mp_template(_a):
    from ac3editor import mpmaps
    return dict(source=mpmaps.default_source())


def cmd_new_mp_map(a):
    from ac3editor import mpmaps
    return mpmaps.create(a["name"], a["source"], log=log)


def cmd_new_map_names(_a):
    """The names a new Brotherhood map can have: the worlds its map menu lists that have no map."""
    from ac2editor import newmap
    return dict(names=list(newmap.slots()))


def cmd_new_map(a):
    """A new, empty Brotherhood map -> its archive."""
    from ac2editor import newmap
    return dict(dest=newmap.create(a["name"], log=log))


def cmd_assets(a):
    path, metas = library.asset_scene(a["keys"], log=log)
    return dict(cache=path, keys=a["keys"], assets=metas)


def cmd_building_ground(a):
    b = backends.for_archive(a["archive"])
    if not b.can("ground"):
        return dict(ok=False, note=f"Ground carry is not supported for {b.profile().short} maps")
    return plan.building_ground(a["archive"], a["uids"], a.get("current", {}))


def cmd_select_building(a):
    path = os.path.abspath(a["archive"])
    return backends.for_archive(path).select_building(
        path, a["uids"], a.get("current", {}), a.get("removed", []), log=log,
    )


def cmd_nav(a):
    """The crowds' navmesh of a map for the viewport: edges by kind, waypoints and links, crowd routes."""
    path = os.path.abspath(a["archive"])
    from ac2editor import gameread
    if gameread.game_of(path) or backends.for_archive(path).game == "AC1":    # (read only: ac2editor/navread.py)
        from ac2editor import navread
        return navread.cached(path, log=log)
    backends.require_cap(path, "navmesh", "Navmesh")
    import navview
    return navview.nav_data(path)


_preview = None                       # the preview's child process, while it works


def cmd_nav_preview(a):
    """Where people will be able to walk on a new Brotherhood map as it is edited (navpreview.py, a child process)."""
    global _preview
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "navpreview.py")], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _preview = p
    out, err = p.communicate(json.dumps(dict(archive=a["archive"], request=a["request"], at=a.get("at"))))
    try:
        res = json.loads(out.strip().split("\n")[-1])
    except ValueError:
        raise RuntimeError((err.strip().split("\n") or ["no answer"])[-1]) from None
    if res.get("error"):
        raise RuntimeError(res["error"])
    return res


def cmd_climb(a):
    """Where the open map can be climbed: every climb edge (and its owner), the no-climb collision triangles."""
    path = os.path.abspath(a["archive"])
    return backends.for_archive(path).climb_data(path, log=log)


def cmd_limits(a):
    """What can't be done to the open map's objects (asked again while it isn't ready)."""
    path = os.path.abspath(a["archive"])
    return backends.for_archive(path).limits(path)


def cmd_climb_preview(a):
    """The climbing Build will generate for some objects of the request (climbpreview.py): world edges per target."""
    path = os.path.abspath(a["archive"])
    return backends.for_archive(path).climb_preview(path, a["request"], a["targets"], log=log)


def cmd_blend(a):
    """The map's blend groups (their NPC slots) and the stock maps' blend groups to place."""
    path = os.path.abspath(a["archive"])
    backends.require_cap(path, "blend", "Blend groups")
    import blendview
    return blendview.blend_data(path)


def cmd_mapsettings(a):
    """The Map panel: the map's lighting controls, presets and curves, its kill height and view distance."""
    path = os.path.abspath(a["archive"])
    backends.require_cap(path, "map_settings", "Map settings")
    import mapsettings
    return mapsettings.read(path)


def cmd_mapsettings_preview(a):
    """The curves as the panel's settings would leave them, and what they'd warn about."""
    path = os.path.abspath(a["archive"])
    backends.require_cap(path, "map_settings", "Map settings")
    import mapsettings
    res = mapsettings.preview(path, a.get("settings") or {})
    res["errors"], res["warnings"] = mapsettings.check(path, a.get("settings") or {})
    return res


def cmd_boundaries(a):
    """Every out-of-bounds area and gameplay zone of a map, with its corners and modes."""
    path = os.path.abspath(a["archive"])
    if not backends.for_archive(path).can("spawns"):
        return dict(areas=[])
    import spawnview
    return dict(areas=spawnview.boundary_data(path))


def cmd_gameplay(a):
    """The map's gameplay objects (each with its members / companions) and the stock ones to place."""
    path = os.path.abspath(a["archive"])
    if not backends.for_archive(path).can("gameplay"):
        return dict(objects=[], templates=[])
    import gameplayview
    return gameplayview.data(path)


def cmd_people(a):
    """A Brotherhood singleplayer map's NPC groups (guards, factions, civilians) and civilian areas, to be shown."""
    path = os.path.abspath(a["archive"])
    if backends.for_archive(path).game == "AC1":       # (its NPC traps: ac1_people.py)
        import ac1_people
        res = ac1_people.cached(path, log=log)
        return dict(groups=res["groups"], areas=res["areas"])
    from ac2editor import npcview
    res = npcview.cached(path, log=log)
    return dict(groups=[g for g in res["groups"] if not g["name"].startswith("Studio_")], areas=res["areas"])


def cmd_missions(a):
    """A singleplayer map's missions (DataPC.forge's, those with pieces in this map), to be shown."""
    path = os.path.abspath(a["archive"])
    if backends.for_archive(path).game == "AC1":       # (read only: ac1_missions.py)
        import ac1_missions
        return ac1_missions.cached(path, a.get("language") or "English", log=log)
    from ac2editor import missionview
    return missionview.cached(path, a.get("language") or "English", log=log)


def cmd_map_check(a):
    """The spawn and boundary edits of a request checked as the build will (spawns.problems, the new boundaries):
    -> {errors, warnings, counts: {mode record: {kind label: n}}}."""
    path = os.path.abspath(a["archive"])
    if not backends.for_archive(path).can("spawns"):
        return dict(errors=[], warnings=[], counts={})
    import spawnview
    from ac3editor import ground, spawns
    req = a.get("request") or {}
    sinfo = plan.spawns_of(path)
    _md, gr, _v = plan.ground_of(path)
    errors, warnings, _ch, final = spawnview.check(
        path, req, sinfo=sinfo, areas=plan.areas_of(path), pairs=list(plan.pairs_of(path).values()),
        floor=lambda x, y, top: ground.surface(gr, x, y, top, ()))
    if final is None:
        final = {r: {u: (sp.kind, sp.matrix) for u, sp in here.items()} for r, here in spawns.active(sinfo).items()}
    counts = {}
    for r, here in final.items():
        c = counts.setdefault(r, {})
        for kind, _m in here.values():
            k = spawns.kind_label(tuple(kind))
            c[k] = c.get(k, 0) + 1
    # the Artifact Assault territories as the edited divider / outer edge cut them (the app draws these meanwhile)
    terr = {}
    dividers = spawnview.split_boundaries(req.get("boundaries"))[1]
    if dividers and not errors:
        try:
            polys, _q, _r = spawnview.territory_polygons(path, dividers, list(plan.pairs_of(path).values()))
            terr = {u.hex(): [np.asarray(q, float)[:, :2].round(3).tolist() for q in pcs] for u, pcs in polys.items()}
        except ValueError:
            pass
    return dict(errors=errors, warnings=warnings, counts=counts, territories=terr)


def cmd_build(a):
    req = a["request"]
    return backends.for_archive(req["archive"]).build_and_verify(req, log=log)


def cmd_install(a):
    dest = os.path.abspath(a["dest"])
    return backends.for_archive(dest).install(dest, log=log)


def cmd_restore(a):
    ap = os.path.abspath(a["archive"])
    return backends.for_archive(ap).restore(ap, log=log)


def cmd_status(a):
    ap = os.path.abspath(a["archive"])
    return backends.for_archive(ap).status(ap)


COMMANDS = {k[4:]: v for k, v in globals().items() if k.startswith("cmd_")}


def _answer(fn, req, rid):
    try:
        send({"id": rid, "ok": True, "result": fn(req)})
    except Exception as e:  # noqa: BLE001 - every failure goes back to the app
        for tl in traceback.format_exc().rstrip().split("\n"):
            log(tl)
        send({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})


def _aside(req):
    """Whether a map's climbing is read by a child process: the worker goes on answering meanwhile."""
    try:
        return backends.for_archive(os.path.abspath(req["archive"])).climb_aside
    except Exception:  # noqa: BLE001
        return False


def main():
    send({"log": f"engine ready (protocol {PROTOCOL}, Python {sys.version.split()[0]})"})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError as e:
            send({"id": None, "ok": False, "error": f"bad request: {e}"})
            continue
        rid, cmd = req.get("id"), req.get("cmd")
        if cmd == "quit":
            if _preview is not None and _preview.poll() is None:
                _preview.kill()
            send({"id": rid, "ok": True, "result": {}})
            break
        fn = COMMANDS.get(cmd)
        if fn is None:
            send({"id": rid, "ok": False, "error": f"unknown command {cmd!r}"})
            continue
        if cmd in ("nav_preview", "people", "missions") or cmd == "climb" and _aside(req):
            threading.Thread(target=_answer, args=(fn, req, rid), daemon=True).start()
        else:
            _answer(fn, req, rid)


if __name__ == "__main__":
    main()
