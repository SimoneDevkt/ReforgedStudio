"""Synthetic and optional original AC1 fixture tests (no game data distributed)."""
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
for p in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps',ROOT/'studio'/'engine'):
    sys.path.insert(0,str(p))
import ac1_native as N


def fixture():
    body=b'\0'+struct.pack('<II',123,N.H('Entity'))+b'opaque'
    row=struct.pack('<III',N.H('Entity'),len(body)-1,4)+b'Test'+body
    return [struct.pack('<HII',1,123,len(row)),row]


class NativeTests(unittest.TestCase):
    def test_rows(self):
        c=fixture();r=N.rows(c)[0]
        self.assertEqual((r.serial,r.name,r.uid),(123,'Test',struct.pack('<I',123)))
        self.assertEqual(N.decode_chunked(N.stored_chunks(c),lambda *_:self.fail('Stored blocks must not decompress')),c)

    def test_corruption(self):
        c=fixture();bad=bytearray(N.stored_chunks(c));bad[-1]^=1
        with self.assertRaises(ValueError):N.decode_chunked(bad,lambda *_:None)
        with self.assertRaises(ValueError):N.rows([c[0]+b'x',c[1]])
        with self.assertRaises(ValueError):N.rows([c[0],c[1]+b'x'])
        with self.assertRaises(ValueError):N.rows([c[0],c[1][:-1]])

    @unittest.skipUnless(os.environ.get('AC1_TEST_ARCHIVE'),'Set AC1_TEST_ARCHIVE to your original LoadingRoom2')
    def test_loading_room(self):
        from forge import Forge
        p=Path(os.environ['AC1_TEST_ARCHIVE'])
        with tempfile.TemporaryDirectory() as td:
            with Forge(str(p)) as f:
                self.assertEqual(len(f.records),23)
                n=0
                for r in f.records:
                    if r.name=='GlobalMetaFile':continue
                    cs=N.decode_chunked(f.read(r));n+=len(N.rows(cs))
                    self.assertEqual(N.decode_chunked(N.stored_chunks(cs)),cs)
                self.assertEqual(n,286)
            md=N.load(p,Path(td)/'cache')
            self.assertEqual((len(md.entities),len(md.meshes),len(md.shapes)),(17,2,1))
            dst=Path(td)/p.name
            result=N.probe_move(p,dst,'3d18ed1b',[0.5,0,0])
            self.assertEqual(result['unchanged_records'],22)
            self.assertAlmostEqual(result['new_position'][0]-result['old_position'][0],0.5,places=5)

if __name__=='__main__':unittest.main()
