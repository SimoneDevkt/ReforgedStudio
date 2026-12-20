# Reforged Studio - user guide

Reforged Studio edits maps for **Assassin's Creed III multiplayer**, **Assassin's Creed II (SP)**, and **Assassin's
Creed Brotherhood (SP)**, as well as characters for AC3 multiplayer. It reads the games you own, shows everything in
3D, builds your changes into test files, installs them into the game and puts the originals back. For AC3 multiplayer,
it also turns singleplayer areas into new multiplayer maps and imports multiplayer maps from Assassin's Creed
Revelations, Brotherhood and IV Black Flag.

**F1** (Help > Keyboard shortcuts) lists every key.

## Setting up

The first start opens **File > Settings...** and lists all game profiles from `studio/games/*.json`:

* **installed games** - detected Assassin's Creed folders are filled in automatically (clear any field to leave that
  game out). Games marked **`[Edit]`** (AC3 MP, AC2 SP, Brotherhood SP) can be opened, edited, built and installed;
  games marked **`[Import source]`** (Revelations MP, Brotherhood MP, Black Flag MP) are read-only sources for AC3 MP
  map imports. At least one valid game install is enough (AC3 MP is optional if you only edit AC2 or Brotherhood).
* **AC3 singleplayer folder** (optional, under AC3) - holding `DataPC_DX11.forge`; needed for AC3 singleplayer models
  and areas;
* **a workspace** - where builds, caches and the games' original backups are kept (it grows to tens of GB: a character
  build is a full copy of the 6 GB DataPC);
* **Blender** (optional) - for editing character meshes.

The Studio then reads your configured games once (maps, and for AC3 MP its personas and IDs - a few minutes the first
time). **File > Settings...** changes any of this later.

**Your game files are safe.** Nothing in a game folder changes until you press **Install** or **Test in game**. Before
a file is first replaced, the game's own copy is kept in `<workspace>\originals` (or `<workspace>\originals\<GAME>` for
AC2 and Brotherhood), and **Put back** / **Restore the original** copies it back. Builds always start from those
originals, never from an installed build.

> **Note for AC2 & Brotherhood (SP):** multiplayer-only tools (navmesh, blend groups, time-of-day lighting, MP spawns
> and boundaries) are automatically hidden on singleplayer maps. Moving or removing objects automatically un-merges them
> from open-world `MultiInertComponent` clusters, and large solid placements automatically merge static physics per cell
> to stay under the engine's rigid-body limit.

The menu bar switches between the two workspaces: **Maps** and **Characters**.

## Maps

### Creating an AC3 multiplayer mod

Choose **File > New map (AC3 Multiplayer)**. Give the map a unique name using up to 47 ASCII letters,
digits, spaces, underscores or hyphens. The first character must be a letter or digit. The first time,
select `DataPC_ACGA_FisherVillage.forge` in the Fisher Village 1.0 or Arena 1.1 package with its matching
UI forge. Studio keeps a local blank template for future maps. The first build can take several minutes.

The map opens with a 128 × 128 m floor, pedestrian paths, spawns, boundaries and mode objectives.
Find the original under **Maps > AC3 multiplayer mods**. Use **File > Save project** for edits and reopen
that project to continue editing. Creation exports the blank map. **Ctrl+B** exports each verified edit
as a new package. In the **Build** panel, **Open exported package** shows the package for this session.

With the game closed, copy the whole `RS_…` folder into `AC3MP_Mods` beside `AC3MP.exe` on each
mod-enabled client. Use the same package on all clients. Add the decimal map ID shown in **Build** to
the server's **MOD PRIVATE** playlist (40) for each new map. Rebuilds keep the ID. The server playlist
is managed separately. The game uses the package's own world and UI archives. The preview artwork
and starting layout come from the template.

### Opening and looking around

* **Maps** (left): double-click a map. The first open of a map takes a few seconds; after that it opens at once.
  The list follows the game folder: a map file added, replaced or removed there shows up (or goes) by itself
  within a few seconds, and the Library indexes a new map's models in the background.
* **Viewport**: hold the **right mouse button** and use **W A S D** to fly (Q / E down / up, Shift faster, the wheel
  sets the speed). Middle-drag pans, **Alt + left drag** orbits, **F** frames the selection, **Home** the whole map,
  **T** looks straight down.
