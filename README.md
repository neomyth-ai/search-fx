<div align="center">
  <img src="docs/assets/app-icon.png" width="118" alt="Search FX App Icon" />
  <h1>Search FX &amp; SearchFX Studio</h1>
  <p><strong>Find any sound effect or music cue by how it actually sounds — and score, edit, mix, or link complete multi-project timelines into Premiere Pro &amp; DaVinci Resolve, 100% locally on your Mac. Created by <a href="https://github.com/neomyth-ai">NeoMyth.ai</a>.</strong></p>

  <p>
    <a href="https://github.com/neomyth-ai/search-fx/releases/download/v2.2.0/Search-FX-2.2.0-Apple-Silicon.dmg">
      <img src="https://img.shields.io/badge/Download%20v2.2.0-Apple%20Silicon%20DMG-2BB598?style=for-the-badge&logo=apple&logoColor=041E18&labelColor=111111" alt="Download Search FX v2.2.0 Apple Silicon DMG" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/download/v2.2.0/Search-FX-2.2.0-Intel.dmg">
      <img src="https://img.shields.io/badge/Download%20v2.2.0-Intel%20Mac%20DMG-FFFCF5?style=for-the-badge&logo=apple&logoColor=111111&labelColor=111111" alt="Download Search FX v2.2.0 Intel DMG" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/tag/v2.2.0">
      <img src="https://img.shields.io/badge/Release-v2.2.0%20Quiet%20Studio%20%26%20Mastering%20Suite-3B7BFF?style=for-the-badge&logo=github&logoColor=white" alt="GitHub Release v2.2.0" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/latest/download/Search_FX_Launch_Film_1080p.mp4">
      <img src="https://img.shields.io/badge/%E2%96%B6%20Watch%20Launch%20Film-1080p%20HD%20With%20Sound-0284C7?style=for-the-badge" alt="Watch 1080p HD Launch Film With Sound" />
    </a>
    <img src="https://img.shields.io/badge/macOS-13.0%2B%20(Apple%20Silicon%20%2B%20Intel)-111111?style=for-the-badge" alt="macOS 13+" />
    <img src="https://img.shields.io/badge/Studio-7--Track%20Timeline%20%2B%206--Bus%20Mastering%20Console-22C07A?style=for-the-badge" alt="SearchFX Studio 7-Track Timeline + 6-Bus Mastering Console" />
    <img src="https://img.shields.io/badge/Themes-5%20Canopy%20Designs%20%C3%97%20Light%2FDark%20%C3%97%205%20Fonts-8B6CF7?style=for-the-badge" alt="5 Canopy Themes x Light/Dark x 5 Fonts" />
    <img src="https://img.shields.io/badge/License-MIT%20Core%20%2B%20Studio%20Free%20Beta-F2483B?style=for-the-badge" alt="MIT Core + Studio Free Beta" />
  </p>
</div>

<p align="center">
  <a href="https://github.com/neomyth-ai/search-fx/releases/latest/download/Search_FX_Launch_Film_1080p.mp4" title="Click to watch the full 43.5s 1080p HD Launch Film with beat-locked score, live door-creak audition &amp; tactile UI sound">
    <img src="docs/assets/search-fx-launch-preview.gif" width="100%" alt="Search FX v1.3.0 Launch Film Preview — Click for 1080p HD Video with Sound" />
  </a>
  <br/>
  <sub><strong>🎬 43.5s Launch Film Preview (What It Is · Why Filmmakers Need It · How To Use It)</strong> — <a href="https://github.com/neomyth-ai/search-fx/releases/latest/download/Search_FX_Launch_Film_1080p.mp4"><strong>▶ Watch / Download Full 1080p HD Launch Film With Sound ↗</strong></a></sub>
</p>

---

## What Is Search FX?

**Search FX** is a fast, native macOS sound-effects and music search app built for filmmakers, editors, and sound designers. Point it at any sound folders on your Mac or external drives and describe a sound the way you would say it on set:

> *"old wooden door creak in a stone hall"* · *"heavy footsteps on crusty snow"* · *"tense strings building to a hit"*

Search FX combines **names, folder hierarchies, embedded WAV metadata, bundle tracklists**, and a **local LAION-CLAP audio-listening model** running offline on ONNX Runtime — finding the right sound even when the file on disk is named `WWA_QSRT_CD03_XY_3.wav` or `PM_CNE_87.wav`.

---

## Why Filmmakers Need It

