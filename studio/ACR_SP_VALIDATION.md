# Revelations SP — initial native backend (not AC2/ACB parity yet)

This change opens native SP maps with the existing ACRSP executable schema and
isolates decoding in a child process. The MP profile and port pipeline are unchanged.
The profile deliberately disables Build and Install. No game files are bundled.

## Validate on an owned PC copy

1. Configure the Revelations root (containing `ACRSP.exe` and `DataPC.forge`).
2. Open Masyaf; compare mesh/collision/climb counts against the reader baseline.
3. Switch AC3 -> ACR SP -> AC3, then open Constantinople and Cappadocia.
4. Check texture identities and climb edges; meshes external to the world archive
   may still be missing. Check that the MP folder is not listed as an SP world.
5. Run the experimental record rewriter against a local, known cell record:

```powershell
.venv\Scripts\python.exe studio\engine\acr_sp.py probe "C:\Games\ACR\DataPC_ACFE_Masyaf.forge" "C:\Workspace\acr-probe.forge" --record Cell00000_DataBlock
```

Replace paths and the record name with actual values. The probe recompresses one
record, preserves the external link prefix and verifies all record payloads. It
refuses existing output paths and paths inside the configured game installation.
Optional `--uid` (eight hex digits in serialized byte order) and `--delta X Y Z`
perform an experimental translation of a top-level visual-only entity, with a
strict exact codec round-trip and matrix-only change check. No physics, groups,
climbing, mission objects or cell transfer are supported by this probe. It does
not establish that the generated archive loads in the game.

## Remaining parity gates

- Resolve world and shared archives together, and distinguish unresolved links.
- Validate native record writer on real SP worlds, including game loading.
- Support move/rotate/remove/copy, inline groups and cell reassignment, with native UID rules.
- Handle merged collision, static physics, climbing and bounding volumes; validate Havok/MOPP.
- Build native meshes, materials, textures and collision from placed library assets.
- Integrate original backups, verified builds, install/restore/test-in-game and
  profile-specific write protection only after real archive and gameplay tests.
- Run regression tests for AC2, ACB SP, AC3 MP and the ACR MP import workflow.
