# Reforged Studio

A desktop map & character editor for classic Scimitar-engine **Assassin's Creed** games:

* **Assassin's Creed III multiplayer** — full map editing (move, copy and remove buildings and props, place models from
  any map, raise and sculpt ground, crowds' navmesh, blend groups, spawn points, boundaries, lighting, gameplay objects,
  importing maps from Brotherhood / Revelations / Black Flag MP) and character editing (colour schemes, material values,
  weapons, part meshes through Blender, new looks and weapons).
* **Singleplayer maps of Assassin's Creed, II, Brotherhood and Revelations** — native 3D viewport with the real
  ground, collision wireframes, climbing overlay and Animus walls, Walk mode, moving / copying / removing vanilla
  objects and groups (with automatic `MultiInertComponent` un-merging and cross-cell dependency copying), placing
  models from the asset library with collision, climbing edges and per-cell static physics merging, read-back
  verification, one-click Install / Restore and *Test in game*.
* **Brand-new Brotherhood maps** (**File > New map**) — build a map from blocks and models, with Ezio's start, the
  navmesh previewed before building, civilians and crowd kinds, guards (Borgia, Rome's own characters, horses) that
  stand, patrol a path you click or respawn, factions (courtesans, thieves, mercenaries, harassers, heralds,
  officials), restricted areas, checkpoint races and kill missions (targets that stand or walk, notoriety while the
  mission runs, a start icon on the minimap and the game's own accept / decline briefing).
* **Read-only views of the games' own maps and characters** — people (guards, factions, civilians and their areas),
  missions (titles, places, rewards, zones; in English) and the navmesh's walls and drops, on Brotherhood, Revelations
  and AC2 maps; people and navmesh on AC1 maps; and Brotherhood's, Revelations', AC2's and AC1's characters in the
  Characters workspace.

**It ships no game files.** It reads the Assassin's Creed installations you own and writes its builds to your own
workspace. For AC3 multiplayer, an **acmpreforged** install exposes every persona and ported map it knows; plain
installs of AC3, AC1, AC2, Brotherhood or Revelations work directly with their own maps.

## Install

Needs Python 3.10+ and MSVC (x64). Then:

```powershell
.\setup.ps1                  # .venv + requirements.txt + build
studio\start_studio.cmd
```

The first start opens **File > Settings...**, auto-detects any installed Assassin's Creed games configured under
`studio/games/*.json` (AC1, AC2, Brotherhood, Revelations, AC3, Black Flag), and asks for a workspace (builds and kept
originals; tens of GB) and optionally Blender. At least one valid game install is enough — AC3 multiplayer is not
required if you only edit the singleplayer games.

## Safety

The Studio never changes a game file until you press **Install** (or *Test in game*). Before it first writes over a
file it keeps the game's own copy in `<workspace>\originals` (and `<workspace>\originals\<GAME>` for the
singleplayer games); **Put back** / *Restore the original* copies that back. Builds start from those originals,
never from a Studio build that is installed.

## Using it

The menu bar switches between the **Maps** and **Characters** workspaces. The Maps list groups the maps by game
(AC1, AC2, Brotherhood, Revelations, AC3 multiplayer). [`studio/GUIDE.md`](studio/GUIDE.md) is the user guide;
**Help > Keyboard shortcuts** (F1) lists the keys.

## Licence

GPL v3 or later (`LICENSE`); `NOTICE.md` lists the parts from elsewhere. Assassin's Creed is a trademark of Ubisoft
Entertainment; this project is not affiliated with Ubisoft.
