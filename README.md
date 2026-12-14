<div align="center">
  <img src="docs/assets/app-icon.png" width="118" alt="Search FX App Icon" />
  <h1>Search FX</h1>
  <p><strong>Find any sound effect or music cue by how it actually sounds — 100% locally on your Mac. Created by <a href="https://github.com/neomyth-ai">NeoMyth.ai</a>.</strong></p>

  <p>
    <a href="https://github.com/neomyth-ai/search-fx/releases/download/v1.1.0/Search-FX-1.1.0-Apple-Silicon.dmg">
      <img src="https://img.shields.io/badge/Download%20v1.1.0-macOS%20Apple%20Silicon%20DMG-FFD23F?style=for-the-badge&logo=apple&logoColor=111111&labelColor=111111" alt="Download Search FX v1.1.0 DMG" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/tag/v1.1.0">
      <img src="https://img.shields.io/badge/Release-v1.1.0%20Latest-3B7BFF?style=for-the-badge&logo=github&logoColor=white" alt="GitHub Release v1.1.0" />
    </a>
    <a href="https://github.com/neomyth-ai/search-fx/releases/latest/download/Search_FX_Launch_Film_1080p.mp4">
      <img src="https://img.shields.io/badge/%E2%96%B6%20Watch%20Launch%20Film-1080p%20HD%20With%20Sound-0284C7?style=for-the-badge" alt="Watch 1080p HD Launch Film With Sound" />
    </a>
    <img src="https://img.shields.io/badge/macOS-13.0%2B%20(Apple%20Silicon%20%2B%20Intel)-111111?style=for-the-badge" alt="macOS 13+" />
    <img src="https://img.shields.io/badge/AI%20Engine-100%25%20Local%20ONNX%20CLAP-22C07A?style=for-the-badge" alt="100% Local ONNX CLAP" />
    <img src="https://img.shields.io/badge/License-MIT-F2483B?style=for-the-badge" alt="MIT License" />
  </p>
</div>

<p align="center">
  <a href="https://github.com/neomyth-ai/search-fx/releases/latest/download/Search_FX_Launch_Film_1080p.mp4" title="Click to watch the full 43.5s 1080p HD Launch Film with beat-locked score, live door-creak audition &amp; tactile UI sound">
    <img src="docs/assets/search-fx-launch-preview.gif" width="100%" alt="Search FX v1.1.0 Launch Film Preview — Click for 1080p HD Video with Sound" />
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

- **Cryptic filenames stop hiding great sounds:** Sound packs bury thousands of recordings behind vendor codes. Search FX listens to every file once on your Mac (moving its listening windows onto the actual sound when a long take starts in silence) and tags what it hears by ear.
- **100% Read-Only Safe — never touches your audio:** Search FX never moves, renames, converts, or modifies your sound files. It stores a compact hidden `.searchfx` index alongside the folder (or in `Application Support` if a drive is read-only), so plugging that drive into another Mac makes it searchable right away without listening twice.
- **Names in minutes, listening in background chunks:** Adding a 15,000-sound drive makes every filename searchable within minutes, then fills in audio listening in 10-minute background chunks while rotating fairly across drives and noticing unplugged drives within 5 seconds.
- **Built for real NLE timelines (`v1.1.0` Filmmaker Cut):**
  - **160-Bar Waveform Scrubber:** See every hit, gap, and decay tail in the docked player before you drop a clip.
  - **Starred Pulls (`★`) & One-Click Folder Copy:** Shortlist sounds across SFX and Music with `★` (or `p`), then click **Copy to folder…** to copy clean duplicates straight into your scene or episode `SFX/` folder.
  - **Native macOS Drag-to-Timeline (`⤢ Drag`) & `Copy file` (`f`):** Drag any result straight from Search FX onto **Adobe Premiere Pro**, **DaVinci Resolve**, **Final Cut Pro**, or **Finder** (strictly copy-only at the macOS `AppKit` level so originals never move).
  - **SFX ↔ Music Switch & Acoustic Similarity:** Toggle between Sound Effects and Music (`t`), filter by duration, channels, shape, or folder, and hit **More like this** (`s`) to find acoustically similar recordings.
- **Zero cloud, zero accounts, zero subscriptions:** Runs completely offline after a one-time ~785 MB model download (or pick an existing model folder via **Use a model folder…**).

---

## How To Use It

1. **Install:** Open `Search-FX-1.1.0-Apple-Silicon.dmg` and drag **Search FX** to **Applications**.
   - *First open on macOS:* Because Search FX is free and ad-hoc signed rather than sold through the App Store, macOS may show *"Not Opened"* on first launch. Open **System Settings → Privacy & Security** and click **Open Anyway** once.
   - *Using a third-party DMG helper (such as Vorssaint)?* If a helper intercepts dragging with *"Could not install"*, select **Search FX** in the mounted DMG, press `⌘C`, open **Applications** (`⌘⇧A` in Finder), and press `⌘V`.
2. **Add your sound folders:** Click **Choose a folder…** (or **+ Add folder** in the Library panel) and pick your SFX or Music folders on your Mac or external drives.
3. **Turn on audio listening (once):** Click **Download** on the green banner to fetch the ~785 MB local CLAP model (resumable), **Copy it** if a Search FX drive is already connected, or **Use a model folder…** if a teammate shared the model folder with you.
4. **Search, audition & pull to your cut:** Type a natural description, arrow through results with **Auto-play** and the **waveform scrubber**, star your picks (`p`), and either **⤢ Drag** straight into Premiere / Resolve or click **Copy to folder…**.

### Keyboard Shortcuts

| Key | Action |
|---|---|
| `↑` / `↓` | Move through results (auto-plays as you browse) |
| `Space` | Play / Pause |
| `←` / `→` | Scrub back / forward (`Shift` for larger jumps) |
| `r` / `l` / `m` | Restart from start / Loop toggle / Mute |
| `p` / `v` | Star or unstar sound for Pulls / View all Starred Pulls |
| `f` / `c` | Copy audio file (for `⌘V` into Premiere/Finder) / Copy file path |
| `Enter` | Reveal file in Finder |
| `s` | Find acoustically similar sounds (*More like this*) |
| `t` | Switch between **SFX** and **Music** |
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
# 1. Run all 6 automated test suites (every suite must end with ALL PASS)
pip3 install numpy onnxruntime tokenizers soundfile
for t in tests/test_*.py; do python3 "$t" || break; done

# 2. Run from source
SFX_APP=1 python3 app/main.py --browser

# 3. Build Search FX.app + DMG on macOS (requires free Xcode Command Line Tools)
bash tools/build_mac.sh          # Apple Silicon -> build/out/Search FX 1.1.0 (Apple Silicon).dmg
bash tools/build_mac.sh x86_64   # Intel         -> build/out/Search FX 1.1.0 (Intel).dmg
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how indexing, fingerprinting, and chunked CLAP listening work, and [docs/RELEASING.md](docs/RELEASING.md) for packaging details.

---

## License

MIT License · Copyright © 2026 [NeoMyth.ai](https://github.com/neomyth-ai). Third-party open-source notices are listed in [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).