- **Quiet Studio Console & Full Re-Recording / Broadcast Mastering Suite (`NEW in v2.2.0`):**
  - **Quiet Studio Console Design & Pure Regular `400` Typography:** Rebuilt from the ground up with zero nested card-inside-card clutter, a single `50px` Studio Header + anchored **`Deliver ▾`** popover, borderless tonal Finder sidebar, progressive-disclosure 4-column cue sheet, and **5 self-hosted pure Regular `400` `.woff2` webfonts** (*Schibsted Grotesk*, *Figtree*, *Instrument Serif*, *DM Sans*, *JetBrains Mono*) across all 5 architectural themes.
  - **7-Track Waveform-Filled Timeline + Live `VO / ADR` Track:** Real audio waveforms render inside every timeline clip and the Video Guide dialogue track, joined by a dedicated **`VO / ADR`** track supporting both **`+ VO`** file import and live Mac microphone **`Rec VO`** scratch recording at the playhead, plus rubber-band **`Curve Dip`** volume keyframes.
  - **1-Click Dialogue Polish, Room-Tone Glue & `2–4 kHz` Voice-Pocket Ducking:** Clean production dialogue in one click (`95 Hz` rumble cut, `50/60/120 Hz` hum notches, `+3 dB @ 2.55 kHz` presence lift, dynamic `6–8.5 kHz` de-esser, per-shot speaker auto-leveling, and soft-knee vocal compression), bridge dead-air dialogue cuts with spectral-matched **Room-Tone Glue**, and carve a dynamic `15 ms`-lookahead `2–4 kHz` **Voice Pocket** (`70%` stereo width narrowing) in Music only while speech is active.
  - **"Put the Sound in the Shot" Acoustic Spaces, Pan & Distance:** Place any dry sound effect inside **`Dry` · `Small Room` · `Car Interior` · `Open Street` · `Forest` · `Stone Hall` · `Canyon`** convolution reverb spaces with equal-power `L ↔ R` stereo screen panning and `0–100%` next-room distance air absorption.
  - **Tactile 6-Bus Mix Console & Closed-Loop Broadcast Mastering:** Open the docked **`Mix`** console for 6 bus faders & live meters (*Dialogue · VO · SFX · Ambience · Music · Master*), live Short-Term `LUFS` & `True Peak dBTP` radar, **`Phone Check`** mobile speaker translation, **`A/B`** Raw Guide bypass, and two-pass broadcast loudness mastering (**`-16.0 LUFS`** OTT House, **`-15.0 LUFS`** OTT Punch, **`-14.0 LUFS`** YouTube/Web, **`-24.0 LUFS`** Cinema; `≤ -1.0 dBTP` true-peak brickwall) outputting **`48 kHz 24-bit`** Broadcast Master WAV, International **M&E** WAV, **3 Broadcast Bus Stems**, per-lane stems, **lossless `-c:v copy` video**, and `MIX_QC_REPORT.txt`.
- **Reimagined Adaptive Studio UI & 5 True Theme Architectures (`v2.1.0`):**
  - **5 Distinct Architectural Design Systems (Not Just Color Swaps):** *Canopy Aurora* (spatial crosshair grid, specular glass rim, emerald glow), *Frosted Glass* (`999px` refractive capsules, floating translucent islands, scenic blur backdrop), *Cinema Console* (`5px` beveled anodized hardware keycaps, amber tally LEDs, recessed darkroom wells), *Editorial Bento* (`20px` floating Swiss gallery cards on a dot-matrix canvas), and *Neo-Brutalism* (`2.2px` ink borders, `4px` hard pop shadows) — each in Light or Dark mode with bespoke vector icons, ambient SVG backdrops, and 5 mix-and-match typefaces.
  - **Aspect-Ratio-Adaptive Video Monitor (`9:16` Vertical · `1:1` Square · `16:9` Wide · `2.39:1` Scope):** Automatically reshapes the preview column to fit vertical `9:16` reels without wasted pillarboxes (giving extra horizontal width to the 6-track timeline) or expands for widescreen cinema cuts, with 1-click Theater expand.
  - **Spacious Resizable Effects Sheet & Fluid Desktop Adaptability:** Shows **8–15+ sound & music cues simultaneously** via a draggable horizontal deck splitter plus instant **`[Split View | Effects Focus | Timeline Focus]`** workspace switching, a collapsible sidebar (`⌘B`), and fluid zero-clipping topbar controls down to compact split-screen window widths.
