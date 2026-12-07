"""Reads the user's game once, after the first-run setup (worker `ingest`, a child process): the configuration's
problems, the maps the game folder holds, the personas (the Characters workspace's list), and the id census the
character builds draw new uids clear of - every result cached in the workspace, so later uses are instant.

    python studio/engine/ingest.py [--json]
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def ingest(log=print):
    t0 = time.time()
    from ac3editor import games, mapdata  # noqa: F401  (puts the forge code on the path)
    import paths
    import maps
    has_ac3 = bool(getattr(paths, "AC3", "")) and os.path.exists(os.path.join(paths.AC3, "DataPC.forge"))
    found_games = [p.title for p in games.profiles() if p.install().get("found")]
    problems = list(paths.check()) if (has_ac3 and hasattr(paths, "check")) else []
    out = dict(
        game=", ".join(found_games) if found_games else getattr(paths, "AC3", ""),
        workspace=getattr(paths, "WORKSPACE", ""),
        problems=problems,
    )
    ms = maps.known_maps()
    out["maps"] = len(ms)
    log(f"ingest: {len(ms)} maps across {len(found_games)} game(s)")
    if has_ac3 and not problems:
        import charview
        ps = charview.personas(log=log)
        out["personas"] = len(ps)
        import charnew
        ids = charnew.census(log=log)
        out["ids"] = int(len(ids))
    else:
        out["personas"] = 0
        out["ids"] = 0
    out["seconds"] = round(time.time() - t0, 1)
    log(f"ingest: done in {out['seconds']} s")
    return out


if __name__ == "__main__":
    as_json = "--json" in sys.argv
    log = (lambda m: print(m, file=sys.stderr, flush=True)) if as_json else print
    try:
        res = ingest(log)
    except Exception as e:  # noqa: BLE001
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(res) if as_json else json.dumps(res, indent=1))