* **Show** menu: collision, climb edges, blend groups, the navmesh, crowd routes, markers, volumes, spawn labels.
* **Game mode** (toolbar): shows one mode as the game plays it. The game's modes come first by their players' names
  (Artifact Assault, Domination, Manhunt, Wolfpack...), the map's other data blocks in a submenu. On an AC3
  multiplayer map the mode shows:
  - its **spawn points** as dots, as the singleplayer people view draws its groups: green for either team, blue for
    team 1, red for team 2, labelled when near ("Start T1", "Respawn"), what it is under the mouse; click a dot to
    select it (W moves, E turns);
  - its **objectives at the rules' own size**: Artifact Assault's scoring zones and artifacts (5 m, filled, in the
    team's colour; the 25 m jamming round them dashed), Domination's capture areas (8 m, gold, A / B / C). The radii
    are the game's mode settings (the server's), not stored in the map;
  - its **territories** (Artifact Assault, filled in the team's colour) and **Domination zones** (gold), its
    out-of-bounds outline (red);
  - a **legend** (bottom left; Show > Legend) with what each colour is and how many there are.
* **Show > People standing** draws each blend group as a dot ("Static Drinkers x7"; click it to select and move the
  group) and a small dot where each of its NPCs stands; **Show > People walking** the crowd routes as amber dotted
  lanes with an arrow every 8 m the way people go (grey: a route switched off).
* **Objectives** (artifacts, scoring zones, Domination points) have a dot too: click it and move it with W - its rings
  and zone go with it (an artifact and its scoring zone must stay in their team's territory).
* **Artifact Assault territories** (Map panel > Boundaries, with Artifact Assault shown): *Territories: the line between
  the teams* and *their outer edge* are edited like an out-of-bounds outline (tick it, click a point post, drag it with
  the gizmo; insert or remove points). Both territories are cut again as you drag (each team keeps the side its
  artifact stands on); the build rebuilds their walls and checks them. The line must cross the outer edge twice.

### Selecting and editing

* **Click** to select (Shift / Ctrl + click adds), or **drag a box** from empty space.
* **B** selects a whole building from any of its pieces. **G** adds every piece touching the selection, **Shift+G**
  keeps growing until nothing more touches (capped by *Largest structure* in the Select menu).
* **W** move, **E** turn, **Tilt** turns on every axis; **World / Local** and **Snap** on the toolbar. The Inspector's
  fields edit exactly. **End** drops the selection onto what is under it.
* **Ctrl+D** copies, **Delete** removes, **Ctrl+R** puts an object back, **Ctrl+Z / Ctrl+Y** undo / redo.
* **Edit > Clear the map** removes every visible object (keeping the ground, spawns, game modes and other invisible
  systems) so you can build a new layout; **Edit > Clear an area** does the same inside an outline you click.

Moved and removed buildings take their plot of ground with them, and every build looks for holes left behind
(somewhere you'd fall through, or see through to the water) and fills them.

### The Library

**L** opens the Library: every model of every map in your game folder, filed by category (houses, walls, stairs,
market stalls, crates, trees ...). Right-click a model to file it under another category or one of your own.

1. Find a model by name, category or map; click it to see it turning, with its size and materials.
2. Look at the spot in the viewport, then **double-click** the model: it stands where the camera looks.
3. Move and turn it like any object. Its **Solid** box gives it collision and climb edges; **Climbing** chooses
   *as in its own map*, *climbable everywhere*, *climbable outside* (handholds on outer walls only) or *not climbable*.
   With **Show > climb edges** on, select it to see the ledges and handhold rows Build will generate for it, drawn
   **dashed** (its own edges are solid); the Inspector counts them. The same works for copies and map objects made
   climbable or climbable outside. A model with more than 500 ledges (a cliff, a whole ruin) stays one model: its
   collision and its ledges of 0.5 m or more go on invisible pieces of up to 500 each, with no handhold rows.

**+ Wall / + Box / + Slab** (Add menu) adds a simple shape in any material from the Library (pick it with **Use**
under a model's preview). Set its size in the Inspector.

**Blend groups** (the NPC groups players blend into: merchants, drinkers, wall leaners ...) and **gameplay objects**
(hiding spots, benches, chase breakers, lifts) have Library tabs of their own. A merchant comes with its stall.

### My assets

Save anything you build for reuse:

* select its parts (a building, copies, placed models, walls) and use **Edit > Save selection as an asset...**;
* **Edit > Make asset from building...** turns a building into an asset whose windows, doors and props are assets of
  their own;
* place an asset from **My assets** like a model. One click picks the whole asset, a double-click goes inside it to one
  part, **Esc** comes back out. **Apply this placement's changes to the asset** saves them for later placements;
* **Open in the asset editor** edits an asset on an empty grid.

Assets are kept as small files in `<workspace>\assets` and work on any map.

### Ground

* **Ground > Raise / lower an area**: click the area's corners, **Enter** to finish, then set its height (-20 to
  +20 m). What stands wholly inside moves with it; edges get walls.
* **Ground > Sculpt**: click to raise, **Shift+click** to lower, drag to paint; set the brush's radius and height.
* **Scatter (P)**: paint copies of the selected objects (or a Library model) over the ground, each at a random turn,
  set down on the ground. **Shift+drag** removes them.
* **Ground > Remake the navmesh in an area** / **Keep crowds out of an area**: rebuild where crowds can walk, or keep
  them out. Click a crowd route to switch it on or off and set its width.

### The Map panel

* **Lighting**: the map's time-of-day table, with controls for the sun, shade, fog, colour grade, the Assassin filter
  and the sky, and presets. The Studio's viewport can't show the game's lighting: judge it in game.
* **Kill height** (players below it die) and **view distance**.
* **Spawn points** for the shown game mode: move, turn, copy, add, remove.
* **Boundaries**: drag the out-of-bounds outline's corners, insert or remove corners.

The Studio checks spawns and boundaries as you edit (every mode keeps its respawns and match starts, inside its
boundary, on the ground). Errors stop a build.

### Building and testing

* **Ctrl+B** builds the map into your workspace and reads the result back to check it. The Build tab lists what came
  in and every check.
* **Install** puts the build into the game; **Put back** restores the original.
* **F5 - Test in game** builds if needed, installs, starts the game and puts the original back when the game closes.
* **V - Walk mode**: walk the edited map as a player-sized capsule (run, jump, climb onto ledges in reach) to judge
  spacing and jump gaps before a build. It isn't AC3's movement: test in game for free-running.
* **File > Save project** (Ctrl+S) saves your edits as a `.ac3proj` file; **Open project** brings them back.

### Singleplayer

With the singleplayer folder set:

* **Singleplayer models**: the Library's map list has a *Singleplayer* part (Boston, New York, the Frontier,
  Homestead ...). Choose one and its models are listed like any map's (the first read takes a few minutes).
* **Revelations' singleplayer models**: with Revelations' install set, its singleplayer worlds (Masyaf, Constantinople,
  Cappadocia, the Animus island, the memory sequences ...) are listed in the same part as *Revelations: ...*. Choose
  one and its models come in with their textures, their own collision and their own climb edges (Masyaf: 560 models,
  read in seconds). Models only Revelations' shared DataPC.forge holds are not listed.
* **A brand-new Brotherhood map**: **File > New map (Brotherhood)**. Pick a name (the game's map menu lists only these)
  and **Create**: an empty floor under Rome's sky opens. Place models from the Library, **Build** and **Install**, then
  load it in the game from its map menu, under that name.
* **Ezio's start on a new Brotherhood map**: in **Map**, **Pick on the map** then click the ground where Ezio should
  appear (the magenta mark).
* **Civilians on a new Brotherhood map**: in **Map**, **+ People standing** then click the ground (a group a click), or
  **+ People walking** then click the points of their route: **Enter** ends it, a click on the first point makes a loop.
  - In the viewport, drag the points (and Ezio's start) to move them; drag a small point between two to add one;
    **Delete** removes the chosen one.
  - In **Map**, each group's number of people (about: the game decides who appears), standing or walking, who they
    are (**Who**: pilgrims, farmers, townsfolk, the poor, the middle class, the rich, a city's mix of the three,
    monks, cardinals, or the Vatican's mix of cardinals and the rich - cardinals copied from Rome's archive), its spread, or its route's width, loop and direction. **Duplicate** copies a group beside it.
  - **View > Navmesh** (**N**) shows or hides where people will be able to walk, before building: round the groups and
    where the camera looks (**Shift+N**: there, now). It follows your changes. Blue: the ground; red: its edges; orange:
    drops; yellow: a route as the build will change it. A group that can't be built is red in the list.
  - The build works out where people can walk from the collision, in the 32 m squares the groups are in. A route that
    hits something is narrowed or taken round it (the build's report says so); with no way round, the build says
    between which points.
* **A race on a new Brotherhood map**: in **Map**, **+ New race**, then click the ground: first the start, then the
  points to run through, in order; **Enter** ends. In the game, walking into the start begins the countdown and shows
  the points one at a time; reach the last one in time to win. Won or lost, the start is back at once. While
  a mission (a race or a kill) runs, the other missions' start points are hidden and their zones do nothing; they come
  back when it ends.
  - In the viewport, drag the points to move them; drag a small point between two to add one; **Delete** removes the
    chosen one (the start: the whole race). **+ Points** adds more at the end.
  - In **Map**: the seconds, the points' size, and the messages when won and lost (the game's own phrases, in its
    language). A race that can't be built is red in the list.
* **A kill mission on a new Brotherhood map**: in **Map**, under *Missions*, **+ New kill**, then click the ground: first
  the start, then where the targets are (1 to 8); **Enter** ends. In the game, walking into the start brings the
  targets in (marked on the map and counted on screen), shows "Kill the targets." and starts the countdown; kill them
  all in time to win; a moment after winning or losing the start is back (the mission can be taken again and the
  targets come back as they first did).
  - **Targets**: the list of the mission's targets; pick one (or click it in the viewport) to set its **Soldier** (the
    guards' kinds) and whether it stands or walks: **+ Walk** then click the points it walks after its own place, in
    order (**Enter** ends; to walk a round, put the last point on its place); **Stand still** takes the walk away.
  - **Must die** (on by default): off, the target is one of the guards round the real one - he comes with the mission
    but needn't be killed. Those that must die are drawn gold (and golden in Eagle Vision in the game); at least one.
  - **Game mission (popup)**: a mission of the game's own runs it. Walking into the start shows the game's briefing -
    one of the game's mission cards (**Popup**: its title, text and image, in the game's language) with **Accept** and,
    if **Can be declined** is on, **Decline** (declining reloads the map) - and killing the targets ends it with the
    game's synchronization; if the time runs out the mission fails (the game's failure, not just the message).
    Right after winning the game's mission is reset so it can be taken again and its start point is back; after a
    failure and its retry (or a respawn) the mission starts again at once, with no start point showing; **Restart**
    in the pause menu restarts it the same way, **Abandon** leaves it and brings its start point back (the spawned
    target is still left in the map by Abandon: its cleanup is not working yet).
    Installing the map also makes the game's mission list (DataPC.forge, one file for every
    map) again from its original, with every installed map's missions; putting a map back takes its missions out.
  - **Notoriety at maximum while it runs**: from the moment Ezio walks into the start until the mission ends, he is
    notorious and the guards know him on sight.
  - In the viewport, drag the start, the targets and their walks' points; **Delete** removes the chosen one (the
    start: the whole mission). **+ Targets** adds more.
  - In **Map**: the seconds (**0**: no time limit), the start's icon on the map (**Start's icon**, races too) and the
    messages when won and lost.
