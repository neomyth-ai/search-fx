<div align="center">
  <img src="docs/assets/app-icon.png" width="118" alt="Search FX App Icon" />
  <h1>Search FX &amp; SearchFX Studio</h1>
  <p><strong>Find any sound effect or music cue by how it actually sounds — and score, edit, mix, or link complete multi-project timelines into Premiere Pro &amp; DaVinci Resolve, 100% locally on macOS &amp; Windows 10/11. Created by <a href="https://github.com/neomyth-ai">NeoMyth.ai</a>.</strong></p>

  <p>
    <a href="https://github.com/neomyth-ai/search-fx/releases/download/v2.6.0/Search-FX-2.6.0-Apple-Silicon.dmg">
      <img src="https://img.shields.io/badge/Download%20v2.6.0-Apple%20Silicon%20DMG-F2F2F7?style=for-the-badge&logo=apple&logoColor=09090B&labelColor=111114" alt="Download Search FX v2.6.0 Apple Silicon DMG" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/download/v2.6.0/Search-FX-2.6.0-Intel.dmg">
      <img src="https://img.shields.io/badge/Download%20v2.6.0-Intel%20Mac%20DMG-0A84FF?style=for-the-badge&logo=apple&logoColor=FFFFFF&labelColor=111114" alt="Download Search FX v2.6.0 Intel DMG" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/download/v2.6.0/Search-FX-2.6.0-Windows-x64.zip">
      <img src="https://img.shields.io/badge/Download%20v2.6.0-Windows%2010%2F11%20(64--bit)-0078D4?style=for-the-badge&logo=windows11&logoColor=FFFFFF&labelColor=111114" alt="Download Search FX v2.6.0 Windows 10/11 x64 ZIP" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/tag/v2.6.0">
      <img src="https://img.shields.io/badge/Release-v2.6.0%20Smart%20Re--Spot%20%2B%20Apple%20LiquidGlass%20%2B%20Decluttered%20Studio-0A84FF?style=for-the-badge&logo=github&logoColor=white" alt="GitHub Release v2.6.0" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/latest/download/Search_FX_Launch_Film_1080p.mp4">
      <img src="https://img.shields.io/badge/%E2%96%B6%20Watch%20Launch%20Film-1080p%20HD%20With%20Sound-0284C7?style=for-the-badge" alt="Watch 1080p HD Launch Film With Sound" />
    </a>
    <img src="https://img.shields.io/badge/Platform-macOS%2013%2B%20%7C%20Windows%2010%2F11%20x64-111111?style=for-the-badge" alt="macOS 13+ and Windows 10/11 x64" />
    <img src="https://img.shields.io/badge/Studio-8--Module%20FX%20Inspector%20%2B%207--Track%20Mastering-22C07A?style=for-the-badge" alt="SearchFX Studio 8-Module FX Inspector + 7-Track Mastering" />
    <img src="https://img.shields.io/badge/Themes-6%20Visual%20Worlds%20%C3%97%20Light%2FDark%20%C3%97%205%20Fonts-8B6CF7?style=for-the-badge" alt="6 Visual Worlds x Light/Dark x 5 Fonts" />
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

**Search FX** is a fast, native **macOS &amp; Windows 10/11** sound-effects and music search app built for filmmakers, editors, and sound designers. Point it at any sound folders on your computer or external SSDs and describe a sound the way you would say it on set:

> *"old wooden door creak in a stone hall"* · *"heavy footsteps on crusty snow"* · *"tense strings building to a hit"*

Search FX combines **names, folder hierarchies, embedded WAV metadata, bundle tracklists**, and a **local LAION-CLAP audio-listening model** running offline on ONNX Runtime — finding the right sound even when the file on disk is named `WWA_QSRT_CD03_XY_3.wav` or `PM_CNE_87.wav`.

---

## Why Filmmakers Need It

