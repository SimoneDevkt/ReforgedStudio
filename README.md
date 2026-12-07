# Reforged Studio

A desktop map & character editor for classic Scimitar-engine **Assassin's Creed** games:

* **Assassin's Creed III multiplayer** — full map editing (move, copy and remove buildings and props, place models from
  any map, raise and sculpt ground, crowds' navmesh, blend groups, spawn points, boundaries, lighting, gameplay objects,
  importing maps from Brotherhood / Revelations / Black Flag MP) and character editing (colour schemes, material values,
  weapons, part meshes through Blender, new looks and weapons).
* **Assassin's Creed II (SP)** & **Assassin's Creed Brotherhood (SP)** — native 3D viewport, collision wireframes,
  climbing overlay, Walk mode, moving / copying / removing vanilla objects (with automatic `MultiInertComponent`
  un-merging and cross-cell dependency copying), placing models from the asset library with collision, climbing edges
  and automatic per-cell static physics merging, read-back verification, one-click Install / Restore and *Test in game*.

**It ships no game files.** It reads the Assassin's Creed installations you own and writes its builds to your own
workspace. For AC3 multiplayer, an **acmpreforged** install exposes every persona and ported map it knows; plain
installs of AC3, AC2, or Brotherhood work directly with their own maps.

## Install

Needs Python 3.10+ and MSVC (x64). Then:

```powershell
.\setup.ps1                  # .venv + requirements.txt + build
studio\start_studio.cmd
```

The first start opens **File > Settings...**, auto-detects any installed Assassin's Creed games configured under
`studio/games/*.json` (AC2, Brotherhood, Revelations, AC3, Black Flag), and asks for a workspace (builds and kept
originals; tens of GB) and optionally Blender. At least one valid game install is enough — AC3 multiplayer is not
required if you only edit AC2 or Brotherhood.

## Safety

The Studio never changes a game file until you press **Install** (or *Test in game*). Before it first writes over a
file it keeps the game's own copy in `<workspace>\originals` (and `<workspace>\originals\<GAME>` for AC2 / Brotherhood);
**Put back** / *Restore the original* copies that back. Builds start from those originals, never from a Studio build
that is installed.

## Using it

The menu bar switches between the **Maps** and **Characters** workspaces. [`studio/GUIDE.md`](studio/GUIDE.md) is the
user guide; **Help > Keyboard shortcuts** (F1) lists the keys.

## Licence

GPL v3 or later (`LICENSE`); `NOTICE.md` lists the parts from elsewhere. Assassin's Creed is a trademark of Ubisoft
Entertainment; this project is not affiliated with Ubisoft.