- **SearchFX Studio (`v2.0.0` — Complete Multi-Project Sound & Music Post Suite):**
  - **Hierarchical Studio Project Manager:** Organize series, client films, and reels into **Projects → Folders → Nested Subfolders → Episodes / Video Cuts** (or blank audio sequences), automatically maintaining clean `01_Videos/`, `02_SFX/`, `03_Music/`, and `04_Exports/` folders on disk.
  - **Pro 6-Track Sound & Music Editing Timeline (`Guide` · `Ambience` · `Hits` · `Foley` · `Transitions` · `Music / Score`):** Scrub a zoomable SMPTE ruler (`00:00:00:00`), drop color-coded **Timeline Markers** (`Shift+M`) with director notes, razor-**Split** clips at the playhead (`x`), **trim left/right clip edges** non-destructively, adjust per-clip **Gain (`dB`)** and **Fade-In / Fade-Out**, lock/solo/mute tracks, browse and drop SFX or Music from the **In-Studio Library Drawer**, click **`🎵 Auto-Score`** with automatic dialogue ducking, and step back/forward with 30-step **`⌘Z` / `⇧⌘Z` Undo & Redo**.
  - **All 3 Sound Post Workflows in One App:**
    1. **Finish Inside SearchFX Studio:** Click **`🎚 Render WAV & MP4…`** to mix a sample-accurate **48 kHz 24-bit Stereo WAV Master**, per-lane **WAV Stems**, and a muxed **Preview `.mp4`** with `-1.0 dBTP` ceiling protection.
    2. **Drag Direct Timelines:** **`⤢ Drag Premiere .xml`** or **`⤢ Drag Resolve .fcpxml`** (complete with copied WAVs, Music track, muted Alternates track, and Markers — `0` offline media) straight into your cut.
    3. **Docked Premiere Pro Extension & DaVinci Resolve Plugin (`🧩 NLE Plugin`):** 1-click installer adds **`Window → Extensions → SearchFX Studio`** directly inside **Adobe Premiere Pro (2020–2027+)** (search by ear & insert onto `A1–A6` at the Premiere playhead or import full Studio cuts) plus **`Workspace → Scripts → Utility → SearchFX_Studio`** inside **DaVinci Resolve**.
  - **Canopy Theme & Typography Studio (`🎨 Themes`):** Switch live between **5 Design Languages** (*Neo-Brutalism*, *Cinema Console*, *Canopy Aurora*, *Frosted Glass* with scenic blur & scrim, and *Editorial Bento*) in **Light or Dark mode**, paired with **5 Mix-and-Match Typefaces** (*Space/SF Mono*, *New York Serif*, *Avenir Next*, *SF Rounded*, *Helvetica/Inter*).
  - **Seamless 5-Step Onboarding & Live macOS Permissions Door (`✦ Setup & Tour`):** Explains every macOS permission in plain filmmaker English with live green `✓ Ready` checks for external `/Volumes` drives, folders, Accessibility, both offline AI models, and 1-click NLE plugin setup.