* **Guards on a new Brotherhood map**: in **Map**, under *Guards and people*, **+ Post** then click the ground: Borgia soldiers
  standing there, turned to Ezio's start (the arrow; **Turned** in the panel changes it). **+ Patrol** then click the
  points they walk, in order; **Enter** ends. 1 to 4 soldiers each. In the game they come when Ezio is within 50 m
  and go when he is past 60 m; they warn him off and fight. No civilians are needed under them.
  - They stand where you put them, on a block or a roof too: the game puts people on the walkable surface (the
    navigation) under their place, and the build makes that from the collision in the 32 m squares where guards,
    groups and targets stand.
  - **Kind**: which soldier - Militia (sword), Agile, Brute, Seeker (spear), Gunman, or Rome's own: Captain,
    Papal guard, Crossbowman (copied from Rome's archive when built).
  - **Respawn** (on by default): when Ezio goes past 60 m they go, even fighting or searching for him, and new calm
    ones are back at their places when he comes within 50 m. Off: once they have come they stay.
  - **+ Group** (pick the kind beside it, then click the ground): courtesans, thieves or mercenaries Ezio can hire,
    harassers (minstrels and beggars), a herald or an official who lowers his notoriety, or a horse to ride. Drawn violet, turned like a
    post (**Turned**); **Kind** changes what they are.
  - In the viewport, drag the points to move them; drag a small point between two of a patrol to add one; **Delete**
    removes the chosen point (a post, or a patrol's last two: the whole thing). **+ Points** adds more at the end.
  - **+ Restricted area** then click the ground: a box standing there (20 x 20 m, 8 m high at first; **Width**,
    **Depth**, **Height** and **Turned** in the panel), drawn red. Guards who see Ezio inside take him for a trespasser.
* **A Brotherhood map's people (read only)**: on any Brotherhood or Revelations singleplayer map (Rome, the VR Room, Constantinople...), **Show >
  People** draws who is there, near the camera (**Within** sets how far), as the guards and civilians you place on a
  new map are drawn: guards in red (a post: its ring, pole and the arrow of where they look; a patrol: a ring at each
  point and its path), thieves, courtesans, mercenaries and the like in violet, civilians at their spots in blue, and
  the civilian areas' outlines in orange (grey where no one walks). Each has its dot, labelled when near (what it is
  and who comes: "Patrol, Leader x2"). Hover one for more. The first time a map is read takes up to half a minute
  (Rome); then it is kept.
* **A Brotherhood map's missions (read only)**: **Show > Missions...** opens a window listing the missions that have
  pieces in the map (Rome: the story, the guilds' contracts, Borgia towers, Leonardo's machines...; the VR Room: its
  challenges), by group, with their titles in the game's words (English). Choose one: the camera goes over it, its
  description and steps are listed in order (groups run in order or together, Scenes, coordinators - kill, go to,
  talk to, follow... - and the messages the game shows), and its pieces are drawn on the map: Scenes violet,
  coordinators yellow, who comes cyan, zones orange, map markers green; a zone's shape (box, sphere, slice of a
  cylinder) is outlined in orange. The story's memories show the title, place and reward the game's menus give;
  the few missions without one (cinematics) show the developers' working name in grey. Click a step to go to what it
  runs; hover it to see it on the map. The first time a map is read takes about 15 seconds (Rome).