- **Smart Re-Spot (`Library + AI`), Apple LiquidGlass Frosted Refraction &amp; Decluttered Studio Architecture (`NEW in v2.6.0`):**
  - **Smart Re-Spot (`Re-Spot ▾`) with Rejected-Pick Memory &amp; Track/Range Scopes:** Refresh **Other Tracks** (*Ambience, Hits &amp; Transitions while keeping Foley*), **Pick Tracks**, **Marked `In–Out` Range**, or **Full Timeline** — choosing **`Smart Fill`**, **`AI Create`**, **`Forge 3-Layer`**, or **`Library Only`**, steering with natural-language director notes, protecting **`Approved` (`✓`)** cues, and never repeating rejected picks.
  - **CLAP-Dominant Relevance Gate, Waveform Transient Quality Filters &amp; Resilient Cloud→Local→Forger Cascade:** Prevents music/drum-kit/dubstep/speech bleed on non-foley lanes via waveform crest/flux gates and CLAP semantic scoring, aligns risers/swell peaks onto visual cut points, and automatically cascades from Cloud BYOK to Offline Local AI (`Stable Audio 3.0 Small SFX`) to `3-Layer Hybrid Forger` so spotting never stalls.
  - **Calm 3-Zone Studio Top Bar &amp; Organized Left Sidebar:** Distilled into an overflow-proof 3-zone header (*Mode Switcher* · *Load Video / Re-Spot / Design Style* · *FX / Mix / Layout / Deliver / Themes / Settings*) while shifting **`Create`**, **`Clean`**, **Density / Source**, **Mix Target (`-16.0 LUFS`)**, and the **AI Sound Conductor** card into a dedicated **`Spotting &amp; Mix`** sidebar section.
  - **Apple LiquidGlass Frosted Blur, Etched Micro-Texture &amp; Specular Bevels:** Top-level `<body>` popover portaling delivers full `40px+` frosted optical blur over busy timelines with zero text bleed, paired with etched-silica micro-grain texture, overhead prismatic caustics, concave optical wells, and curved sapphire/pearl glass capsules in Dark and Light modes.
- **AI Sound Conductor, Offline Clean &amp; Split Audio, 3-Engine AI SFX Suite &amp; Complete Post-Production Finishing (`v2.5.0`):**
  - **Offline AI Sound Conductor (`Qwen3-1.7B` INT4 ONNX · `0 MB` Idle RAM):** Orchestrates all specialist AI engines in an isolated Efficiency-core worker — reading multi-axis visual surfaces (`stone`, `dirt`, `wood`, `metal`, `cloth`, `water`, `fire`, `foliage`, `glass`), rescuing hard-to-find offline library files via **3-angle multi-query `CLAP` search (`Alt Match`)**, feeding distinct `Attack + Body + Tail` physical recipes to `Hybrid Forger`, translating director/story notes into clean acoustic synthesis prompts, and flagging noisy or music-contaminated video guide tracks for 1-click cleanup.
  - **Offline 3-Model `Clean & Split` Audio Suite (`⌥⌘S` — `HTDemucs` + `DeepFilterNet3` + `MDX Reverb`):** Separate any video guide, timeline clip, `In–Out` range, or external file into **Voice, Impacts, Bass &amp; Music** stems at `48 kHz 24-bit`, scrub `0–100%` **Noise** and **Room Echo** removal with `~15 ms` live phase-residual remixing and **A/B Cleaned vs. Original** switching, and apply non-destructively as your **Clean Guide** (automatically staged as `[CLEAN GUIDE]` in Premiere Pro `.xml` and DaVinci Resolve `.fcpxml`).
  - **3-Engine AI Sound Creation (`⌥⌘G`) &amp; Video `In–Out` Sound Creator (`⌥⌘I`):** Synthesize custom `48 kHz 24-bit` stereo WAVs via **Hybrid Forger** (`<0.25s`, zero download), **Offline Local AI** (`Stable Audio 3.0 Small SFX` 4-bit ONNX, `~683 MB`), or optional **Cloud Studio** (`ElevenLabs` BYOK). Mark **`I` / `O`** on any video moment and click **`AI In–Out`** to analyze the visual frames and drop a frame-synced sound onto the timeline, or spot entire cuts with **`Smart Fill`**, **`Forge All`**, or **`AI Create`**.
  - **Universal Right-Click Context Menus, Saved Custom Workspaces &amp; Broadcast Mix Preflight:** Right-click across all 8 app surfaces for clip DSP (**Reverse `⌥R`**, **Pitch `-6..+6 st`**, **Normalize `-3 dB`**, **Smooth Fades**, **Copy/Paste Clip `⌘C / ⌘V`**, **Fill Ambience Gaps with Room Tone**, **Shot-Matched AI Regenerate**), save custom named workspace layouts (`Layout → Save Current…`) that reopen exactly as you left them, toggle **`9:16` (`16%–76%`) &amp; `16:9` Safe-Zone Guides**, monitor **`Mono Fold` (`⌥⇧M`)** &amp; live **Stereo Phase**, and run **`Deliver → Check Mix Health`** + 1-click **`Auto-Balance`**.
