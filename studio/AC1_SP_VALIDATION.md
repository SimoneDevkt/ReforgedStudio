# Assassin's Creed Director's Cut SP — native reader V2

Measured on the supplied PC DX9 executable and `DataPC_LoadingRoom2.forge` (10,780,672 bytes). No original game binaries or resources are shipped. No changes to the AC2/ACB/ACR/AC3 backends.

## Findings

- FORGE version 25, index at 1046, actual tables sized for 23 entries, plus an empty linked descriptor. AC3's fixed 5000-entry writer cannot be reused as-is.
- 23 records including GlobalMetaFile. 22/22 data records decompress and parse; 286 object directory entries. LZO1X (codec 1), no four-byte external-link prefix, eight-byte object directory rows. Root objects use a one-byte status followed by u32 UID and class hash. The current AC3 descriptor finder returns zero classes from AC1 DX9, so the viewer uses measured layouts instead of the AC3 schema.
- 17 entities, four decoded meshes, two linked to visible entities; two unresolved visuals (other visual object types). The other two meshes are not displayed as standalone objects. 30/32 TextureMaps exported as ordinary DDS (one unsupported format and one cube texture skipped). One MeshShape: 97 vertices, 160 triangles. UV and position interpretation are still provisional for other maps. No EntityGroup or GuidanceSystem sample here.
- All 22 decompressed record pairs round-tripped through codec-1 stored chunks byte-for-byte. The offline translation probe moved `Copy of Assassination_Platform` (`3d18ed1b`), +0.5 m X, updating the root matrix at byte 9 and its transposed secondary matrix at byte 472. A reopened experimental archive had 22 unchanged payload hashes and the expected new coordinates. The test uses an append-only payload replacement, not the general AC3 writer. It preserves old bytes but has not been validated by the AC1 runtime. No automatic installation.

## Usage

Open a configured AC1 map in the Studio Maps panel; AC1 is read-only. In this sample only the platform and shield are linked to known meshes. Additional map types need validation before claiming a complete viewer. Climbing disabled until there is a real climbing fixture.

```
python studio/engine/ac1_sp.py audit "C:\\Games\\AC1\\DataPC_LoadingRoom2.forge" --exe "C:\\Games\\AC1\\AssassinsCreed_Dx9.exe"
python studio/engine/ac1_sp.py probe-move "C:\\Games\\AC1\\DataPC_LoadingRoom2.forge" "C:\\AC1-probe\\DataPC_LoadingRoom2.forge" 3d18ed1b 0.5 0 0
```

The probe only accepts an unused output path in a different directory, a top-level visual cell entity with a uniquely matching secondary matrix, and a nonzero translation <= 1m. It is not a production editor and does not resolve cross-cell membership, collision aggregates, or navigation. Do not overwrite an original using it without keeping a backup. Install/Restore, rotation, deletion, duplication, asset placement and climb generation remain disabled/unimplemented. Need a normal world with buildings and climbing data for further work.

Optional fixture test on Windows PowerShell:

```
$env:AC1_TEST_ARCHIVE = 'C:\\Games\\AC1\\DataPC_LoadingRoom2.forge'
python tests/test_ac1_native.py
```

Actual local tests used the supplied archive, Linux liblzo2 and a compatibility harness mirroring Forge/MapData; the Windows Studio UI and AC1 game have not been run.

## V3 — Talal and reflection metadata

- Talal is primarily a collection of assassination cutscenes (including multiple targets), not an ordinary traversable city. Its 50 records include GlobalMetaFile; all 49 data records parsed, yielding 7,245 objects. 350 Entity occurrences have valid matrices. There are 206 unique Entity UIDs, 259 Mesh occurrences (212 unique), 395 TextureMap occurrences and 48 GridCellDataBlock occurrences. Across all UID-bearing objects, 1,114 repeated occurrences have byte-identical bodies. V3 deduplicates these for the viewport only; conflicting bodies sharing a UID are excluded instead of silently overwritten. Source records are never deduplicated by the writer.
- 256/259 mesh occurrences use 32-byte vertices with a variable bone preamble. These are deliberately skipped; the static mesh formula is not a skinning decoder. The three static meshes decode, two link to visible entities. One MeshShape decoded. No matching EntityGroup or GuidanceSystem/GuidanceSystemComponent/GuidanceZoneComponent/GuidanceZoneMesh markers in the sampled archive. Do not infer city or climbing support from Talal.
- AC1's actual reflection descriptor has its name VA 68 bytes before the marker, and property table pointer/count 32/28 bytes before the name. The supplied DX9 image has 2,164 name-CRC-verified descriptors and 8,306 property records. `ac1_reflection.py` reads these independently of AC3. This is metadata, not a fully validated serializer or property serialization order. EntityGroup derives from Entity; GuidanceSystem and GuidanceSystemComponent exist. No descriptor named MultiInertComponent was found in the supplied executable.
- GridCellDataBlock uses a u32 count after its 9-byte UID header, followed by 4-byte UIDs. The offline move probe now requires exactly one membership in the cell's list. Talal's `Assassination_Platform` (`e4f35721`) was moved +0.5 m X in a separate archive. Both matrices verified on re-open and the other 49 payload hashes stayed identical. LoadingRoom2's previous probe still passes. No runtime or Windows compilation validation.

