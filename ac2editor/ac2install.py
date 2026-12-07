"""Install, backup, restore, and status helpers for Assassin's Creed II archives.

Originals are stored in <workspace>/originals/AC2/ and never overwritten once kept.
Refuses to write into the live game folder while AssassinsCreedIIGame.exe is running.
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


def profile():
    return games.profile("AC2", "SP")


def live_dir():
    inst = profile().install()
    if not inst.get("found") or not inst.get("mp_dir"):
        raise FileNotFoundError("Assassin's Creed II install folder not found")
    return inst["mp_dir"]


def originals_dir():
    return os.path.join(WORK, "originals", "AC2")


def original_of(name):
    return os.path.join(originals_dir(), name)


def is_game_running():
    exe = profile().exe_name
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


def keep_original(name, log=None):
    """Copy the live game's `name` into <workspace>/originals/AC2/ once before first overwrite."""
    kept = original_of(name)
    live = os.path.join(live_dir(), name)
    if os.path.exists(kept) or not os.path.exists(live):
        return False
    os.makedirs(originals_dir(), exist_ok=True)
    if log:
        log(f"ac2: keeping original {name} ({os.path.getsize(live) / 2**20:.0f} MB) in {originals_dir()}")
    _copy(live, kept + ".part")
    os.replace(kept + ".part", kept)
    return True


def is_original(name):
    try:
        live = os.path.join(live_dir(), name)
    except FileNotFoundError:
        return False
    orig = original_of(name)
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


def install(path, log=None):
    if is_game_running():
        raise RuntimeError(f"Assassin's Creed II is running ({profile().exe_name}) - close it before installing")
    name = os.path.basename(path)
    dest = os.path.join(live_dir(), name)
    if not os.path.exists(dest):
        raise FileNotFoundError(f"Assassin's Creed II has no {name} in {live_dir()}")
    keep_original(name, log=log)
    _copy(path, dest)
    return dest


def restore(name):
    if is_game_running():
        raise RuntimeError(f"Assassin's Creed II is running ({profile().exe_name}) - close it before restoring")
    src = original_of(name)
    if not os.path.exists(src):
        raise FileNotFoundError(f"no original backup for {name} in {originals_dir()}")
    dest = os.path.join(live_dir(), name)
    _copy(src, dest)
    return src, dest


def status(archive):
    ap = os.path.abspath(archive)
    name = os.path.basename(ap)
    prof = profile()
    inst = prof.install()
    ldir = inst.get("mp_dir") or os.path.dirname(ap)
    live = os.path.join(ldir, name)
    orig = original_of(name)
    orig_exists = os.path.exists(orig)
    is_orig = is_original(name) if inst.get("found") else True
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
        game_key="AC2",
        readonly=False,
    )