- **10 Filmmaker Sound Design Styles, 6 Theme-Matched Icon Packs &amp; Clean 3-Zone Studio Bar (`v2.4.3`):**
  - **10 Skill-Grounded Sound Design Styles (`Design Style` Beside `Re-Spot`):** Automatically analyzes your uploaded cut's aspect ratio (`9:16` vs `16:9` / `2.39:1`), shot cut speed, active speech, and visual frames to apply the best style on first spot — or switch live across **10 styles** (*9:16 Vertical OTT · Mythic &amp; Period Epic · Horror &amp; Supernatural · Action &amp; Combat · Thriller &amp; Noir · Naturalistic Cinema Drama · Trailer &amp; Teaser · Sci-Fi &amp; Cyber World · Documentary &amp; Verite · Commercial &amp; Product*) with instant lane mix balance, restraint mutes, and bus FX.
  - **6 Complete Spatial &amp; Material Transformations + 6 Dedicated Vector Icon Systems (`348` Offline SVGs):** Morph live across **Apple LiquidGlass · visionOS Spatial** (*Liquid Glass Color* multi-plane translucent glass with top-left specular rims), **Apple Studio Pro · XDR Graphite** (*Heroicons v2* precision vectors), **Neumorphic Tactile Studio** (*Phosphor Duotone* two-plane soft relief), **Neo-Brutalist Zine Print** (*Remix Icon* solid drafting ink), **Analog SSL Mixing Console** (*Lucide* `1.85px` CAD hardware schematics), and **Swiss Bento Gallery** (*Phosphor Light* minimalist hairlines) — each in **Light &amp; Dark mode** with **5 self-hosted pure Regular `400` typefaces**.
  - **Clean 3-Zone Studio Header, Normalized Premiere Pro Dockable Panels &amp; Editable SMPTE Timecode:** Streamlined into three scannable header zones (*Workspace Switcher* · unified *Density / Re-Spot / Design Style* command pod · *FX / Mix / Layout / Deliver / Themes / Settings*), normalized live panel splitter math (`0px` bottom gap across all hidden/visible panel states), 5-zone drag-and-drop panel docking, and editable/scrubbable SMPTE timecode (`HH:MM:SS:FF`, `11412`, or `+12` frames).
