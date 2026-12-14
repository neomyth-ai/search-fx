# How Search FX works

## Processes
```
Search FX.app/Contents/MacOS/Search FX   (launcher.c)
  └─ loads Resources/python (CPython 3.12) into the same process, runs Resources/app/main.py
       ├─ server.py on 127.0.0.1:<free port>  (a thread): UI, JSON API, watcher, update queue
       ├─ pywebview window (WKWebView) on that URL; falls back to the default browser
       └─ updates run as child processes: "Search FX" --sfx-run build_index.py sync ...
          (the same executable acting as Python), kept awake with caffeinate -i -w <pid>
```
`main.py` sets `SFX_APP=1` and the data, log and cache folders (env `SFX_DATA`, `SFX_LOGS`, `SFX_CACHE`
override them). The drive edition runs `server.py` directly from `_SFX Search/engine` with one library.

## Locations (app mode)
`settings.json` keeps a list of locations: `{id, path, name, enabled, index, index_how}`.
- **Where an index goes** (`appdata.choose_index`). If a drive edition's `_SFX Search/index` sits in the
  folder or beside it, and at least half of a sample of its files exist on disk, the app reuses it
  (`legacy`). Otherwise it goes in `<folder>/.searchfx` when the folder is writable (`drive`), or in
  `Application Support/Search FX/indexes/<id>` (`local`).
- **Refused folders.** A folder inside another location, or holding one, is refused. So are whole disks,
  `/Volumes` and the home folder.
- **Removing** a location keeps its index, so adding it back reads nothing again. **Locate** points a moved
  folder at its old index.
- **Offline.** A location whose folder is missing (drive unplugged) drops out of the search. The watcher
  checks every 5 s and reloads when the set of online locations changes.

## The index (one per location)
`index/base/` holds:
- `files.jsonl`: one record per sound (path, name, folder, duration, format, words...)
- `audio.npy` and `text.npy`: CLAP embeddings, with their `*_keys.json`
- `meta.json` and `state.json`

`hosts/<host>/notes.jsonl` holds each Mac's tags and music/SFX choices. `sync.lock` lets only one Mac
update at a time. `reports/` holds the library check (HTML).

In app mode, records get `rel = "<location name>/<path in folder>"`. `lrel` and `loc` keep the on-disk path
and the location. Notes on disk use the unprefixed path, so drive edition and app share them.

## The indexer (`build_index.py`)
`sync` brings an index in line with its folder in three stages:
- **scan**: new, changed, moved and deleted files
- **audio**: listening, meaning CLAP audio embeddings, silence detection and listen windows
- **finalize**: publish a new base

A run has a time budget. Exit codes: 0 done, 3 out of time (run again), 4 files still moving, 5 another
Mac is updating, 6 folder missing. When listening runs out of time, the run finalizes what it has before
exiting with 3, so every chunk is searchable.

**First run of a new location** (server `run_queue`). A `sync --no-listen` pass makes every name searchable
within minutes. Listening then runs in chunks (`SFX_LISTEN_CHUNK`, 600 s by default). After each chunk the
location goes to the back of the queue, so other locations get a turn.

## Listening model
CLAP (`Xenova/larger_clap_general`, ONNX). It goes in `Application Support/Search FX/models/clap`. On first
run, the app offers to copy it from a drive edition's `_SFX Search/models/clap`, or to download it from
Hugging Face with resume (`SFX_MODEL_URL` overrides the source). `calibration.json` and `silence.npy` are
written beside it. Both writes tolerate a read-only model folder. Without the model, search falls back to
names and words.

## API (server.py)
- **GET:** `/`, `/api/status`, `/api/search`, `/api/similar`, `/api/facets?loc=`, `/api/locations`,
  `/audio`, `/preview`, `/report?loc=`, `/fonts/*`
- **POST:** `/api/locations`, `/api/model`, `/api/sync`, `/api/tag`, `/api/kind`, `/api/reveal`, `/api/open`,
  `/api/check`, `/api/auto`
- **Drive edition only:** `/api/library`, `/api/restart`

Every request must carry `Host: 127.0.0.1` or `Host: localhost`. In app mode every POST also needs `X-SFX: 1`.
That stops web pages from driving the engine, including through DNS rebinding.

## Env switches (mostly for tests)
| Variable | What it sets |
|---|---|
| `SFX_APP` | app mode |
| `SFX_DATA`, `SFX_LOGS`, `SFX_CACHE` | data, log and cache folders |
| `SFX_PORT` | the server's port |
| `SFX_CHECK_EVERY`, `SFX_FIRST_GAP` | watcher timing |
| `SFX_LISTEN_CHUNK` | length of one listening chunk |
| `SFX_MODELS`, `SFX_MODEL_URL` | model folder, model download source |
| `SFX_LIBRARY`, `SFX_INDEX`, `SFX_REPORTS` | what one indexer run works on |
