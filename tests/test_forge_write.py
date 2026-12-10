"""The archive writer's layout. FORGE_TEST_ARCHIVES: the games' own archives, separated by ';'."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT/'forgelib', ROOT/'forgelib'/'maps'):
    sys.path.insert(0, str(p))
import forge_write as W
from forge import Forge

ARCHIVES = [a for a in os.environ.get('FORGE_TEST_ARCHIVES', '').split(';') if a]


def cut(path):
    """The files whose header and links the game would read in two pieces."""
    out = []
    with Forge(str(path)) as f, open(path, 'rb') as raw:
        for r in f.records:
            raw.seek(r.offset+W.PAYLOAD_HEADER_SIZE)
            n = struct.unpack('<I', raw.read(4).ljust(4, b'\0'))[0]
            links = 4+8*n if 4+8*n <= r.size else 4
            if r.offset//W.READ_SIZE != (r.offset+W.PAYLOAD_HEADER_SIZE+links-1)//W.READ_SIZE:
                out.append(r.name)
    return out


class WholeTests(unittest.TestCase):
    def test_whole(self):
        linked = struct.pack('<I', 100)+bytes(800)
        size = W.PAYLOAD_HEADER_SIZE+len(linked)
        self.assertEqual(W._whole(W.READ_SIZE-size, linked), W.READ_SIZE-size)
        self.assertEqual(W._whole(W.READ_SIZE-size+1, linked), W.READ_SIZE)
        self.assertEqual(W._whole(W.READ_SIZE-100, b'\0'*4), W.READ_SIZE)
        self.assertEqual(W._whole(W.READ_ALIGN-100, b'\0'*4), W.READ_ALIGN)
        self.assertEqual(W._whole(12345, b'\xff'*8), 12345)          # (not a count of links)
        self.assertEqual(W._whole(W.READ_SIZE, b''), W.READ_SIZE)


@unittest.skipUnless(ARCHIVES, 'FORGE_TEST_ARCHIVES required')
class ArchiveTests(unittest.TestCase):
    def test_unchanged(self):
        """The games' own archives already follow the rule."""
        for a in ARCHIVES:
            with self.subTest(a):
                self.assertEqual(cut(a), [])
                img = W.ArchiveImage.read(a)
                with Forge(a) as f:
                    for r in f.records:
                        self.assertEqual(W._whole(r.offset, img.files[r.index].payload), r.offset, r.name)

    def test_moved_files_stay_whole(self):
        """A first file that grows moves every other one."""
        for a in ARCHIVES:
            for grow in (17, 1000):
                with self.subTest(f'{a} {grow}'), tempfile.TemporaryDirectory() as td:
                    img = W.ArchiveImage.read(a); i = img.order[1]
                    W.set_payload(img, i, bytes(img.files[i].payload)+bytes(grow))
                    dst = Path(td)/'x.forge'
                    W.write(str(dst), img)
                    self.assertEqual(cut(dst), [])
                    with Forge(a) as f, Forge(str(dst)) as g:
                        self.assertEqual([r.name for r in f.records], [r.name for r in g.records])
                        for r, s in zip(f.records, g.records):
                            self.assertEqual(f.read(r) + (bytes(grow) if r.index == i else b''), g.read(s))


if __name__ == '__main__':
    unittest.main()
