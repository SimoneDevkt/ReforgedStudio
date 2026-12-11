"""Install, backup, restore, and status helpers for native Scimitar SP archives (AC2, ACB, ...).

Originals are stored in <workspace>/originals/<GAME>/ and never overwritten once kept.
Refuses to write into the live game folder while the game's executable is running.
"""
import os
import shutil
import subprocess

from ac3editor import games
from ac3editor.workspace import WORK

FIX_PERM = (
    "the game's {name} is owned by Administrators (or read-only), so your account can't write it. "
    "Once, in PowerShell run as administrator: icacls \"{dest}\" /setowner \"{user}\" "
    "then icacls \"{dest}\" /grant \"{user}:F\""
)


def profile(game="AC2"):
    return games.profile(game, "SP")


def live_dir(game="AC2"):
    prof = profile(game)
    inst = prof.install()
    if not inst.get("found") or not inst.get("mp_dir"):
        raise FileNotFoundError(f"{prof.title} install folder not found")
    return inst["mp_dir"]


def originals_dir(game="AC2"):
    return os.path.join(WORK, "originals", game.upper())


def original_of(name, game="AC2"):
    return os.path.join(originals_dir(game), name)


def is_game_running(game="AC2"):
    exe = profile(game).exe_name
    try:
        r = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return exe.encode("ascii").lower() in (r.stdout or b"").lower()
    except OSError:
        return False


def _copy(src, dest):
    try:
        shutil.copyfile(src, dest)
    except PermissionError:
        user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
        raise PermissionError(FIX_PERM.format(name=os.path.basename(dest), dest=dest, user=user)) from None


def keep_original(name, log=None, game="AC2"):
    """Copy the live game's `name` into <workspace>/originals/<GAME>/ once before first overwrite."""
    kept = original_of(name, game=game)
    live = os.path.join(live_dir(game), name)
    if os.path.exists(kept) or not os.path.exists(live):
        return False
    os.makedirs(originals_dir(game), exist_ok=True)
    if log:
        log(f"{game.lower()}: keeping original {name} ({os.path.getsize(live) / 2**20:.0f} MB) in {originals_dir(game)}")
    _copy(live, kept + ".part")
    os.replace(kept + ".part", kept)
    return True


def is_original(name, game="AC2"):
    try:
        live = os.path.join(live_dir(game), name)
    except FileNotFoundError:
        return False
    orig = original_of(name, game=game)
    if not os.path.exists(live):
        return False
    if not os.path.exists(orig):
        return True
    if os.path.getsize(live) != os.path.getsize(orig):
        return False
    with open(live, "rb") as a, open(orig, "rb") as b:
        while True:
            x, y = a.read(1 << 22), b.read(1 << 22)
            if x != y:
                return False
            if not x:
                return True


def install(path, log=None, game="AC2"):
    prof = profile(game)
    if is_game_running(game):
        raise RuntimeError(f"{prof.title} is running ({prof.exe_name}) - close it before installing")
    name = os.path.basename(path)
    dest = os.path.join(live_dir(game), name)
    if not os.path.exists(dest) and not os.path.exists(original_of(name, game=game)):     # (but for a new map)
        raise FileNotFoundError(f"{prof.title} has no {name} in {live_dir(game)}")
    keep_original(name, log=log, game=game)
    _copy(path, dest)
    return dest


def restore(name, game="AC2"):
    prof = profile(game)
    if is_game_running(game):
        raise RuntimeError(f"{prof.title} is running ({prof.exe_name}) - close it before restoring")
    src = original_of(name, game=game)
    if not os.path.exists(src):
        raise FileNotFoundError(f"no original backup for {name} in {originals_dir(game)}")
    dest = os.path.join(live_dir(game), name)
    _copy(src, dest)
    return src, dest


def status(archive, game="AC2"):
    ap = os.path.abspath(archive)
    name = os.path.basename(ap)
    prof = profile(game)
    inst = prof.install()
    ldir = inst.get("mp_dir") or os.path.dirname(ap)
    live = os.path.join(ldir, name)
    orig = original_of(name, game=game)
    orig_exists = os.path.exists(orig)
    is_orig = is_original(name, game=game) if inst.get("found") else True
    ref = orig if orig_exists else live

    def same(p, q):
        return os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(q))

    from_orig = same(ref, ap) or (same(live, ap) and is_orig)
    return dict(
        live=live,
        exists=os.path.exists(live),
        original=is_orig,
        release=ref,
        game=inst.get("root") or ldir,
        exe=inst.get("exe") or os.path.join(ldir, prof.exe_name),
        from_release=from_orig,
        game_key=prof.game,
        readonly=False,
    )
