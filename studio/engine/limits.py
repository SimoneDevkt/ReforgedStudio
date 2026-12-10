"""What Build can't do to the open map's objects, worked out once per map in a child process (about a minute)."""
import json
import os
import subprocess
import sys
from pathlib import Path

_jobs = {}          # {file: the child process that writes it}


def ask(path, args):
    """{'ready': bool, 'objects': {uid: {'remove' / 'copy': why}}} from `path`; `args` is the Python command that
    writes it, started the first time. Ask again until it is ready."""
    path = Path(path)
    if path.is_file():
        return dict(ready=True, objects=json.loads(path.read_text(encoding='utf-8')))
    path.parent.mkdir(parents=True, exist_ok=True)
    p = _jobs.get(path)
    if p is None:
        log = open(path.with_suffix('.log'), 'w', encoding='utf-8')
        p = _jobs[path] = subprocess.Popen([sys.executable, *args], stdout=log, stderr=log,
                                           env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        log.close()
    if p.poll() is not None and not path.is_file():
        raise RuntimeError(path.with_suffix('.log').read_text(encoding='utf-8', errors='replace').strip()[-400:])
    return dict(ready=False)
