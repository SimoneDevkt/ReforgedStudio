"""Optional tests on owned original SP fixtures. Never install to the actual game.
Set AC1_PARADISE_ARCHIVE, AC1_TEST_EXE, ACR_TEST_ARCHIVE and ACR_TEST_EXE.
"""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
for p in (ROOT,ROOT/'forgelib',ROOT/'forgelib'/'maps',ROOT/'studio'/'engine'):
    sys.path.insert(0,str(p))


class NativeSPTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('AC1_PARADISE_ARCHIVE') and os.environ.get('AC1_TEST_EXE'),'AC1 fixture required')
    def test_ac1_copy_remove(self):
        import ac1_native as N
        import ac1_build as B
        from ac1_topology import identity_slots
        from ac1_reflection import scan
        src=Path(os.environ['AC1_PARADISE_ARCHIVE']);exe=Path(os.environ['AC1_TEST_EXE']);before=B.digest(src)
        uid=bytes.fromhex('b297c610')
        row=next(r for _,rs in N.read_records(src) for r in rs if r.uid==uid)
        mat=N.matrix(row.body);mat[3,0]+=.25
        with tempfile.TemporaryDirectory() as td:
            res=B.build(dict(archive=str(src),copies=[dict(uid=uid.hex(),matrix=mat.ravel().tolist())]),td,exe=exe)
            self.assertTrue(res['verified']);self.assertEqual(res['unchanged_records'],121)
            copy_uid=bytes.fromhex(res['created'][0]);found=[]
            for rec,rs in N.read_records(res['dest']):
                for r in rs:
                    if r.uid==copy_uid:
                        found.append(r);self.assertIn(copy_uid,N.cell_objects(next(g for g in rs if g.kind==N.H('GridCellDataBlock'))))
                        np.testing.assert_allclose(N.matrix(r.body),mat)
            self.assertEqual(len(found),1)
            known={h:t['name'] for h,t in scan(exe)['types'].items()}
            self.assertEqual(len(identity_slots(found[0],known)),len(identity_slots(row,known)))
            self.assertTrue(set(identity_slots(found[0],known)).isdisjoint(identity_slots(row,known)))
            res=B.build(dict(archive=str(src),removes=[uid.hex()]),td,exe=exe)
            self.assertTrue(res['verified']);self.assertFalse(any(r.uid==uid for _,rs in N.read_records(res['dest']) for r in rs))
            self.assertEqual(B.digest(src),before)

    @unittest.skipUnless(os.environ.get('ACR_TEST_ARCHIVE') and os.environ.get('ACR_TEST_EXE'),'ACR fixture required')
    def test_acr_transform_copy_remove(self):
        import acr_sp_edit as E
        src=Path(os.environ['ACR_TEST_ARCHIVE']);schema=E.schema_for(os.environ['ACR_TEST_EXE']);before=E.digest(src)
        census=E.survey(src,schema);uid=bytes.fromhex('0f40431d')
        m=np.frombuffer(census['allowed'][uid][3],'<f4').copy().reshape(4,4)
        a=np.deg2rad(10);c,s=np.cos(a),np.sin(a);m[:3,:3]=m[:3,:3]@np.array([[c,s,0],[-s,c,0],[0,0,1]]);m[3,0]+=.25
        with tempfile.TemporaryDirectory() as td, patch.object(E.acrlib,'root',return_value=None):
            for label,kwargs in [('move',dict(moves=[dict(uid=uid.hex(),matrix=m.ravel().tolist())])),
                                 ('copy',dict(moves=[],copies=[dict(uid=uid.hex(),matrix=m.ravel().tolist())])),
                                 ('remove',dict(moves=[],removes=['4340431d']))]:
                dest=Path(td)/label/src.name;details={}
                self.assertEqual(E.translate_archive(src,dest,schema=schema,result=details,**kwargs),(348,1))
                self.assertEqual(E.digest(src),before)
                if label=='copy':self.assertEqual(len(details['created']),1)
                if label=='remove':self.assertEqual(details['removed'],1)

    def test_ac1_install_restore_hashes(self):
        import ac1_install as I
        import ac1_sp
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);game=root/'game';work=root/'work';game.mkdir()
            name='DataPC_LoadingRoom2.forge';live=game/name;live.write_bytes(b'original fixture')
            folder=work/'edits'/'AC1'/'ac1_fixture';folder.mkdir(parents=True);dest=folder/name;dest.write_bytes(b'changed fixture')
            manifest=dict(game='AC1',edition='SP',name=name,verified=True,source_sha256=I.digest(live),build_sha256=I.digest(dest))
            I.atomic_json(folder/I.MANIFEST,manifest)
            with patch.object(I,'roots',return_value=(game,work)), patch.object(I,'running_check'), patch.object(ac1_sp,'experimental',return_value=True):
                self.assertEqual(I.install(dest)['live'],str(live));self.assertEqual(live.read_bytes(),b'changed fixture')
                self.assertEqual(I.restore(live)['live'],str(live));self.assertEqual(live.read_bytes(),b'original fixture')
                dest.write_bytes(b'tampered fixture')
                with self.assertRaises(ValueError):I.install(dest)
                self.assertEqual(live.read_bytes(),b'original fixture')

if __name__=='__main__':unittest.main()
