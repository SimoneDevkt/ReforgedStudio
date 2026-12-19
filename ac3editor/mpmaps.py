"""Independent AC3MP maps for clients with embedded mod settings (test18+).

The template is a local input. A project owns its source forge and UI, and verified
builds export a separate package so editing never changes a live game installation.
"""
import gc
import hashlib
import json
import re
import shutil
import struct
import time
import uuid
from pathlib import Path

from . import archive, blankmap as blank, mapdata as M
from .workspace import WORK
from datafile import compress, decompress
from forge_write import ArchiveImage, set_entry_key, set_payload, write

FISHER = "2bf6ab1d7340860322d256a602a84e67ff465d22ba5dbccf68fa6ace8043bde8"
FLOOR = "4f1146eadf3c91966dbb3cae0b7ef4af4bc36903ac3e2c0bd618ab8b8b41e1f8"
PICTURES = "188fa751ffb88d5fff8a30ee3275f7607738b40287cba01b9681ddedf46af138"
OLD = b"ACGA_FisherVillage"
ROOT = Path(WORK) / "ac3mp"
PATTERN = re.compile(r"DataPC_AC3MP_RS_M[0-9a-f]{8}\.forge", re.I)


def u32(value):
    return struct.pack("<I", value)


class Identity:
    """A stable block of 32 IDs. The last 16 are the two UI resources and their children."""
    def __init__(self, title):
        self.title = title.strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 _-]{0,46}", self.title):
            raise ValueError("Use 1-47 letters (A-Z), digits, spaces, underscores or hyphens")
        key = hashlib.sha256(("RS:AC3MP:" + self.title.lower()).encode("ascii")).digest()
        self.base = 0x6A000000 | (int.from_bytes(key[:4], "little") & 0x01FFFFE0)
        self.index = 6000 + int.from_bytes(key[4:6], "little") % 59000
        self.world = self.base + 1
        self.slot = self.base + 2
        self.stem = f"AC3MP_RS_M{self.slot:08x}"
        self.package = f"RS_{self.slot:08x}"
        self.map = f"DataPC_{self.stem}.forge"
        self.ui = f"DataPC_{self.stem}_UI.forge"

    def definition(self):
        def obj(kind, prefix, uid, body):
            name = prefix + self.stem.encode("ascii")
            data = b"\x01" + u32(uid) + u32(kind) + body
            return struct.pack("<III", kind, len(data), len(name)) + name + b"\0" + data

        def strings(offset):
            def string(n, key, value):
                return (u32(self.base + n) + u32(0x81A7045D) + u32(self.base + key)
                        + u32(len(value)) + value.encode("utf-16le"))
            return string(offset, 8, self.title) + b"\0\0" + string(offset + 1, 9, "")

        top, preview = u32(self.base + 17), u32(self.base + 25)
        objects = obj(0x8E060F5C, b"MpWorld_", self.slot,
                      b"\0" + u32(self.world) + struct.pack("<f", 12) + b"\0" + strings(4)
                      + b"\0" + top + b"\0" + preview)
        objects += obj(0x2499664C, b"Map_", self.base + 3,
                       preview + u32(self.index) + strings(6) + bytes(6) + b"\x01\0" + u32(self.slot))
        return (b"AC3MPMS1" + u32(len(objects)) + objects + u32(1) + u32(self.world)
                + u32(0xFBB63E47) + u32(len(self.stem)) + self.stem.encode("ascii"))


def is_map(path):
    return bool(PATTERN.fullmatch(Path(path).name))


def identity(path):
    path = Path(path)
    item = Identity(json.loads((path.parent / "map.json").read_text(encoding="utf-8"))["title"])
    if path.name != item.map:
        raise ValueError("The map's name and map.json do not match")
    return item


def projects():
    for path in sorted(ROOT.glob("RS_*/DataPC_AC3MP_RS_M????????.forge")):
        try:
            yield path, identity(path)
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            continue


def _store(image, record, data):
    packed = compress(data, first_chunk=M.mapwalk.first_chunk(data), pack=True)
    if decompress(packed) != data:
        raise ValueError(f"{record.name} compression mismatch")
    set_payload(image, record.index, packed)


def _world(src, dest, item):
    image = ArchiveImage.read(str(src))
    old, new = u32(blank.WORLD), u32(item.world)
    stem = item.stem.encode("ascii")
    count = 0
    with M.Forge(str(src)) as f:
        for record in f.records:
            if not record.size or record.name == "GlobalMetaFile":
                continue
            sf = image.files[record.index]
            if OLD in sf.meta:
                image.files[record.index] = sf._replace(meta=sf.meta.replace(OLD, stem),
                                                        header=sf.header.replace(OLD, stem))
            if record.name == OLD.decode():
                if sf.entry[8:12] != old:
                    raise ValueError("Unexpected World entry")
                set_entry_key(image, record.index, item.world)
            # This exact donor has references in the World directory, World body,
            # navigation managers, podiums and cameras. Leave local cell IDs alone.
            data = decompress(sf.payload)
            if old in data:
                count += data.count(old)
                _store(image, record, data.replace(old, new).replace(OLD, stem))
    if count != 30:
        raise ValueError(f"Unexpected World reference count ({count})")
    write(str(dest), image)


