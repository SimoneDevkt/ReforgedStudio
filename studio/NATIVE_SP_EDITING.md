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