- **Adobe Premiere Pro Default Keyboard Shortcuts &amp; Pre-Existing NLE Shortcut Importer (`v2.3.4`):**
  - **Muscle-Memory Premiere Pro Defaults Out of the Box:** Ships with **68 Adobe Premiere Pro keyboard shortcuts** active by default — `Space` Play/Stop, `J / K / L` multi-speed shuttle (`1× → 1.5× → 2× → 3×`), `← / →` 1-frame step (`⇧← / ⇧→` 5-frame step), `↑ / ↓` Previous/Next Edit or result, `I / O` Mark In/Out (`⌥X` Clear In/Out, `⇧I / ⇧O` Go to In/Out), `.` Overwrite to Premiere/Resolve, `,` Insert onto active Studio timeline, `⌘K` (`Ctrl+K`) Add Edit / Razor Split, `M` Add Marker (`⇧M` Next Marker), `[` / `]` `-1 / +1 dB` Clip Gain, `⇧⌘E` Enable/Mute clip, `= / - / \` Zoom In / Out / Zoom-to-Sequence, `⇧5` Effect Controls (8-Module FX Inspector), `⇧6` Audio Track Mixer (6-Bus Console), `⌥⌘C / ⌥⌘V` Copy/Paste FX Attributes, and `⌥⌘K` (`Alt+Ctrl+K`) Keyboard Shortcuts Sheet.
  - **Interactive Menu Sheet &amp; 1-Click Custom Key Rebinding:** Open from the top **`Shortcuts`** bar button or **`Search FX → Keyboard Shortcuts… (⌥⌘K)`** (`Help → Keyboard Shortcuts Reference… ⌘/`) to search by action or key, click any keycap to rebind (`Delete` to unbind, automatic conflict resolution), switch between **4 NLE Presets** (*Adobe Premiere Pro · DaVinci Resolve · Final Cut Pro · Search FX Classic*), or export/share `.json` profiles.
  - **Auto-Discovery &amp; File Importer for Your Pre-Existing NLE Shortcuts:** Automatically detects custom keyboard profiles already saved on your Mac or Windows PC (`~/Documents/Adobe/Premiere Pro/*/Profile-*/*.kys`, DaVinci Resolve `Preferences/Keyboard/*.txt`, Final Cut Pro `Command Sets/*.commandset`, and installed NLE presets like `Avid MC 5.kys`) for **1-click import**, or drag-and-drop any `.kys`, `.txt`, `.commandset`, or `.json` file right onto the sheet.
- **Native Windows 10/11 x64 Edition with EcoQoS Efficiency &amp; Zero-Console Architecture (`v2.3.3`):**
  - **Lightweight Edge WebView2 Desktop Engine (`0%` Idle CPU, `~80 MB` Active RAM):** Uses Windows 10/11's built-in hardware-accelerated Microsoft Edge WebView2 (zero Electron bloat) with Per-Monitor V2 4K HiDPI sharpness, native Win32 `CF_HDROP` `150 µs` clipboard WAV file copy (`Ctrl+V` pastes audio files directly into Premiere Pro, DaVinci Resolve, or File Explorer), and a taskbar-aware always-on-top Mini-Dock (`Ctrl+\`).
  - **Windows 11 EcoQoS Efficiency Mode &amp; Zero Console Flashes:** Background audio indexing and video spotting run automatically in **Windows EcoQoS (`ProcessPowerThrottling` E-core scheduling + `BELOW_NORMAL_PRIORITY_CLASS`)** with `CREATE_NO_WINDOW` on every child worker so zero black `cmd.exe` windows ever flash, and native `GetSystemPowerStatus` pauses heavy AI listening on laptop battery power.
  - **100% Self-Contained Portable Package + Bundled FFmpeg &amp; 1-Click NLE Plugins:** Ships with embedded CPython 3.12 (`x86_64-pc-windows-msvc`), precompiled `.pyc` bytecode, bundled `ffmpeg.exe` (for video spotting and two-pass `-16.0 LUFS` mastering out of the box), 1-click user-level Premiere Pro CEP (`%APPDATA%\Adobe\CEP\extensions` + automatic `HKCU` `PlayerDebugMode`) &amp; DaVinci Resolve plugins, and atomic in-app Windows OTA updates.
- **Apple Studio Pro Interface & 8-Module Sound-Design & FX Suite (`v2.3.0`):**
  - **Apple Studio Pro Split-Pane Architecture & Framer Motion Spring Physics:** Re-engineered with neutral Pro Display XDR obsidian-zinc surfaces (`#09090B` / `#111114` / `#17171C`), machined alabaster `#F2F2F7` primary actions, Logic Pro amber timecode, flush Final Cut Pro `1px` edge-to-edge split panes, and offline-bundled **Framer Motion (`motion@15.0.3`)** tactile spring physics on drawers, popovers, and touch controls.
  - **Collapsible Right-Side FX Inspector Drawer (`⌘I` — Clip & Track Bus FX):** Opens neatly along the right edge without covering your video monitor or 7-track timeline, letting you sculpt individual cues or entire track buses (`fx` header toggle) with **`Dry A/B`** instant bypass, **`Copy` / `Paste` FX (`⌥⌘C` / `⌥⌘V`)**, and **12 Built-In Story Presets + Custom Saved Presets** (*Next-Room Door, Phone Speaker, Walkie-Talkie, Temple Vault, Dream Echo, Alley Slap, Cinema Sub Hit, Reverse Riser, Helmet POV, Underwater, Analog Tape*).
  - **Tactile Direct-Manipulation Surfaces (Zero Generic Range Sticks):** Drag a glowing puck across the **2D Glass X/Y Space & Echo Acoustic Touch Field**, sculpt frequency response directly on the **Draggable 3-Band Visual Bezier EQ Curve**, and dial parameters via **21 Apple Control-Center Filled Scrub Capsules**.
  - **8 Real-Time WebAudio + `48 kHz Float64` Offline DSP Modules:**
    1. **Chroma Space Reverb** (*9 physical acoustic spaces*, `0.15–6.0s` decay, `0–120ms` pre-delay, air damping, wet/dry mix, and automatic **`Auto-Tail`** reverb-tail extension)
    2. **Stereo & Ping-Pong Tape Echo** (`20–1200ms` delay, `0–85%` feedback, `400 Hz–12 kHz` analog tape filter, ping-pong L/R bounce, wet mix)
    3. **3-Band Parametric EQ** (Low Shelf `80–320 Hz`, Mid Bell `250 Hz–6 kHz`, Air Shelf `3–12 kHz`, `±15 dB`)
    4. **Worldizer Scene & Barrier Simulator** (*Behind Closed Door, Inside Car Trunk, Phone Speaker, Walkie-Talkie, Vintage Radio, Megaphone, Helmet Visor POV, Underwater*)
    5. **Impact Transient Shaper, `55 Hz` Cinema Sub-Bass Harmonic & Analog Tape Saturation**
    6. **Optical Dynamics Compressor & Noise Gate**
    7. **Reverse Swell / Riser & `±12 st` Pitch Shift**
    8. **Mid/Side Stereo Width (`0%` Mono to `200%` Wide) & Equal-Power Screen Pan**
  - **Wet-FX Active + Raw-Dry Muted Premiere Pro (`.xml`) & DaVinci Resolve (`.fcpxml`) Handoff:** Exporting timelines with active clip or track-bus FX automatically renders **`48 kHz 24-bit` Wet FX WAVs** (including full reverb and echo tails) onto your active timeline tracks so Premiere Pro and DaVinci Resolve sound 100% identical immediately — while placing the untouched **`[DRY RAW]`** original WAV muted directly underneath on the `Alternates` track for non-destructive NLE remixing.
- **Quiet Studio Console & Full Re-Recording / Broadcast Mastering Suite (`v2.2.0`):**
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

1. **Install on macOS or Windows 10/11:**
   - **macOS:** Open `Search-FX-2.4.3-Apple-Silicon.dmg` (M1 / M2 / M3 / M4) or `Search-FX-2.4.3-Intel.dmg` (Intel Macs) and drag **Search FX** to **Applications**.
     - *First open on macOS:* Because Search FX is free and ad-hoc signed rather than sold through the App Store, macOS may show *"Not Opened"* on first launch. Open **System Settings → Privacy & Security** and click **Open Anyway** once. All future updates install in **1 click directly inside Search FX**.
     - *Using a third-party DMG helper (such as Vorssaint)?* Select **Search FX** in the mounted DMG, press `⌘C`, open **Applications** (`⌘⇧A` in Finder), and press `⌘V`.
   - **Windows 10 / 11 (64-bit):** Unzip `Search-FX-2.4.3-Windows-x64.zip` anywhere you keep your apps (for example `Desktop`, `Documents`, or `C:\Users\<You>\Apps\Search FX`) and double-click **`Search FX.exe`** (optionally run **`Create Desktop & Start Menu Shortcut.cmd`** once to pin Search FX to your Start Menu and Desktop — zero Administrator rights needed).
     - *First open on Windows:* Because Search FX is free and open-source without a paid commercial code-signing certificate, Windows Defender SmartScreen may show *"Windows protected your PC"* once — click **More info → Run anyway**. All future updates install in **1 click directly inside Search FX**.
2. **Follow the 60-second Guided Setup (`✦ Setup & Tour`):** On first launch, Search FX checks external-drive permissions, lets you add your sound folders, and sets up the ~785 MB local CLAP listening model (**Copy from drive**, resumable **Download**, or **Use a model folder…**).
3. **Search, audition & pull to your cut:** Type a natural description, arrow through results with **Auto-play** and the **waveform scrubber**, star your picks (`p`), and either **⤢ Drag** straight into Premiere / Resolve or click **Copy to folder…**.
4. **Auto-spot sound effects onto any video cut (`Video` tab or `g`):** Pick a rough cut or scene `.mp4`/`.mov`, preview the 4-track synced SFX mix live inside Search FX, tap **`↻ Next`** (`n`) to keep cycling fresh alternatives from your library, mark moments (`⚑`) and click **`✎ Change…`** (`c`) to describe a different sound, and drag **`⤢ Drag Premiere .xml`** or **`⤢ Drag Resolve .fcpxml`** straight into your editing timeline.
5. **Stay up to date in 1 click:** Click **Check for updates** in the Library sidebar any time to check both Search FX app releases and AI listening-model updates.

### Keyboard Shortcuts (Adobe Premiere Pro Defaults + Custom NLE Importer)

Open the interactive **Keyboard Shortcuts &amp; NLE Importer** sheet anytime via the top **`Shortcuts`** button, **`Search FX → Keyboard Shortcuts…`** (`⌥⌘K` on Mac / `Ctrl+Alt+K` on Windows), **`⌘/`**, or **`?`** to customize any key, switch between **Premiere Pro / DaVinci Resolve / Final Cut Pro / Search FX Classic** presets, or **1-click import your pre-existing custom `.kys` / `.txt` / `.commandset` NLE shortcuts**.

| macOS | Windows | Scope | Action |
|---|---|---|---|
| `⌥⌘K` *(or `⌘/` / `?`)* | `Ctrl+Alt+K` *(or `Ctrl+/`)* | Global | Open **Keyboard Shortcuts &amp; NLE Importer** sheet |
| `⌘F` *(or `/`)* | `Ctrl+F` *(or `/`)* | Global | Find / Focus Sound &amp; Music Search |
| `⌘1` / `⌘2` / `⌘3` | `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Global | Switch to **SFX Library** / **Music Library** / **SearchFX Studio** |
| `⌘B` / `⌥⌘M` | `Ctrl+B` / `Ctrl+Alt+M` | Global | Toggle Left Sidebar / Floating **NLE Companion Mini-Dock** |
| `⌘R` / `⇧⌘R` | `Ctrl+R` / `Ctrl+Shift+R` | Global | **Refresh Workspace &amp; Studio** / Hard Reload Window |
| `Space` | `Space` | Library &amp; Studio | **Play / Stop** audition or synced 7-track video mix |
| `J` / `K` / `L` | `J` / `K` / `L` | Library &amp; Studio | **Shuttle Back / Stop / Forward** (`L` ramps `1× → 1.5× → 2× → 3×`) |
| `↑` / `↓` | `↑` / `↓` | Library &amp; Studio | Previous / Next search result *(Library)* or Timeline Edit/Cue *(Studio)* |
| `←` / `→` *(+ `⇧`)* | `←` / `→` *(+ `Shift`)* | Library &amp; Studio | Scrub waveform *(Library)* or Step **`1` Frame** / **`5` Frames** *(Studio)* |
| `I` / `O` / `⌥X` | `I` / `O` / `Alt+X` | Library | **Mark Sub-Clip In** / **Out** / **Clear In &amp; Out** *(or double-click waveform)* |
| `⇧I` / `⇧O` / `⌘L` | `Shift+I` / `Shift+O` / `Ctrl+L` | Library | **Go to In** / **Go to Out** / **Toggle Loop Playback** |
| `.` / `,` | `.` / `,` | Library | **Overwrite / Send to Premiere or Resolve** / **Insert onto Studio Timeline** |
| `[` / `]` | `[` / `]` | Library / Studio | Varispeed **Pitch `-1 / +1 st`** *(Library)* · **Clip Volume `-1 / +1 dB`** *(Studio)* |
| `P` / `V` / `S` | `P` / `V` / `S` | Library | **Star for Pulls** / **View Starred Pulls** / **Find Similar Sounds** |
| `F` / `Enter` / `M` / `H` | `F` / `Enter` / `M` / `H` | Library | **Copy WAV File** / **Reveal in Finder or Explorer** / **Mute** / **Clear Filters** |
| `⌘K` / `Delete` / `⇧⌘/` | `Ctrl+K` / `Backspace` / `Ctrl+Shift+/` | Studio | **Add Edit (Razor Split)** at playhead / **Delete Clip** / **Duplicate Clip** |
| `⇧⌘E` | `Ctrl+Shift+E` | Studio | **Enable / Mute** selected timeline clip |
| `M` / `⇧M` | `M` / `Shift+M` | Studio | **Add SMPTE Marker** at playhead / **Go to Next Marker** |
| `=` / `-` / `\` / `` ` `` | `=` / `-` / `\` / `` ` `` | Studio | **Zoom In** / **Zoom Out** / **Zoom to Sequence (Fit)** / **Maximize Monitor** |
| `⌘I` | `Ctrl+I` | Studio | **Import Video Cut or Voice-Over Audio** |
| `⇧5` / `⇧6` | `Shift+5` / `Shift+6` | Studio | Toggle **Effect Controls (8-Module FX Inspector)** / **Audio Track Mixer (6-Bus)** |
| `⌥⌘C` / `⌥⌘V` | `Ctrl+Alt+C` / `Ctrl+Alt+V` | Studio | **Copy FX Attributes** / **Paste FX Attributes** onto selected or marked clips |
| `N` / `⇧N` / `E` / `F` / `Enter` | `N` / `Shift+N` / `E` / `F` / `Enter` | Studio | **Next / Prev AI Sound Alt** / **Describe Replacement** / **Flag Pin** / **Approve &amp; Next** |
| `⌘Z` / `⇧⌘Z` | `Ctrl+Z` / `Ctrl+Shift+Z` *(or `Ctrl+Y`)* | Studio | 30-step **Undo** / **Redo** across all timeline, FX &amp; cue edits |

---

## AI Agentic Workflow & Built-In MCP Server (`NEW in v2.3.1`)

Search FX is engineered from the ground up for **AI filmmaking swarms, Claude Code, Antigravity, Cursor, and automated post-production scripts**:

- **`~4 ms` Live-Daemon Fast Path (`0 MB` extra RAM):** When `Search FX.app` is open, CLI and MCP calls automatically route through its in-memory local engine via `runtime_server.json` instead of cold-loading ONNX models, falling back seamlessly to offline disk indexing when closed.
- **Token-Lean `--compact` / `--agent` Output (`~85%` fewer LLM tokens) + Exact `peak_offset_s` Hit Alignment:** Every compact search hit includes `peak_offset_s` (the exact second where the audio waveform transient peaks) so AI video editors align hits to frame cuts without extra `ffmpeg` probes.
- **1-Command FX Pull & Headless Studio Delivery (`pull`, `studio`, `schema`):**

```bash
# Self-describing ~350-token agent capability & state manifest
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx schema --compact

# Token-lean search & multi-layer sound search with exact transient `peak_offset_s`
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx search "slow wooden door creak, stone room" --top 5 --compact
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx layers "storm wind" "distant thunder" "rain on tin roof" --compact

# Stage a sound with sub-clip trim, pitch shift, or any 8-module Story FX preset (48 kHz 24-bit WAV, originals untouched)
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx pull "heavy iron blade clash" --dest ./Episode04/SFX --preset temple_echo --out Shot04_Clash --compact

# Headless Studio spotting, cue inspection, FX sculpting & -16.0 LUFS / Premiere / Resolve final delivery
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx studio cues --compact
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx studio spot ./Episode04_Cut.mp4 --density balanced --compact
"/Applications/Search FX.app/Contents/MacOS/Search FX" --sfx-run sfx studio deliver --format all --target neomyth_ott --out-dir ./Episode04/Exports --compact
```

- **Built-In Zero-Dependency STDIO MCP Server (`sfx_schema`, `sfx_search`, `sfx_pull_fx`, `sfx_studio_cues`, `sfx_studio_deliver`):**

```json
{
  "mcpServers": {
    "search-fx": {
      "command": "/Applications/Search FX.app/Contents/MacOS/Search FX",
      "args": ["--sfx-run", "mcp"]
    }
  }
}
```

---

## Building & Testing From Source

Search FX uses one shared Python engine (`engine/`), a zero-build single-file UI (`engine/ui/index.html`), and a lightweight native C launcher (`app/launcher/launcher.c`) that embeds standalone CPython 3.12 + PyObjC WebKit.

```bash
# 1. Run all 17 automated test suites (every suite must end with ALL PASS)
pip3 install numpy onnxruntime tokenizers soundfile
for t in tests/test_*.py; do python3 "$t" || break; done

# 2. Run from source (macOS or Windows)
SFX_APP=1 python3 app/main.py --browser

# 3. Build Search FX.app + DMG on macOS (requires free Xcode Command Line Tools)
bash tools/build_mac.sh          # Apple Silicon -> build/out/Search FX 2.6.0 (Apple Silicon).dmg
bash tools/build_mac.sh x86_64   # Intel         -> build/out/Search FX 2.6.0 (Intel).dmg

# 4. Cross-build Search FX for Windows 10/11 (x86_64) from macOS or Linux ($0 free ziglang cross-compiler)
bash tools/build_win.sh          # Windows x64   -> build/out/Search-FX-2.6.0-Windows-x64.zip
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
- **Optional On-Demand Offline AI Packs (Not Bundled in Repo or Installer):**
  - **AI Sound Conductor (`Apache-2.0`):** [`onnx-community/Qwen3-1.7B-ONNX`](https://huggingface.co/onnx-community/Qwen3-1.7B-ONNX) (INT4 ONNX conversion of [`Qwen/Qwen3-1.7B`](https://huggingface.co/Qwen/Qwen3-1.7B), ~1.4 GB) is licensed under **Apache-2.0**.
  - **Clean &amp; Split Audio Pack (`MIT` / `Apache-2.0`):** `HTDemucs` ONNX (**MIT**), `DeepFilterNet3` ONNX (**MIT / Apache-2.0**), and `MDX-Net Reverb` ONNX (**MIT**, ~241 MB combined).
  - **Offline AI SFX Creator (`Stability AI Community License` + `Gemma Terms`):** [`phanlipo/stable-audio-3-small-sfx-onnx`](https://huggingface.co/phanlipo/stable-audio-3-small-sfx-onnx) (~683 MB, free commercial use under USD \$1M annual revenue).