* **A Brotherhood, Revelations, AC2 or AC1 map's navmesh (read only)**: **Show > The map's navmesh (walls and drops)** draws
  where people can walk, as the outline of the map's navmesh: walls red, drops orange. The first time a city is read
  takes about half a minute (Constantinople); then it is kept.
* **Revelations**: the people, missions and navmesh views above work on its maps too (Constantinople, Cappadocia,
  the dens...), in the same way.
* **AC1**: **Show > People** draws its "NPC traps" - the soldiers' posts, patrols and blocks, archers, guard circles,
  harassers, vigilantes, carriers and scholars - where they stand, their kind read from their names (how many come,
  their paths and the civilian areas aren't read yet); **Show > Missions...** lists the missions from `DataPC.forge`
  (`AssassinsCreed` + `MissionMemoryFile` / `Strings_*_MGB`) with their official titles, investigation clues, steps
  (assassinations, pickpockets, interrogations, eavesdropping, informers, bureaus, viewpoints, save citizens, scenes)
  and `TriggerZone` sphere/box outlines; **Show > The map's navmesh** works as above.
* **AC2**: the people, missions and navmesh views above work on its maps too (Florence, Venice, Monteriggioni...).
  People and missions read AC2's object schema from the game's exe (AssassinsCreedIIGame.exe): an exe whose code is
  wrapped has none to read, and those two views then say so.
* **A singleplayer area as a new map**: **File > New map from a singleplayer area**. Choose a singleplayer map, drag
  the area (20 - 160 m a side), check its preview and street level, pick the host map whose systems it takes over, and
  **Convert**. Minutes later the new map is in the Maps list under *From singleplayer areas*: open it and edit it like
  any other. Its conversion is checked (climbing, meshes, holes, boundaries, spawn points) and the results are shown.

### Maps from other games

**File > Import a map from another game** turns a multiplayer map of another Assassin's Creed into an AC3 map, read
from your own install of that game (set in File > Settings):

* **Revelations**: every multiplayer map - the Constantinople-era ones (Galata, Souk, Antioch, Jerusalem, Dyers,
  Imperial, Juderia, Rhodes) and the Brotherhood-era ones it ships (Siena, Palazzio, Firenze, Mont St-Michel,
  San Donato, San Marco, Rome).
* **Brotherhood**: Forli, Alhambra, Monteriggioni and Pienza (these also read the Revelations install).
* **Black Flag**: Tampa (Missionary Settlement), Havana, Fisher Village, Expedition, Prison, Pirate Headquarters,
  Saba and Kingston. Their recipe reuses two water templates from Revelations' Jerusalem and Antioch, so it also needs
  the Revelations install: the first Black Flag import imports those two maps first, unless you have already. Their
  own sound banks (ambience, map sounds) are not converted: they play in a game whose sound package already carries
  Black Flag's map banks, such as an acmpreforged install, and are missing elsewhere.

Everything is read from your own installs: the Studio never uses maps converted somewhere else. Pick the game's tab
and a map, then **Import**. The map's conversion recipe runs (minutes; the first import also indexes the installs it
reads, which takes longer) and checks its result; the new map then appears in the Maps list under
*Imported from other games*, and its models in the Library. Open, edit and build it like any other map.