### Small city diagnostic sample

Run from the repository root with its Python dependencies installed. The tool scans the original archive read-only and selects up to eight records with group/climb markers, limited to 24 MiB of payloads by default. It writes a ZIP containing raw original payloads and a manifest with counts and SHA-256; it is **not** a playable FORGE. If no markers are found or the records exceed the budget, the ZIP contains diagnostics only. Output must be a new path outside the game archive directory.

```
python studio/engine/ac1_sample.py "C:\\Games\\AC1\\DataPC_Masyaf.forge" "C:\\AC1-probe\\Masyaf-samples.zip"
```

Metadata-only scan: `python studio/engine/ac1_reflection.py "C:\\Games\\AC1\\AssassinsCreed_Dx9.exe"`. V3 audit uses the extracted names instead of probing with the incompatible AC3 codec. Optional real fixture tests: set `AC1_TALAL_ARCHIVE`, `AC1_TEST_EXE` and `AC1_TEST_ARCHIVE`, then run `python -m unittest discover -s tests -p "test_ac1*.py"`. Local validation used Linux liblzo2 and a compatibility harness mirroring Forge/MapData, not a full Studio build. AC1 remains read-only in the UI; no Rotate/Copy/Remove/Install/Restore, asset placement or climb generation has been enabled.

## V4 — Flashback Paradise viewport fixes

Measured on the supplied original `DataPC_Flashback_Paradise.forge`: 121 data records, 16,905 object entries. V2 read 622 top-level entities (420 linked to meshes), 136 used meshes, and only 4/280 materials with a texture path. AC1 TextureSet references usually target a TextureMapSpec rather than TextureMap directly. V4 follows the 167-byte PC spec's matching target UID fields at offsets 95, 123, 151 and 163; does not guess an unrelated texture by searching an arbitrary material body. It resolves 268/280 local materials and 935/990 used mesh material slots (V2: 6/394).

85 EntityGroup records contain 562 candidate embedded Entity bodies with finite affine matrices and matching secondary transposed matrices in their EntityDescriptor. V4 displays those world matrices directly, rather than composing with the parent transform again. Names for embedded members are generated from group name and ordinal; the reader is still not a full group serializer. V4 also chooses the first successfully decoded mesh in each LODSelector and validates a unique static CompiledMesh section even after variable cloth/vegetation preambles. 460 static meshes decode, 251 are linked, and 814/1,180 unique entity entries have mesh links. New cache version forces regeneration; prior game caches are unaffected.

55 mesh material slots are still untextured (46 refer to absent material IDs); external archives are not searched by this reader. Some remaining visuals are lights/particles, while others reference external geometry or unsupported skinned/dynamic mesh types. This patch does not prove pixel-level or position accuracy in the Windows viewport; verify the reported mispositioned objects there. AC1 is still read-only and no climb or general writer functionality is enabled by V4.

Optional regression fixture: set `AC1_PARADISE_ARCHIVE` to the original archive. Run `python -m unittest discover -s tests -p "test_ac1*.py"`. Local validation used Linux liblzo2 and a compatibility harness mirroring Forge/MapData; the 12 native/real fixture tests passed (including earlier Loading Room/Talal translation probes). No original assets are included in this patch.

### V5: authored climbing and offline rotation

The AC1 climb reader uses the verified 53-byte GuidanceObject layout and
16-bit coordinate triplets. Cross-reference: Banned445/AC1-Movement-Rewritten,
`src/assets/world.rs` (MIT). It reads stock edges only, including group members;
AC1 subtype 2 is mapped to Studio's beam subtype 14. It does not generate
new edges or classify no-climb collision materials. On Flashback Paradise:
344 systems and 11,895 enabled, nonzero-type displayed edges. No renderer
changes and no texture changes. The UI remains read-only.

Offline rotation: `python studio/engine/ac1_sp.py probe-move SOURCE DEST UID 0 0 0 --yaw 10`.
The output must be a new file in a separate directory. Translation is limited to
1 m, yaw to 15 degrees; compound, climbing and ambiguous entities are rejected.
Rotation also rejects dynamic rigid bodies and nonidentity rigid-body-local
matrices. Only the two known entity matrices are rewritten; no Havok data is
rebuilt. The LoadingRoom2 platform UID `3d18ed1b` passed readback verification
with all 22 other payloads unchanged. This is not a game-runtime validation.