def _ui(src, dest, item):
    image = ArchiveImage.read(str(src))
    with M.Forge(str(src)) as f:
        for i, old, new in [(1, 0xE09DAC40, item.base + 16), (2, 0xE09DAC48, item.base + 24)]:
            # Remap the descriptor, its inline mip levels and texture. Leave pixels intact.
            record = f.records[i]
            p = M.mapwalk.Payload(record, f.read(record))
            desc, texture = p.objects
            body = desc["body"]
            for j in range(8):
                body = body.replace(u32(old + j), u32(new + j))
            data = M.mapwalk.rebuild([
                (new + 1, M.mapwalk.object_bytes(desc, body), desc["filter"]),
                (new + 3, M.mapwalk.object_bytes(texture, texture["body"][:2] + u32(new + 3)
                                                 + texture["body"][6:]), texture["filter"]),
            ], p.filter_table)
            set_entry_key(image, i, new + 1)
            _store(image, record, data)
        set_payload(image, 3, item.definition())
    write(str(dest), image)


def check(path, item):
    with M.Forge(str(path)) as f:
        rec = f.records[1]
        world = M.mapwalk.Payload(rec, f.read(rec)).objects[0]
        if (rec.name != item.stem or world["serial"] != item.world
                or world["body"][2:6] != u32(item.world) or world["type"] != 0xFBB63E47):
            raise ValueError("Wrong World in map archive")
    with M.Forge(str(path.with_name(item.ui))) as f:
        if f.read(f.records[3]) != item.definition():
            raise ValueError("Wrong embedded AC3MP settings")
        for i in (1, 2):
            objects = M.mapwalk.Payload(f.records[i], f.read(f.records[i])).objects
            if [o["serial"] for o in objects] != [item.base + 8*i + j for j in (9, 11)]:
                raise ValueError("Wrong UI picture IDs")


def export(source, built, log=print):
    source, built = Path(source), Path(built)
    item = identity(source)
    if built.name != item.map:
        raise ValueError("Build changed the map filename")
    out = built.parent / "AC3MP_Mods" / item.package
    out.mkdir(parents=True, exist_ok=False)
    lines = [f"mod {item.package} 1.0", f"map {item.slot:08x} {item.title}"]
    for path in (built, source.with_name(item.ui)):
        target = out / path.name
        shutil.copyfile(path, target)
        lines.append(f"file {path.name} multi\\{path.name} {target.stat().st_size} {blank.digest(target)}")
    check(out / item.map, item)
    lines.append(f"mount multi\\{item.ui}")
    (out / "mod.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    log(f"AC3MP package {out} (playlist 40 map ID {item.slot})")
    return dict(package=str(out), mpworld=item.slot)


def default_source():
    mods = Path(M.paths.AC3).parent / "AC3MP_Mods"
    candidates = (ROOT / "template", mods / "Arena_v2", mods / "FisherVillage")
    return next((str(p / blank.MAP) for p in candidates if (p / blank.MAP).is_file()
                 and (p / blank.UI).is_file()), "")


def _publish(folder, dest):
    # Windows refuses to rename a directory while a reader still holds one of its files.
    for delay in (0.1, 0.3, 0.6, 1.0):
        try:
            return folder.rename(dest)
        except PermissionError:
            gc.collect()
            time.sleep(delay)
    return folder.rename(dest)


def create(title, source, log=print):
    item = Identity(title)
    dest = ROOT / item.package
    if dest.exists():
        raise ValueError("This map already exists. Open it from Maps or choose another name.")
    if any(other.index == item.index for _, other in projects()):
        raise ValueError("Unlock index already in use. Choose another name.")
    src = Path(source)
    ui = src.with_name(blank.UI) if src.name else None
    if src.name != blank.MAP or not ui.is_file() or blank.digest(ui) != PICTURES:
        raise ValueError(f"Select {blank.MAP} beside its test18+ UI archive")
    digest = blank.digest(src)
    if digest not in (FISHER, FLOOR):
        raise ValueError("Expected the original Fisher Village 1.0 map or the corrected Arena 1.1")
    work = ROOT / (".creating-" + uuid.uuid4().hex)
    work.mkdir(parents=True)
    try:
        seed = work / "template"
        if digest == FISHER:
            seed.mkdir()
            floor = seed / blank.MAP
            blank.build(str(src), str(floor), work, log)
            archive.pack(str(floor), str(src), log=log, workers=1)
        else:
            floor = src
        log(f"Creating {item.title} (MpWorld {item.slot:08x}, World {item.world:08x})")
        project = work / item.package
        project.mkdir()
        path = project / item.map
        _world(floor, path, item)
        _ui(ui, project / item.ui, item)
        check(path, item)
        report = blank.verify(str(src), str(path))
        (project / "checks.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        metadata = dict(title=item.title, world=item.world, mpworld=item.slot, unlock_index=item.index)
        (project / "map.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        req = dict(studio_project=1, title=item.title, archive=str(dest / item.map), carry_ground=False)
        (project / "Map.ac3proj").write_text(json.dumps(req, indent=2), encoding="utf-8")
        result = export(path, path, log=lambda _: None)
        if not (ROOT / "template").exists():
            seed.mkdir(exist_ok=True)
            if floor != seed / blank.MAP:
                shutil.copyfile(floor, seed / blank.MAP)
            shutil.copyfile(ui, seed / blank.UI)
            _publish(seed, ROOT / "template")
        _publish(project, dest)
        result["package"] = str(dest / "AC3MP_Mods" / item.package)
        log(f"AC3MP package {result['package']} (playlist 40 map ID {item.slot})")
        return dict(dest=req["archive"], **result)
    finally:
        try:
            shutil.rmtree(work)
        except PermissionError as exc:
            log(f"Temporary files still open in {work}: {exc}")
