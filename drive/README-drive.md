# Search FX

Created by NeoMyth.AI.

Find any sound in this library by describing it. Results play instantly and open in Finder.

## Open it

Double-click **Search FX** in this folder. A browser tab opens at `127.0.0.1:8765`. That's the app, running only on your Mac. Close the Terminal window to quit.

The first time on a new Mac it sets itself up. That takes about a minute and needs internet once.

## Setting it up on a new Mac

1. Copy this `_SFX Search` folder to the new Mac or drive. Keep `index` and `models` inside it, so nothing has to be listened to again.
2. Double-click **Search FX**. The first run takes about a minute and needs internet once.
3. If macOS says it can't check the file for malicious software, go to System Settings > Privacy & Security and click **Open Anyway**. You only do this once.
4. Check the folder shown in the **Library** panel on the left. If it isn't your sound effects folder, click **Change folder** and pick it.

## Where the sounds can be

Anywhere. The app looks in this order:

1. **The folder you picked with Change folder.** It's saved in `_SFX Search/library.json`, relative to this folder when both are on the same drive, so it keeps working if the drive is renamed or another Mac mounts it under a different name.
2. **A folder the index recognises.** If `_SFX Search` sits next to your library folder (for example `Sound Effects/_SFX Search` and `Sound Effects/SFX Library`), the app finds the library by matching the files it already knows.
3. **The folder that holds `_SFX Search`.** Everything in it is searched, apart from `_SFX Search` itself.

If the chosen folder is on a drive that isn't connected, the app says so and waits. It doesn't index anything else in the meantime. **Find automatically** (next to Change folder) drops the saved choice.

If the library is arranged differently from the index, click **Check for new sounds** once. Files are matched by an audio fingerprint, so all the listening work carries over. It takes minutes, not hours. If your folder holds different sounds altogether, the app builds a fresh index for them on its own. With listening that takes hours, like the first pass.

## Search

Type what you need the way you'd say it on set:

- `slow wooden door creak, big stone room`
- `distant thunder roll, no rain`
- `crowd murmur indoors`
- `metal impact with a long tail`

You can filter by length, mono/stereo, and shape (one-shot, steady, evolving), and narrow the search to one bundle.

| Key | Does |
|---|---|
| ↑ ↓ | move through results (they audition as you go) |
| space | play / pause |
| ← → | skip back / forward (hold shift for bigger jumps) |
| r | play from the start |
| l | loop on / off |
| m | mute |
| enter | show in Finder |
| c | copy the file path |
| s | more like this |
| / | back to the search box |
| h | home: clear the search and filters |
| t | switch between sound effects and music |

**Home** (top left, or press h) clears the search, the filters and More like this, and takes you back to the start. Whatever is playing keeps playing.

**The player** along the bottom has previous and next result, play, restart, loop, a scrub bar you can drag, volume and mute. Turn off **Auto-play** if you'd rather move through results in silence. The player remembers volume, loop and auto-play on each Mac.

**Getting a sound into Premiere or Resolve:** press enter to reveal it in Finder, then drag it into the timeline.

**More like this** finds sounds that are acoustically similar, whatever they're called. Use it when you've found something close but not right.

## Sound effects and music

The **SFX / MUSIC** switch at the top decides what you're searching. Each side has its own examples and filters: music gets track lengths (under 30s up to 3m+), and its results show what the music sounds like (dark, piano, trailer…) instead of what a sound effect contains.

What counts as music:

- **Everything in a folder called MUSIC** (or soundtrack, OST, BGM). Music only.
- **Music inside your SFX folders.** Files with music or song in the name, and anything 20 seconds or longer that sounds like music to the app (horror underscore, trailer cues, meme songs, musical drones), show in **both** modes. You filed them as sound effects, so they stay findable there too.
- **Everything else** is a sound effect.

The app gets some of these wrong, especially musical drones and soundscapes. Fix any result with the **In SFX / In Music / In both** menu at the end of its buttons. The fix is shared with the team like tags. **Automatic** undoes it.

Folders called SFX or MUSIC are looked through for everything else: the folder list starts at your vendors, and `SFX/Sonnis/GDC 2024/…` is described the same way as before you tidied up.

## How it finds things

The search combines three signals:

- **Names and metadata:** filenames, folder names, the bundle tracklists, and the descriptions embedded inside the WAVs.
- **The audio itself:** an AI model (LAION CLAP) that has listened to every file and can match a description against how it actually sounds.
- **What it hears:** short tags the model gives each sound, shown under the result. These help most on files with useless names like `PM_CNE_87.wav`.

If the app says **keyword mode**, the listening model isn't on this drive yet. Double-click **Set up listening** and leave it running. It downloads the model (about 800 MB, once) and listens to the library, and it resumes if interrupted.

## Adding sounds

Drop a new pack anywhere inside `Sound Effects`, but not inside `_SFX Search`. WAV, AIFF, MP3, FLAC, OGG, M4A and CAF all work.

While the app is open, it notices new files within a couple of minutes. It waits until the folder stops changing, so it never reads a copy that's still in progress. Then it reads the new files, listens to them, and adds them to the results and the folder list.

- Click **Check for new sounds** to add them right away.
- Turn off **Auto-add** if you'd rather add things by hand.

A few more things it handles:

- **Renamed or moved folders.** Files are recognised by their audio, so nothing gets analysed twice.
- **Deleted files.** They drop out of the results.
- **A drive unplugged or a folder dragged away.** If most of the library suddenly goes missing, the app asks before changing anything.
- **Several Macs.** Each Mac keeps its own record of changes, and only one Mac updates the library at a time, so the team can share one library safely.

## Tags

**+ Tag** on any result adds a tag the whole team sees, like `used in EP3` or `hero door`. Tags are searchable.

## Library check

The **Library check** button opens a report on the library itself:

- damaged files that can't be played
- sounds whose names don't match how they sound
- files with uninformative names, described by ear
- each bundle's tracklist compared with what's actually on the drive

## Through Claude

Connect the `Sound Effects` folder in the Claude desktop app and ask for sounds in plain language. You can also describe a whole scene and ask for the layers. Claude runs this same search and answers with exact Finder paths.

## Please don't

- rename or move `_SFX Search` (the folder keeps its old name; the app finds itself by it)
- edit anything in `index/` by hand

Everything here is rebuilt from the sounds themselves, so if the index ever breaks, a rebuild gets it back.
