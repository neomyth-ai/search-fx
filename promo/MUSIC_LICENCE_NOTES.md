# Music & Sound Effects Licence Notes — Search FX Launch Film (`v1.1.0` · `43.5s` Edition)

## 1. Musical Score (`107.0 BPM` Custom `43.500s` 6-Act Commercial Cut)
- **Source Track:** Royalty-free studio background music library track (`7.AfectedTvShow.mp3`, `107.0 BPM`, stereo, from `100_free_royalty_background_music_tracks`) sculpted in `promo/build_audio.py` into a harmonically phase-locked **`43.500s`** 6-act commercial arc using `22 ms` pre-downbeat equal-power (`sin²/cos²`) crossfades so downbeat kicks never double or click:
  1. **Act 1 (`0.000s – 4.385s`):** Atmospheric Hook / Intro (*What Search FX Is*)
  2. **Act 2 (`4.385s – 13.365s`):** Drop 1 Groove + Pre-Chorus Breath-Silence Coil (*Why Filmmakers Need It*)
  3. **Act 3 (`13.365s – 22.345s`):** Big Anthemic Chorus Drop (*How to Use It: Describe by Ear & Waveform Audition*)
  4. **Act 4 (`22.345s – 29.085s`):** Whisper-Quiet Breakdown & Sweeping Riser (*SFX ↔ Music Mode, Filters & More Like This*)
  5. **Act 5 (`29.085s – 38.045s`):** Final Climax Drop (*Starred Pulls `★`, One-Click Folder Copy & Native Drag-to-Timeline*)
  6. **Act 6 (`38.045s – 43.500s`):** End Slate, `40.215s` Hard-Stop Downbeat Button Hit & Natural Reverb Tail
- **Repository Hygiene:** Raw music & SFX stem binaries in `promo/sfx_used/` and `promo/*.wav` are gitignored so licensed raw audio stems are never distributed separately in the public MIT repository.

## 2. Tactile UI, Audition & Motion Foley (Curated via NeoMyth.ai **Search FX 1.1** LAION-CLAP Engine)
Queried directly via `Search FX --sfx-run sfx layers`:
- **Glitchedtones · User Interface (Sonniss GDC 2018):** `User Interface Click Button 25.wav` — primary cursor & transport clicks
- **Rogue Waves · Kawaii UI (Sonniss GDC 2024):** `TOONPop_Syringe Pop 4_RogueWaves_KawaiiUI.wav` — result card & `★` star pops
- **Shapeforms Audio · Future UI (Sonniss GDC 2021–2023):** `FUI Ease Into Position.wav` — crisp badge & cryptic-card ticks
- **SoundBits · Electric Typewriters (Sonniss GDC 2017) & Wav Junction · Office (Sonniss GDC 2020):** `R300_Keyboard_Space-Bar_07.wav` & `0024_Typing_Keyboard_Variation.wav` — search query keystroke burst
- **Rogue Waves · Creaking Door (Sonniss GDC 2024):** `DOORCreak_Wooden Door, Opening and Closing 09_RogueWaves_CreakingDoor.wav` — live on-screen waveform audition demonstration in Act 3
- **SmartSoundFX · Impacts, Hits & Whooshes (Sonniss GDC 2020):** `WHOOSH AIR Steady Smooth_02.wav` — act transitions & drag-to-timeline sweep
- **344 Audio · Organic User Interface (Sonniss GDC 2021–2023):** `UIMisc_User Interface Vocalisation, Robotic, Futuristic_16.wav` — CLAP listening scan & NLE timeline drop confirmation chime
- **Audio Arcade & Cinematic Studio Packs:** `21 Paper` card slap, `14 Risers` breakdown tension sweep, `Cinematic Sub Drop - 02` drop & `40.215s` button impact

## 3. Broadcast Loudness Mastering Spec (`neomyth-house-rules` §2 & §16)
- **Sample Rate / Bit Depth:** `48,000 Hz`, `24-bit Stereo` (`pcm_s24le` master WAV; `256 kbps` AAC-LC in final MP4)
- **Target Loudness:** **`-16.0 LUFS` integrated** / **`≤ -1.0 dBTP` true peak** (`alimiter=limit=-1.2dB:level=false`)