An imported map is kept in `<workspace>\imports` and never converted again by accident: the dialog shows it as
*imported* (with its date), its button is **Open**, and **Import again...** (which asks first) is the only way to run
its recipe once more - offered as *the source changed* when the game's archive has changed since.

The imported map keeps the name the source map has in AC3 (for example `DataPC_ACFE_Souk.forge`). **Install** puts it into the
game over a map of that name, so it plays in a game whose menus already list that map, such as an acmpreforged
install. A stock AC3 has no menu entry for these maps: there the import opens, edits and builds in the Studio, but
Install refuses.

## Characters

* **Personas** (left): every character, by game. Click one to open it.
* **Parts** (left, below): the look, the colour scheme, each slot's part and its materials, the weapon. The box beside
  a part shows or hides it.
* **Character** (centre): click a part to pick it; drag to turn, wheel to zoom. **Play idle** animates the character;
  the weapon can be drawn in the hand, in its holster or beside the character.
* **Inspector** (right), for what is picked:
  * a **part**: its colours, its materials, its **mesh** - *Edit in Blender* (the Studio opens it, and picks up the
    saved edit) or *Import a .glb...*, and whether it goes in as a **new look** (its own name and description)
    instead of replacing the stock one;
  * a **material**: a lit preview and every value (specular, fresnel, tint ...);
  * the **colour scheme**: every garment colour;
  * the **weapon**: swap its model for another of the same class, or add it as a new weapon.