- **Cryptic filenames stop hiding great sounds:** Sound packs bury thousands of recordings behind vendor codes. Search FX listens to every file once on your Mac (moving its listening windows onto the actual sound when a long take starts in silence) and tags what it hears by ear.
- **100% Read-Only Safe — never touches your audio:** Search FX never moves, renames, converts, or modifies your sound files. It stores a compact hidden `.searchfx` index alongside the folder (or in `Application Support` if a drive is read-only), so plugging that drive into another Mac makes it searchable right away without listening twice.
- **Names in minutes, listening in background chunks:** Adding a 15,000-sound drive makes every filename searchable within minutes, then fills in audio listening in 10-minute background chunks while rotating fairly across drives and noticing unplugged drives within 5 seconds.
- **The Editor's Cut (`NEW in v1.4.0`):**
  - **Waveform Sub-Clip Trimmer, Double-Click Hit Isolator & Varispeed Pitch (`±12 st`):** Multi-variation sound files don't force you to drag the whole 45-second WAV anymore. **Double-click any spike** on the 160-bar waveform (or click **`✂ Isolate Hit`**, `Shift+drag`, or press `i` / `o`) to isolate a single 1.2s hit with click-free micro-fades, audition tape-style varispeed pitch (`[` / `]` semitones), and **`⤢ Drag Sub-Clip`** straight onto your timeline while keeping your original library files 100% untouched.
  - **Floating NLE Companion Mini-Dock (`◫ Mini` or `⌘\`):** Shrinks Search FX into a sleek, always-on-top `436px` sidebar strip docked neatly beside **Adobe Premiere Pro** or **DaVinci Resolve** so you never lose sight of your cut.
  - **Pinned Project `SFX/` Folder & 1-Click `⇥ Premiere / Resolve` Drop (`d`):** Pin your episode's `SFX/` folder once (`📁 Project SFX…`). Pressing **`d`** (or clicking **`⇥ Premiere`** / **`⇥ Resolve`**) copies the WAV or rendered sub-clip straight into your project folder (`0` offline media even when external sound drives are unplugged), arms the macOS clipboard, and loads/drops it straight into Premiere Pro or DaVinci Resolve.
  - **90-Second `⚡ Rapid Pass` & Shot-Grouped Video Spotter:** Groups spotted cues cleanly by camera shot, auto-follows the playhead, lets you **drag cue blocks left/right directly on the 4-track timeline**, adds **Solo (`S`) / Mute (`M`)** per track, and includes one-hand **`⚡ Rapid Pass`** (`Space` replay · `N` next sound · `C` describe change · `Enter` approve `✓` & jump to next cue).
- **AI Video Spotter → Premiere Pro & DaVinci Resolve (`v1.3`):**
  - **Drop any `.mp4` / `.mov` edit cut (`Video` tab or `g`):** Search FX detects exact `24 / 25 / 30 / 60 fps` scene cuts (ignoring brief lightning or muzzle flashes), locates exact visual impact frames, maps guide-track dialogue so SFX don't clash over spoken lines, and understands every shot visually **100% offline** using a compact ~155 MB CLIP-ViT ONNX vision model (plus an optional free **Gemini Flash Turbo** key for deeper story reasoning).
  - **Waveform-Peak Transient Snapping:** Automatically pre-rolls sound files that start with leading silence so the actual audio waveform peak lands squarely on the exact visual hit frame (`±0 frames`).
  - **1-Click `↻ Next` Endless Sound Cycling & Mark-to-Change (`NEW in v1.3.2`):** Watch your video right inside Search FX with a 4-track visual timeline (*Ambience · Hits · Foley · Transitions*). Tap **`↻ Next`** (`n`) on any cue to endlessly audition the next matching sound from your library (up to 24–48+ distinct takes, waveform-peak aligned automatically), drop **`⚑ Mark Frame`** (`m`) pins without stopping playback, or click **`✎ Change…`** (`c`) to redirect one or multiple marked cues in plain English — including exclusions and tweaks like *"iron sword clash, no gore"* or *"shorter punchy whoosh"*.
  - **Zero-Plugin Premiere Pro (`.xml`) & DaVinci Resolve / Final Cut (`.fcpxml`) Link:** Copies used WAVs + a muted **Alternates** track into a self-contained project folder (`0` offline media, original library untouched) and lets you **`⤢ Drag`** the synced multi-track sequence straight from Search FX into Premiere's Project bin or Resolve's Media Pool.
- **Built for real NLE timelines (`Filmmaker Cut`):**
  - **160-Bar Waveform Scrubber:** See every hit, gap, and decay tail in the docked player before you drop a clip.
  - **Starred Pulls (`★`) & One-Click Folder Copy:** Shortlist sounds across SFX and Music with `★` (or `p`), then click **Copy to folder…** to copy clean duplicates straight into your scene or episode `SFX/` folder.
  - **Native macOS Drag-to-Timeline (`⤢ Drag`) & `Copy file` (`f`):** Drag any result straight from Search FX onto **Adobe Premiere Pro**, **DaVinci Resolve**, **Final Cut Pro**, or **Finder** (strictly copy-only at the macOS `AppKit` level so originals never move).
  - **SFX ↔ Music Switch & Acoustic Similarity:** Toggle between Sound Effects and Music (`t`), filter by duration, channels, shape, or folder, and hit **More like this** (`s`) to find acoustically similar recordings.
- **Zero Battery Drain, `70%` Lower Startup RAM & Apple Silicon Efficiency Mode (`v1.2.0`):**
  - **`0.0%` CPU when idle & hidden:** Frontend timers and animations sleep completely when Search FX is in the background, and deep-idle drives aren't spun up unnecessarily.
  - **`3.6×` faster startup & `70%` less startup RAM (~332 MB vs 1.1 GB):** Pre-caches static prompt embeddings on disk, lazy-loads ONNX Runtime only when needed, and unloads idle text-encoder sessions after 3 minutes.
  - **NLE-friendly Efficiency-Core QoS & Battery Saver:** Pins background indexing strictly to Apple Silicon Efficiency (E) cores via macOS `taskpolicy -b` so Premiere and Resolve never drop frames, and automatically pauses heavy AI listening chunks while on laptop battery power.
- **1-Click In-App OTA Updates, Guided Setup Tour & Automatic Model Updates (`v1.2.0`):**
  - **In-App OTA Updater:** Checks GitHub Releases automatically, downloads and verifies the `.app.zip` update, clears macOS quarantine, and restarts into the new version in one click.
  - **Guided Setup, Permissions & Filmmaker Tour (`✦ Setup & Tour`):** Walks first-time users through macOS external-drive permissions, adding sound folders, installing the local CLAP model, and the 4 core timeline shortcuts.
  - **Periodic Listening Model Updates:** Checks every 7 days (or on demand via **Check for updates**) for updated upstream CLAP listening-model weights and upgrades atomically in the background without interrupting search.
- **Zero cloud, zero accounts, zero subscriptions:** Runs completely offline after a one-time ~785 MB model download (or pick an existing model folder via **Use a model folder…**).

---

## How To Use It

1. **Install:** Open `Search-FX-2.2.0-Apple-Silicon.dmg` (M1 / M2 / M3 / M4) or `Search-FX-2.2.0-Intel.dmg` (Intel Macs) and drag **Search FX** to **Applications**.
   - *First open on macOS:* Because Search FX is free and ad-hoc signed rather than sold through the App Store, macOS may show *"Not Opened"* on first launch. Open **System Settings → Privacy & Security** and click **Open Anyway** once. All future updates install in **1 click directly inside Search FX** without opening another DMG.
   - *Using a third-party DMG helper (such as Vorssaint)?* If a helper intercepts dragging on your first install with *"Could not install"*, select **Search FX** in the mounted DMG, press `⌘C`, open **Applications** (`⌘⇧A` in Finder), and press `⌘V`.
2. **Follow the 60-second Guided Setup (`✦ Setup & Tour`):** On first launch, Search FX checks external-drive permissions, lets you add your sound folders, and sets up the ~785 MB local CLAP listening model (**Copy from drive**, resumable **Download**, or **Use a model folder…**).
3. **Search, audition & pull to your cut:** Type a natural description, arrow through results with **Auto-play** and the **waveform scrubber**, star your picks (`p`), and either **⤢ Drag** straight into Premiere / Resolve or click **Copy to folder…**.
4. **Auto-spot sound effects onto any video cut (`Video` tab or `g`):** Pick a rough cut or scene `.mp4`/`.mov`, preview the 4-track synced SFX mix live inside Search FX, tap **`↻ Next`** (`n`) to keep cycling fresh alternatives from your library, mark moments (`⚑`) and click **`✎ Change…`** (`c`) to describe a different sound, and drag **`⤢ Drag Premiere .xml`** or **`⤢ Drag Resolve .fcpxml`** straight into your editing timeline.
5. **Stay up to date in 1 click:** Click **Check for updates** in the Library sidebar any time to check both Search FX app releases and AI listening-model updates.

### Keyboard Shortcuts

| Key | Action |
|---|---|
| `↑` / `↓` | Move through results (auto-plays as you browse) |
| `Space` | Play / Pause |
| `←` / `→` | Scrub back / forward (`Shift` for larger jumps) |
| `r` / `l` / `m` | Restart from start / Loop toggle / Mute |
| `p` / `v` | Star or unstar sound for Pulls / View all Starred Pulls |
| `i` / `o` / `x` | Set Waveform Sub-Clip **In** / **Out** / Clear trim & pitch (or **double-click waveform** to auto-isolate one hit) |
| `[` / `]` | Pitch / Speed `-1` / `+1` semitone (live varispeed preview + sub-clip render) |
| `d` / `⌘\` | **1-Click Send to Premiere / Resolve** (copies into Project `SFX/` folder) / Toggle **Floating Mini-Dock** |
| `f` / `c` | Copy audio file or trimmed sub-clip (for `⌘V` into Premiere/Finder) / Copy file path |
| `Enter` | Reveal file in Finder |
| `s` | Find acoustically similar sounds (*More like this*) |
| `t` / `g` | Switch between **SFX** and **Music** / Open **SearchFX Studio** |
| `⌘Z` / `⇧⌘Z` *(in Studio)* | Multi-step **Undo** / **Redo** across all timeline & cue edits |
| `x` / `Shift+M` *(in Studio)* | **✂ Split** selected clip at red playhead / Add color-coded **⚑ SMPTE Timeline Marker** |
| `n` / `b` *(in Studio)* | 1-click **↻ Next** / **◀ Previous** alternative sound from library + instant video audition |
| `c` / `m` / `Enter` *(in Studio)* | **✎ Change…** (describe replacement) / **⚑ Mark Frame** pin / **✓ Approve & Jump to Next Cue** |
| `/` / `h` | Focus search bar / Home (clear search & filters) |

---

## Command-Line & AI Agent Workflow

With `Search FX.app` installed in `/Applications`, scripts and AI filmmaking agents can query every connected sound library directly from Terminal and get exact Finder paths or JSON:

```bash
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx search "slow wooden door creak, stone room" --top 5
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx layers "storm wind" "distant thunder" "rain on tin roof"
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx search "tense strings building" --mode music --json
```

---

## Building & Testing From Source

Search FX uses one shared Python engine (`engine/`), a zero-build single-file UI (`engine/ui/index.html`), and a lightweight native C launcher (`app/launcher/launcher.c`) that embeds standalone CPython 3.12 + PyObjC WebKit.

```bash
# 1. Run all 9 automated test suites (every suite must end with ALL PASS)
pip3 install numpy onnxruntime tokenizers soundfile
for t in tests/test_*.py; do python3 "$t" || break; done

# 2. Run from source
SFX_APP=1 python3 app/main.py --browser

# 3. Build Search FX.app + DMG on macOS (requires free Xcode Command Line Tools)
bash tools/build_mac.sh          # Apple Silicon -> build/out/Search FX 2.0.0 (Apple Silicon).dmg
bash tools/build_mac.sh x86_64   # Intel         -> build/out/Search FX 2.0.0 (Intel).dmg
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how indexing, fingerprinting, and chunked CLAP listening work, and [docs/RELEASING.md](docs/RELEASING.md) for packaging details.

---

## License & AI Model Weights

- **Search FX Core Search Engine (`LICENSE` — MIT License):** Core local sound-effects & music search, indexing, and playback (`engine/sfxlib.py`, `engine/build_index.py`, `engine/sfx.py`) are released under the **MIT License** · Copyright © 2026 [NeoMyth.ai](https://github.com/neomyth-ai). Third-party open-source package notices are listed in [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).
- **SearchFX Studio & NLE Extension Suite (`STUDIO-LICENSE.txt` — Free Beta / Commercial Resale Reserved):** `SearchFX Studio` multi-project management, the 6-track sound & music timeline & 48 kHz mixdown engine (`engine/studio.py`), and the Adobe Premiere Pro / DaVinci Resolve plugins (`engine/nle_extensions.py`) are free to use for personal and commercial film/video production during Free Beta under [STUDIO-LICENSE.txt](STUDIO-LICENSE.txt), with commercial redistribution, rebranding, and resale rights reserved by **NeoMyth.ai**.
- **LAION-CLAP Listening Model Weights (`Apache-2.0` / `CC0-1.0` — Commercial Use & Redistribution Permitted):**
  - Search FX does **not** bundle model weights inside this repository or the `.dmg` installer. On first setup, the app downloads the ONNX listening model on demand from [`Xenova/larger_clap_general`](https://huggingface.co/Xenova/larger_clap_general) (an ONNX conversion of [`laion/larger_clap_general`](https://huggingface.co/laion/larger_clap_general)), or copies an existing user-provided model folder.
  - Upstream [`laion/larger_clap_general`](https://huggingface.co/laion/larger_clap_general) weights are published under the **Apache License 2.0** (`license: apache-2.0`), and the upstream [`LAION-AI/CLAP`](https://github.com/LAION-AI/CLAP) codebase is published under **CC0-1.0** — both explicitly permit **commercial use, modification, and redistribution** subject to preserving the standard Apache-2.0 license and attribution notices.
- **CLIP-ViT Local Vision Model (`MIT License` — Commercial Use & Redistribution Permitted):**
  - Video Spotter's optional local vision download ([`Xenova/clip-vit-base-patch32`](https://huggingface.co/Xenova/clip-vit-base-patch32), an ONNX conversion of [`openai/clip-vit-base-patch32`](https://huggingface.co/openai/clip-vit-base-patch32)) is downloaded on demand (~155 MB) and licensed under the **MIT License**.
