"""Synthetic tests only; real AC1 fixtures are not distributed with Studio."""
import importlib.util
import pathlib
import struct
import tempfile
import unittest
from unittest.mock import patch

MODULE = pathlib.Path(__file__).resolve().parents[1] / 'studio' / 'engine' / 'ac1_sp.py'
spec = importlib.util.spec_from_file_location('ac1_sp', MODULE)
ac1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac1)


class AC1Tests(unittest.TestCase):
    def test_map_names(self):
        self.assertEqual(ac1.world_name('DataPC_SolomonTemple.forge'), 'Solomon Temple')
        self.assertEqual(ac1.world_name('DATAPC_LOADINGROOM2.FORGE'), 'Loading Room')
        for name in ('DataPC.forge', 'DataPC_Common.forge', 'DataPC_Extra.forge',
                     'DataPC_StreamedSounds.forge', 'DataPC_Map_Menu.forge', 'DataPC_ACFE_Masyaf.forge'):
            self.assertIsNone(ac1.world_name(name))

    def test_directory_scoped_discovery(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td) / 'AC1'
            root.mkdir()
            for name in ('DataPC.forge', 'DataPC_Masyaf.forge', 'DataPC_Common.forge', 'DataPC_LoadingRoom2.forge'):
                (root/name).touch()
            other = pathlib.Path(td) / 'ACR'
            other.mkdir()
            (other/'DataPC_Masyaf.forge').touch()
            with patch.object(ac1, 'installation', return_value={'mp_dir': str(root)}):
                maps = ac1.list_maps()
                self.assertEqual({m['title'] for m in maps}, {'Masyaf', 'Loading Room'})
                self.assertTrue(all(not m['library'] for m in maps))
                self.assertTrue(ac1.is_ac1(root/'DataPC_Masyaf.forge'))
                self.assertFalse(ac1.is_ac1(other/'DataPC_Masyaf.forge'))
                self.assertFalse(ac1.is_ac1(root/'not-a-forge.exe'))
            with patch.object(ac1, 'installation', return_value=None):
                self.assertEqual(ac1.list_maps(), [])
                self.assertFalse(ac1.is_ac1(root/'DataPC_Masyaf.forge'))

    def test_exe_names(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            for name in ac1.EXES:
                p = root/name
                p.touch()
                self.assertEqual(ac1.executable(p),p.resolve())
            p = root/'ACRSP.exe'
            p.touch()
            with self.assertRaises(ValueError):
                ac1.executable(p)


if __name__ == '__main__':
    unittest.main()
