"""V3 tests; original game files stay outside the repository."""
from collections import Counter
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
for p in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps',ROOT/'studio'/'engine'):
    sys.path.insert(0,str(p))
import ac1_native as N
import ac1_sample as S
import ac1_reflection as R


def row(kind,uid,tail=b''):
    h=N.H(kind);body=b'\0'+uid+struct.pack('<I',h)+tail
    raw=struct.pack('<III',h,len(body)-1,0)+body
    return N.Row(1,h,kind,body,raw)


class TalalTests(unittest.TestCase):
    def test_uid_dedup(self):
        a=row('Entity',b'1234');b=row('Entity',b'5678');c=row('Entity',b'5678',b'changed')
        skipped=Counter()
        self.assertEqual(N.unique_rows([('A',a),('B',a),('C',b),('D',c)],skipped),[('A',a)])
        self.assertEqual(skipped['duplicate UID occurrence (identical)'],1)
        self.assertEqual(skipped['ambiguous UIDs omitted'],1)

    def test_cell_objects(self):
        r=row('GridCellDataBlock',b'abcd',struct.pack('<I',2)+b'12345678')
        self.assertEqual(N.cell_objects(r),[b'1234',b'5678'])
        with self.assertRaises(ValueError):N.cell_objects(row('GridCellDataBlock',b'abcd',struct.pack('<I',3)+b'12345678'))

    def test_select_budget(self):
        a=dict(index=1,size=10,markers={'EntityGroup':1});b=dict(index=2,size=5,markers={'GuidanceSystem':2})
        c=dict(index=3,size=20,markers={'EntityGroup':1,'GuidanceSystem':1,'MultiInertComponent':1})
        self.assertEqual(S.choose([a,b,c],15,8),[b,a]);self.assertEqual(S.choose([a,b,c],20,1),[c])
        self.assertEqual(S.choose([a,b,c],4,8),[])

    def test_marker_detection(self):
        r=row('Entity',b'1234',struct.pack('<I',N.H('GuidanceSystem')))
        self.assertEqual(S.markers([r,row('EntityGroup',b'5678')]),{'EntityGroup':1,'GuidanceSystem':1})

    @unittest.skipUnless(os.environ.get('AC1_TEST_EXE'),'Set AC1_TEST_EXE to original DX9')
    def test_reflection(self):
        d=R.scan(os.environ['AC1_TEST_EXE'])
        self.assertEqual((d['descriptors'],d['property_records']),(2164,8306))
        self.assertEqual(d['types'][N.H('EntityGroup')]['base'],N.H('Entity'))
        self.assertIn(N.H('GuidanceSystem'),d['types'])

    @unittest.skipUnless(os.environ.get('AC1_TALAL_ARCHIVE'),'Set AC1_TALAL_ARCHIVE to original Talal')
    def test_original(self):
        from forge import Forge
        p=Path(os.environ['AC1_TALAL_ARCHIVE'])
        with Forge(str(p)) as f:
            self.assertEqual(len(f.records),50)
        rr=[(rec.name,r) for rec,rows in N.read_records(p) for r in rows]
        self.assertEqual(len(rr),7245)
        counts=Counter(r.kind for _,r in rr)
        self.assertEqual(counts[N.H('Entity')],350)
        self.assertEqual(counts[N.H('Mesh')],259)
        self.assertFalse(S.markers([r for _,r in rr]))
        skip=Counter();unique=N.unique_rows(rr,skip)
        self.assertEqual(sum(r.kind==N.H('Entity') for _,r in unique),206)
        self.assertEqual(skip['duplicate UID occurrence (identical)'],1114)
        with tempfile.TemporaryDirectory() as td:
            md=N.load(p,Path(td)/'cache')
            self.assertEqual(len(md.entities),206)
            self.assertEqual(len(md.shapes),1)
            result=N.probe_move(p,Path(td)/p.name,'e4f35721',[0.5,0,0])
            self.assertEqual(result['unchanged_records'],49)
            self.assertAlmostEqual(result['new_position'][0]-result['old_position'][0],0.5,places=5)
            out=Path(td)/'sample.zip';manifest=S.export(p,out)
            self.assertEqual(manifest['data_records_scanned'],49)
            self.assertFalse(manifest['records'])
            with zipfile.ZipFile(out) as z:self.assertEqual(z.namelist(),['manifest.json'])


if __name__=='__main__':unittest.main()