* **Changes** (bottom): every change in one list, with undo; **Build** (Ctrl+B) makes a test DataPC; **Test in game**
  (F5) builds, installs, starts the game and puts the original back when it closes.
* **Test builds** (bottom): your builds, to install or delete.
* **Brotherhood's, Revelations', AC2's and AC1's characters (read only)**: below AC3's personas, *Brotherhood: guards /
  citizens / courtesans / unique / Ezio / horses ...*, *Revelations: ...*, *AC2: ...* and *AC1: Altair / unique /
  assassins / present day / guards / citizens / horses ...* list every character of each game's maps and shared
  archives, each once (AC2's need its object schema, read from AssassinsCreedIIGame.exe: an exe whose code is wrapped
  has none, and AC2's are then left out - the Log says so). Open one to see it as the game builds it: each part's model
  in its bind pose (AC1: skinned onto its skeleton's rest pose) with its colour map. The Inspector's **Look** lists the character's tables that offer other parts
  (the heads, the hats, the dresses... with each row's weight): pick a row to see it. Skin, eye and garment tints
  aren't applied, parts the game switches by state (Ezio's hood up and down, the parachute) are all drawn - untick them
  in Parts - and nothing can be changed, built or animated. The first time the list is read takes about half a minute.

## Files

* Settings: `%APPDATA%\Reforged Studio\config.json` (File > Settings changes it).
* Workspace (your builds, caches, the kept originals): chosen at setup, `Documents\Reforged Studio` by default.
* Window layout: `studio\build\studio_layout.ini` (delete it for the default layout).
* Your assets: `<workspace>\assets`.
* Build cache: `<workspace>\cache\build` - placed models' collision trees and encoded textures, kept by their content so
  the next build reuses them (the build's result is the same with or without it; delete it any time).

## Troubleshooting

* **"No DataPC.forge in that folder"**: pick the game's `multi` folder.
* **No singleplayer maps listed**: set the singleplayer folder in File > Settings to an install that has
  `DataPC_DX11.forge`.
* **"can't start the engine"**: run `setup.ps1` again (it makes the `.venv` the Studio runs on), or set
  `REFORGED_STUDIO_PYTHON` to a Python 3.10+ with numpy and Pillow.
* **Imports and first map reads are slow**: `setup.ps1` builds `forgelib\native\ac3lzo.dll`, the native archive
  codec (it needs the C++ Build Tools, as the program does); without it the Studio uses its Python codec, many times
  slower. Run `setup.ps1` again to build it.
* **Test in game refuses**: close the game first; a map can't be swapped while it runs.
* **A map to import is greyed out**: hover it for the reason - usually the game's install isn't set (File >
  Settings) or that map's archive isn't in it.
* **A game file "is owned by Administrators"**: the message names the one-time command that gives the file back to
  your account.
