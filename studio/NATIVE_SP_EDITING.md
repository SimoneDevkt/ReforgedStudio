# Native AC1 / ACR singleplayer editing (experimental)

Apply the cumulative update to AC1 V5 + ACR V2, not to V6. Editing and Install are enabled by default. Optional `REFORGED_AC1_EXPERIMENTAL=0` or `REFORGED_ACR_EXPERIMENTAL=0` before Studio startup selects viewer-only mode. No multiplayer profiles or AC2/ACB/AC3 builders are changed.

## Supported in this prototype

- AC1: static independent cell entities, bounded move (1 m) and world-Z rotation (15 degrees), same-cell copies/removals on recognized reflected static layouts. Copy renews Entity, Visual, MeshInstanceData, SubMeshInstanceData, optional static InertComponent/RigidBody, BoundingVolume, GameStateData and verified typed links. Unknown fields/IDs are rejected. Cell membership and directory rebuilt, opaque resource rows preserved.
- ACR: static independent entities, bounded move (1 m), rigid rotation, same-cell copy/remove with exact FastLoad decode/encode and typed ID renewal. GridCellDataBlock activated objects and object count updated. External link prefix and filter table preserved.
- Copy/remove scans the current archive and configured shared DataPC archive(s) at build time. The scan is conservative; possible references to removed identities reject the operation. Full cross-world UID/reference semantics have not been established. Shared archive samples were not available during fixture tests.
- Build creates a new file in workspace, verifies every record payload against expected bytes and original source SHA-256. Explicit Install checks a game/edition/name/hash manifest, verifies backup, atomically swaps one map. Restore restores the first preserved original. AC1 checks both DX9 and DX10 processes. F5 uses the existing Studio test path. Do not change maps while a test is running; close the game before restoring.

## Validation / test suggestions

AC1 `DataPC_Flashback_Paradise.forge`: `Bag_Spice_Close_S_03A_001` (UID b297c610), small move/rotation, copy 25 cm and remove separately; check original archive remains unchanged, and 121 other payloads match for single-cell operations. ACR `DataPC_ACFE_FinalTemple.forge`: `CON_Cliff_Rock_02_009` (0f40431d) for transform/copy, `GEN_StreetBushes_02A_059` (4340431d) for removal. Offline fixtures verified with compatibility harness; the actual Windows app/game has not been run. Copy/remove runtime behavior and shared archives must be validated on the installed game. The existing texture and scene readers are unchanged.

## Not full AC2/ACB parity

No cross-cell relocation, arbitrary scaling, merged collision un-merging or physics/navmesh regeneration, group editing, generation of new climb edges, external/custom asset placement, or automatic material/texture import. Unsupported requests fail explicitly, without installing output. Static shape/guidance data are preserved, not rebaked. Existing display imperfections are deliberately deferred. A build marked `verified` is structurally checked, not proof of game runtime compatibility.

## Native Library placement (update for a5c1491)

Library > Models now indexes the open AC1 or ACR SP map, previews its stock models and enables placement for eligible independent static templates. Place near an existing instance of the same model, adjust the rigid transform and Build. The builder resolves a compatible template in a verified destination streaming cell, allocates fresh IDs and preserves authored resources and collision. The new instance is added to the cell's activation/membership data. Copy and Library placement permit rigid transforms inside the template cell (up to 32 m vertical offset); the move limits remain unchanged. No arbitrary scaling, collision removal, custom/generated guidance, groups, primitives, foreign archives or custom mesh import. A template must already exist in the destination cell.

Validation on the supplied stock archives: Paradise 250 indexed models (57 eligible), Final Temple 33 (3 eligible). Tested mesh previews with textures and original collision. Added a Paradise spice bag at -4 m X / 90 degrees Z, and a Final Temple cliff rock at +5 m X. Both reopened with new IDs, expected matrices and cell membership; 121 and 347 other payloads respectively unchanged. The native regression suite passed offline on Linux using the supplied game archives; Windows UI compilation, in-game execution and actual shared DataPC archives still require testing. Rebuild the UI using `python studio/build.py` after applying the update.

## AC1 template coverage and speed (2026-12-10)

