import struct
import unittest

import numpy as np

from ac3codec import Ref
from ac3editor import blankmap, mpmaps, newmodel, spawns


class MultiplayerMapTests(unittest.TestCase):
    def test_identity_is_stable_and_separate_from_fisher(self):
        arena = mpmaps.Identity("Arena")
        self.assertEqual(arena.slot, 0x6A080042)  # playlist 40 persists this value
        self.assertEqual(mpmaps.Identity(" arena ").slot, arena.slot)
        self.assertNotEqual(arena.world, blankmap.WORLD)
        self.assertNotEqual(arena.slot, blankmap.SLOT)
        other = mpmaps.Identity("Piazza Test")
        self.assertGreaterEqual(abs(other.base - arena.base), 32)
        self.assertNotEqual(other.index, arena.index)
        self.assertEqual(len(arena.stem), len(mpmaps.OLD))
        self.assertTrue(mpmaps.is_map(arena.map))
        self.assertFalse(mpmaps.is_map(arena.ui))
        self.assertFalse(mpmaps.is_map(blankmap.MAP))

    def test_manifest_title_limits(self):
        for title in (" ", "../arena", "a\nmap 00000000 b", "a" * 48, "a|b", "città"):
            with self.subTest(title=title), self.assertRaises(ValueError):
                mpmaps.Identity(title)

    def test_embedded_settings_as_read_by_client(self):
        for title in ("A", "Piazza Test", "x" * 47):
            item = mpmaps.Identity(title)
            data = item.definition()
            self.assertEqual(data[:8], b"AC3MPMS1")
            end = 12 + struct.unpack_from("<I", data, 8)[0]
            cursor = 12
            bodies = []
            for kind, prefix, uid in [(0x8E060F5C, "MpWorld_", item.slot), (0x2499664C, "Map_", item.base + 3)]:
                cls, size, n = struct.unpack_from("<III", data, cursor)
                self.assertEqual(cls, kind)
                cursor += 12
                self.assertEqual(data[cursor:cursor+n], (prefix + item.stem).encode())
                cursor += n
                body = data[cursor:cursor+size+1]
                self.assertEqual(struct.unpack_from("<BBII", body), (0, 1, uid, kind))
                self.assertIn(title.encode("utf-16le"), body)
                bodies.append(body)
                cursor += size + 1
            self.assertEqual(cursor, end)
            world, unlock = bodies
            self.assertEqual(struct.unpack_from("<If", world, 11), (item.world, 12.0))
            self.assertEqual(struct.unpack_from("<BIBI", world, len(world)-10),
                             (0, item.base + 17, 0, item.base + 25))
            self.assertEqual(struct.unpack_from("<II", unlock, 10), (item.base + 25, item.index))
            self.assertEqual(struct.unpack("<I", unlock[-4:])[0], item.slot)
            self.assertEqual(struct.unpack_from("<IIII", data, end), (1, item.world, 0xFBB63E47, len(item.stem)))
            self.assertEqual(data[end+16:], item.stem.encode())


class BlankMapTests(unittest.TestCase):
    def test_world_without_stand_in_table(self):
        self.assertFalse(newmodel.has_fake_cells({"FakeEntities": Ref(3, 0, bytes(4))}))
        self.assertTrue(newmodel.has_fake_cells({"FakeEntities": Ref(1, 0, b"\xe2C#\xdc")}))
        self.assertEqual(newmodel.morton(4, 4), 48)

    def test_floor_covers_grid_without_internal_walls(self):
        centres = set()
        for model in blankmap.floor_models([]):
            origin = model["matrix"][3, :3]
            centres.add(tuple(origin[:2]))
            top = 0
            for a, b, c in (model["verts"] + origin)[model["tris"]]:
                normal = np.cross(b - a, c - a)
                if normal[2]:
                    self.assertGreater(normal[2], 0)
                    self.assertEqual((a[2], b[2], c[2]), (0, 0, 0))
                    top += normal[2] / 2
                else:
                    self.assertTrue(any(a[i] == b[i] == c[i] and abs(a[i]) == 64 for i in [0, 1]))
            self.assertEqual(top, 32 * 32)
        self.assertEqual(centres, {(x, y) for x in range(-48, 49, 32) for y in range(-48, 49, 32)})

    def test_edge_starts_keep_clear_of_each_other(self):
        info = dict(modes={"match": dict(layer=b"L")}, spawns={})
        for i, x in enumerate([2.4, 3.6]):
            m = np.eye(4)
            m[3, :3] = (x, 6, 12)
            info["spawns"][i] = spawns.Spawn(i, str(i), "match", m, (spawns.START, 1), [b"L"], True)
        box = np.array([(0, 0), (12, 0), (12, 12), (0, 12)], dtype=float)
        areas = {1: dict(kind="oob", records=["match"], corners=box, closed=True, ref=None)}
        pos = blankmap.placements(info, areas)
        self.assertGreaterEqual(pos[0][3, 0], 3)
        self.assertGreaterEqual(np.linalg.norm(pos[0][3, :2] - pos[1][3, :2]), 1.1)
        self.assertTrue(all(m[3, 2] == 0.05 for m in pos.values()))
        self.assertEqual(info["spawns"][0].matrix[3, 2], 12)