Templates with `SubMeshAOData` (baked ambient occlusion per submesh) are now copyable: its UID is renewed, its bytes are kept. Copyable cell entities in Masyaf go from 5 to 2,481 of 4,627. Entities with climbing edges (`GuidanceSystem`) are copyable too, about 70% of cell entities in the cities. The BoundingVolume is rebuilt on rotation (the game does not rotate it) and its centre picks the cell. Some drawn models have no collision of their own: the build says which entity holds it. AC1 LZO1X blocks are decoded by `ac3lzo.dll` (rebuild it with `setup.ps1`; without it the slower Python decoder is used). AC1 copies, Library placements and moves go anywhere inside the streaming grid: the entity is put in the cell at its new position, with the resources that cell lacks (`ac1_cells.py`). Rigid transforms only, no scaling; the earlier distance and rotation limits no longer apply to AC1. Confirmed in game on Masyaf: copies draw and collide.

## Revelations on the Brotherhood builder (2026-12-10)

Revelations SP builds now go through `ac2editor/scenebuild.py` (layout `acr_sp`) with `ac2editor/acr.py` and `studio/engine/acr_build.py`: copies, moves (across cells), removals, the map's own models, and models from anywhere (other maps, primitives) with collision and generated climbing. Every object a build adds or changes is decoded with ACRSP.exe's own schema before it can be installed. This replaces the one-metre, same-cell limits described above for ACR. Not supported: groups, objects the game moves, ground, navmesh. Confirmed in game with an AC3 model, collision included.

## Models from anywhere in AC1 (2026-12-10)

Library models of other maps and games, and primitives, are built into AC1 maps (`studio/engine/ac1_assets.py`): mesh, colour texture, Havok collision and generated climbing. A model of several materials becomes several objects at the same place. No normal maps. Confirmed in game on Masyaf with an AC3 house. Two rules it depends on: the rows of a cell must be in the order the game asks for them (`ac1_cells.load_order`), and AC1 has its own collision-tree code (`ac1_mopp.py`).

## AC1 materials and removals (2026-12-10)

Outside models use the map's GEN_Standard shader (lit per pixel, soft shadows) with a flat normal map; confirmed in game.

Removals: the search for references skips sounds, pictures, geometry and animations, where four equal bytes mean nothing; in Masyaf 3,210 of 3,304 objects can be removed (about 45% before). An object that can't be removed is left in place with a warning, and the rest is built. Resources that only a removed (or moved away) object kept in its cell are added to the other cells that use them; if a mission record uses them, the object stays. Removing confirmed in game (a carpet, walls); doors a mission uses stay, as they should.

Objects inside EntityGroups (`studio/engine/ac1_groups.py`) can be moved, copied (as objects of their own) and removed when they are plain static ones: 342 in Masyaf, 2,295 in Damascus. Groups inside groups and dynamic parts are not editable. A group goes with its last object. Not tested in game yet.

## AC1: sizes, more objects, earlier warnings (2026-12-10)

- Size: an object, a copy or a Library model can be resized evenly (Inspector, "Size"). No stock object has a scaled matrix, so `ac1_scale.py` makes resized copies of its meshes (every level of detail), collision, climbing edges and bounds.
- Objects with sounds around them (trees) can be moved, copied and removed; those with a moving body moved and removed. Groups inside groups are read. Objects with behaviour (ladders, benches, kiosks, breakable structures) are left alone on purpose.
- What an AC1 build cannot do is left out with a warning; the rest is built.
- About a minute after a map is first opened, Studio knows which objects cannot be removed or copied and says why (engine `limits`, cached).
- Generated climbing is previewed before the build. AC1 models can be placed in the other games, with their own climbing edges.

Confirmed in game on Masyaf.

## Revelations: groups, sizes, safe removals (2026-12-10)

- Objects inside groups can be moved (the group's box grows with them), copied and removed (a group goes with its last object). Objects with sounds, effects or a moving body too, as long as none of their parts holds the object's place a second time. Editable: Masyaf 4,347 (4,106 before), Constantinople 60,441 (53,633).
- What a mission or another object names isn't removed; Studio says so beforehand (engine `limits`).
- What can't be done is left out with a warning; the rest is built.
- Size: objects and copies get resized meshes, collision, climbing edges and bounds (`acr.Sizer`); library models are made that size, on AC2 and Brotherhood maps too. Objects inside groups too; the lights and effects of an object keep their size, and one that is only those isn't resized.
- Generated climbing is previewed. The maps with no object to build outside models from (Final Temple, Animus Island, Templar Chase, Maiden's Tower) borrow it from another installed one (`acr.lent_templates`).

Confirmed in game on Masyaf; verified offline on Hagia Sophia and Constantinople.
