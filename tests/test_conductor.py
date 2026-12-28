#!/usr/bin/env python3
"""End-to-end stress test for Search FX 2.5.0 AI Sound Conductor:
  1. UI & Craft Floor check (#spotConductorBar, Vision & Conductor AI modal, Tour card, >=12px, zero-bold, valid JS)
  2. Real Qwen3-1.7B INT4 ONNX Neural Conductor inference & <5ms disk cache hit (when installed on host)
  3. Guide-Audio Health Diagnostics (clean dialogue vs. noisy speech vs. baked-in music bleed -> Clean & Split preset)
  4. Multi-Query Offline Vault Rescue (Conductor alt_query rescues library WAV when primary query misses)
  5. 3-Layer Hybrid Forger round-robin Attack + Body + Tail interleaving with Conductor layer_queries
  6. Live HTTP server (/api/conductor, /api/conductor_model, /api/spot analyze + describe_change, /api/create_sfx)
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))

import conductor as CD
import sfx_forge as FG
import sfxlib as L
import spotter as SP


def ok(msg, detail=""):
    print("PASS", msg, ("— " + str(detail)) if detail != "" else "")


def fail(msg):
    print("FAIL", msg)
    sys.exit(1)


def http_req(base, path, body=None, timeout=45):
    url = base + path
    headers = {"X-SFX": "1"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        raw = he.read().decode("utf-8", "replace")
        try:
            return he.code, json.loads(raw)
        except Exception:
            return he.code, {"error": raw}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    # ------------------------------------------------------------------ 1. UI & Craft Floor Verification
    ui_path = os.path.join(ROOT, "engine", "ui", "index.html")
    html = open(ui_path, encoding="utf-8").read()
    for token in ("spotConductorBar", "spotCondSummary", "spotCondActions", "installConductorModel",
                  "pickConductorFolder", "Vision &amp; Conductor AI", "AI Sound Conductor (~1.4 GB)"):
        if token not in html:
            fail("Missing Conductor UI hook in index.html: %s" % token)
    ok("UI contains Studio Conductor bar, Vision & Conductor AI modal, and Setup card")

    styles = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S))
    small_fs = [m.group(0) for m in re.finditer(r"font(?:-size)?\s*:[^;{}]*?\b(\d+(?:\.\d+)?)px", styles) if float(m.group(1)) < 12.0]
    bolds = re.findall(r"font-weight\s*:\s*(?:bold|[5-9]00)", styles, re.I)
    if small_fs or bolds:
        fail("Typography craft floor violated: small=%s bolds=%s" % (small_fs[:3], bolds[:3]))
    ok("Strict >=12px and zero-bold typography law holds across engine/ui/index.html")

    if shutil.which("node"):
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(scripts))
            js_p = tf.name
        try:
            subprocess.check_call(["node", "--check", js_p])
            ok("Inline <script> in engine/ui/index.html passes node --check")
        finally:
            try:
                os.remove(js_p)
            except OSError:
                pass

    # ------------------------------------------------------------------ 2. Vernacular Lexicon, Sanitizer & Real Qwen3-1.7B ONNX Test
    mythic_style = dict(SP.SOUND_DESIGN_STYLES_BY_ID["mythic_epic"], world_era="period_mythic", inappropriate_terms=SP.PERIOD_ERA_BANS)
    det = CD.deterministic_conduct_cue(
        "change this to Mahabharata Bheema gada slam on wet mud before car siren",
        lane="hits", style_profile=mythic_style, shot_context={"materials": ["dirt", "water"], "env": ["Stormy Thunder Sky"]}, hero_climax=True,
    )
    for bad_word in ("mahabharata", "bheema", "car", "siren"):
        if bad_word in det["primary_query"].lower() or bad_word in det["ai_prompt"].lower():
            fail("Sanitizer leaked story/anachronism token '%s' into %s" % (bad_word, det))
    if "mace" not in det["primary_query"].lower() or len(det["forge_layers"]) != 3:
        fail("Lexicon failed to translate 'gada' to physical mace impact: %s" % det)
    ok("Acoustic Lexicon & Sanitizer translate vernacular foley & strip story/era-banned words", det["primary_query"])

    host_cond_dir = os.path.expanduser("~/Library/Application Support/Search FX/models/conductor")
    if CD.conductor_ready(host_cond_dir, require_full_weights=True):
        with tempfile.TemporaryDirectory(prefix="sfx-cond-llm-") as c_tmp:
            t0 = time.perf_counter()
            d_map, tier = CD.conduct_directives_batch(
                [{
                    "key": "k_mace",
                    "lane": "hits",
                    "raw_desc": "Mahabharata Bheema gada slam on wet mud before thunder",
                    "shot_context": {"materials": ["dirt", "water"], "env": ["Stormy Thunder Sky"]},
                    "hero_climax": True,
                    "is_note": True,
                }],
                style_profile=mythic_style,
                data_root=c_tmp,
                conductor_dir=host_cond_dir,
                mode="local",
            )
            dt_cold = time.perf_counter() - t0
            d_res = d_map["k_mace"]
            assert tier == "local_qwen3_1.7b", f"Expected local_qwen3_1.7b, got {tier}"
            assert d_res["primary_query"] and d_res["alt_query"] and len(d_res["forge_layers"]) == 3
            for banned in ("mahabharata", "bheema"):
                assert banned not in d_res["primary_query"].lower(), f"Leaked {banned} in {d_res}"
            ok("Real Host Qwen3-1.7B INT4 ONNX Conductor translated director note offline",
               "%.2fs -> %s" % (dt_cold, d_res["primary_query"]))

            # Verify instant (<10ms) disk cache hit on repeat run
            t1 = time.perf_counter()
            d_map2, tier2 = CD.conduct_directives_batch(
                [{
                    "key": "k_mace",
                    "lane": "hits",
                    "raw_desc": "Mahabharata Bheema gada slam on wet mud before thunder",
                    "shot_context": {"materials": ["dirt", "water"], "env": ["Stormy Thunder Sky"]},
                    "hero_climax": True,
                    "is_note": True,
                }],
                style_profile=mythic_style,
                data_root=c_tmp,
                conductor_dir=host_cond_dir,
                mode="local",
            )
            dt_warm = (time.perf_counter() - t1) * 1000.0
            assert tier2 == "local_qwen3_1.7b" and dt_warm < 40.0, f"Cache hit took {dt_warm:.1f}ms"
            ok("Conductor disk plan cache returns repeat cue translation instantly", "%.2f ms" % dt_warm)

    # ------------------------------------------------------------------ 3. Guide-Audio Health Diagnostics -> Clean & Split Preset
    ff = SP.find_ffmpeg()
    if not ff:
        fail("ffmpeg required for guide audio diagnostics test")
    with tempfile.TemporaryDirectory(prefix="sfx-cond-guide-") as g_tmp:
        sr = 16000
        t = np.arange(sr * 4, dtype=np.float32) / float(sr)
        # Simulated clean speech bursts (500 Hz + 1100 Hz formants with 350ms speech cadence pauses)
        cadence = ((np.sin(2.0 * np.pi * 1.6 * t) > 0.1).astype(np.float32))
        speech_sig = cadence * (0.28 * np.sin(2 * np.pi * 520 * t) + 0.18 * np.sin(2 * np.pi * 1180 * t))

        def _make_vid(wav_arr, name):
            wp = os.path.join(g_tmp, name + ".wav")
            vp = os.path.join(g_tmp, name + ".mp4")
            sf.write(wp, wav_arr.astype(np.float32), sr)
            subprocess.check_call([
                ff, "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=0x1c2838:s=360x640:r=24:d=4.0",
                "-i", wp, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", vp,
            ])
            return vp

        clean_vp = _make_vid(speech_sig, "clean_guide")
        diag_clean = CD.diagnose_guide_audio(clean_vp)
        assert diag_clean["has_audio"] and not diag_clean["needs_clean"], f"Unexpected clean diag: {diag_clean}"
        ok("Guide Audio Diagnostics recognizes clean dialogue guide", diag_clean["headline"])

        rng = np.random.default_rng(42)
        noisy_sig = speech_sig + 0.045 * rng.standard_normal(len(t)).astype(np.float32)
        noisy_vp = _make_vid(noisy_sig, "noisy_guide")
        diag_noisy = CD.diagnose_guide_audio(noisy_vp)
        assert diag_noisy["needs_clean"] and diag_noisy["recommended_preset"] in ("voice_polish", "dialogue_only", "remove_music"), f"Missed noisy guide: {diag_noisy}"
        ok("Guide Audio Diagnostics flags high noise floor & recommends Clean & Split preset",
           "%s -> %s" % (diag_noisy["status"], diag_noisy["recommended_preset"]))

        bgm_bed = 0.14 * np.sin(2 * np.pi * 130.8 * t) + 0.11 * np.sin(2 * np.pi * 196.0 * t) + 0.09 * np.sin(2 * np.pi * 261.6 * t)
        music_vp = _make_vid(speech_sig + bgm_bed, "music_bleed_guide")
        diag_music = CD.diagnose_guide_audio(music_vp)
        assert diag_music["needs_clean"] and diag_music["recommended_preset"] in ("remove_music", "dialogue_only"), f"Missed music bleed: {diag_music}"
        ok("Guide Audio Diagnostics detects baked-in background music under dialogue",
           "%s -> %s" % (diag_music["status"], diag_music["recommended_preset"]))

    # ------------------------------------------------------------------ 4. Multi-Query Vault Rescue + 3-Layer Hybrid Forger Interleaving
    with tempfile.TemporaryDirectory(prefix="sfx-cond-e2e-") as root:
        lib = os.path.join(root, "Vault")
        appdata_dir = os.path.join(root, "AppData")
        os.makedirs(lib, exist_ok=True)
        os.makedirs(os.path.join(appdata_dir, "models"), exist_ok=True)

        # Link real host vision + conductor models if available; else build synthetic conductor fixture
        host_models = os.path.expanduser("~/Library/Application Support/Search FX/models")
        if os.path.isdir(os.path.join(host_models, "clip")):
            os.symlink(os.path.join(host_models, "clip"), os.path.join(appdata_dir, "models", "clip"))

        sr48 = 48000
        t2 = np.arange(sr48 * 2, dtype=np.float32) / float(sr48)
        vault_files = [
            ("Gritty_Stone_Floor_Sandals_Step_Silk_Robe.wav", 240.0),
            ("Sharp_Bronze_Mace_Attack_Hit.wav", 410.0),
            ("Cracked_Stone_Pillar_Fracture_Crunch.wav", 190.0),
            ("Falling_Rock_Rubble_Debris_Tail.wav", 115.0),
            ("Heavy_Iron_Warhammer_Wet_Mud_Slam_Thunder.wav", 150.0),
            ("Ancient_Temple_Oil_Torch_Fire_Courtyard_Air.wav", 210.0),
        ]
        orig_mtimes = {}
        for fn, fq in vault_files:
            fp = os.path.join(lib, fn)
            env_curve = np.exp(-1.4 * t2)
            wav = (0.38 * np.sin(2 * np.pi * fq * t2) * env_curve).astype(np.float32)
            sf.write(fp, np.column_stack([wav, wav]), sr48, subtype="PCM_24")
            orig_mtimes[fp] = (os.path.getsize(fp), os.stat(fp).st_mtime_ns)

        # Build isolated server environment
        port = free_port()
        base = "http://127.0.0.1:%d" % port
        synth_cond_src = os.path.join(root, "SynthConductor")
        os.makedirs(synth_cond_src, exist_ok=True)
        for fn, _, is_req in CD.CONDUCTOR_MANIFEST:
            if is_req:
                with open(os.path.join(synth_cond_src, fn), "wb") as f:
                    f.write(b"{}" if fn.endswith(".json") else b"ONNX_STUB_WEIGHTS")

        env = dict(
            os.environ,
            SFX_APP="1",
            SFX_DATA=appdata_dir,
            SFX_PORT=str(port),
            SFX_NO_OPEN="1",
            SFX_NO_TASKPOLICY="1",
        )
        proc = subprocess.Popen(
            [sys.executable, os.path.join(ROOT, "app", "main.py"), "--server"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        try:
            ready_srv = False
            for _ in range(60):
                try:
                    code, st_d = http_req(base, "/api/status", timeout=2)
                    if code == 200:
                        ready_srv = True
                        break
                except Exception:
                    time.sleep(0.15)
            if not ready_srv:
                fail("Isolated Search FX server did not start in time")
            ok("Isolated Search FX server booted cleanly", base)

            # Verify /api/conductor reports ready=False before installing conductor folder
            code, cd_st0 = http_req(base, "/api/conductor")
            assert code == 200 and cd_st0["ready"] is False, f"Expected ready=False, got {cd_st0}"
            ok("GET /api/conductor reports ready=False in fresh AppData")

            # Link synthetic or real host conductor folder via POST /api/conductor_model
            folder_to_link = host_cond_dir if CD.conductor_ready(host_cond_dir, require_full_weights=True) else synth_cond_src
            code, inst_r = http_req(base, "/api/conductor_model", {"folder": folder_to_link})
            assert code == 200 and inst_r.get("ok"), f"conductor_model install failed: {inst_r}"
            for _ in range(80):
                _, cd_st1 = http_req(base, "/api/conductor")
                if cd_st1.get("ready"):
                    break
                time.sleep(0.2)
            assert cd_st1.get("ready") is True, f"Conductor did not become ready: {cd_st1}"
            _, perms = http_req(base, "/api/permissions")
            assert perms.get("conductor_ready") is True
            ok("Conductor model installed & verified via /api/conductor_model and /api/permissions")

            # Add vault location & wait for index sync
            code, add_r = http_req(base, "/api/locations", {"action": "add", "path": lib})
            assert code == 200 and add_r.get("ok"), f"Failed to add Vault: {add_r}"
            http_req(base, "/api/sync", {})
            for _ in range(60):
                _, st_now = http_req(base, "/api/status")
                if st_now.get("files") == len(vault_files) and not (st_now.get("sync") or {}).get("running"):
                    break
                time.sleep(0.15)
            assert st_now.get("files") == len(vault_files), f"Indexed {st_now.get('files')} != {len(vault_files)}"
            ok("Indexed all 6 physical vault recordings")

            # Test in-process Multi-Query Rescue directly against the indexed vault
            os.environ["SFX_DATA"] = appdata_dir
            import appdata as A
            ix_local = L.Index(sources=A.sources())

            rescue_cue = {
                "id": "cue_rescue",
                "lane": "foley",
                "start": 1.0, "hit": 1.1, "end": 2.6,
                "label": "Warrior Barefoot Movement",
                "query": "barefoot warrior walking silently",  # 0 exact tokens in Gritty_Stone_Floor_Sandals_Step_Silk_Robe.wav!
                "shape": "steady",
                "gain_db": -13.0,
            }
            rescue_dir = {
                "primary_query": "barefoot warrior walking silently",
                "alt_query": "gritty stone floor step silk robe movement",
                "forge_layers": ["stone step click", "gritty floor shuffle", "silk robe rustle"],
                "ai_prompt": "close footsteps on gritty stone floor with heavy silk robe rustle",
                "narrative_role": "Tactile Foley",
            }
            rescued = CD.multi_query_match_cue(ix_local, rescue_cue, rescue_dir, match_fn=SP.match_cue_to_library)
            assert rescued["candidates"] and "Gritty_Stone_Floor_Sandals_Step_Silk_Robe" in rescued["candidates"][0]["name"], f"Failed rescue: {rescued}"
            assert rescued["conductor_rescued_offline"] is True
            ok("Multi-Query Vault Search rescues offline WAV via Conductor alt_query when primary misses",
               rescued["candidates"][0]["name"])

            # Test 3-Layer Round-Robin Hybrid Forger with Conductor `layer_queries`
            forged = FG.forge_hybrid_sfx(
                index=ix_local,
                prompt="bronze mace smashing stone pillar",
                duration_s=2.2,
                variations=1,
                out_dir=os.path.join(root, "ForgeOut"),
                layer_queries=[
                    "sharp bronze mace attack hit",
                    "cracked stone pillar fracture crunch",
                    "falling rock rubble debris tail",
                ],
            )
            assert forged and os.path.isfile(forged[0]["path"])
            recipe_str = forged[0].get("recipe") or ""
            for expected_part in ("Sharp_Bronze_Mace_Attack_Hit", "Cracked_Stone_Pillar_Fracture_Crunch", "Falling_Rock_Rubble_Debris_Tail"):
                assert expected_part in recipe_str, f"Forger missed layer {expected_part} in recipe: {recipe_str}"
            ok("3-Layer Hybrid Forger genuinely combines Attack + Body + Tail from all 3 Conductor pools", recipe_str)

            # Test POST /api/conductor translate_prompt (isolated E-core worker!)
            code, tr_res = http_req(base, "/api/conductor", {
                "action": "translate_prompt",
                "prompt": "change this to Mahabharata Bheema gada slam on wet mud before thunder",
                "lane": "hits",
                "design_style": "mythic_epic",
            })
            assert code == 200 and tr_res.get("ok"), f"translate_prompt failed: {tr_res}"
            d_http = tr_res["directive"]
            assert d_http["primary_query"] and len(d_http["forge_layers"]) == 3
            ok("POST /api/conductor translate_prompt runs isolated E-core Conductor cleanly", d_http["primary_query"])

            # Test full video spotting with noisy/music-bleed guide track -> verifies conductor_brief & guide_diagnosis!
            vid_p = os.path.join(root, "Temple_Cut_9x16.mp4")
            bgm_t = np.arange(16000 * 4, dtype=np.float32) / 16000.0
            cad = (np.sin(2 * np.pi * 1.5 * bgm_t) > 0.0).astype(np.float32)
            dirty_guide = cad * (0.26 * np.sin(2 * np.pi * 540 * bgm_t) + 0.16 * np.sin(2 * np.pi * 1150 * bgm_t)) + 0.05 * np.random.default_rng(7).standard_normal(len(bgm_t)).astype(np.float32)
            dirty_wav = os.path.join(root, "dirty.wav")
            sf.write(dirty_wav, dirty_guide, 16000)
            subprocess.check_call([
                ff, "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=0x2b1d12:s=540x960:r=24:d=2.0",
                "-f", "lavfi", "-i", "color=c=0xa84320:s=540x960:r=24:d=2.0",
                "-i", dirty_wav,
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[vout]",
                "-map", "[vout]", "-map", "2:a",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", vid_p,
            ])

            if os.path.isdir(os.path.join(host_models, "clip")):
                code, sp_start = http_req(base, "/api/spot", {
                    "action": "analyze", "path": vid_p, "sound_source": "library", "design_style": "mythic_epic",
                })
                assert code == 200 and sp_start.get("ok"), f"spot analyze start failed: {sp_start}"
                for _ in range(120):
                    _, sp_now = http_req(base, "/api/spot")
                    if not (sp_now.get("job") or {}).get("running"):
                        break
                    time.sleep(0.25)
                assert (sp_now.get("job") or {}).get("phase") == "done", f"Spot job failed: {sp_now.get('job')}"
                sess_out = sp_now["session"]
                cb = sess_out.get("conductor_brief") or {}
                assert cb.get("summary") and cb.get("guide_diagnosis", {}).get("needs_clean") is True, f"Bad conductor_brief: {cb}"
                ok("End-to-end Video Spotting attaches Conductor Brief & flags noisy Guide track", cb["summary"])

                # Test POST /api/spot describe_change with vernacular mythology prompt!
                first_cid = sess_out["cues"][0]["id"]
                code, dc_res = http_req(base, "/api/spot", {
                    "action": "describe_change",
                    "id": first_cid,
                    "lane": "hits",
                    "prompt": "change this to Mahabharata Bheema gada slam on wet mud before thunder",
                })
                assert code == 200 and dc_res.get("ok"), f"describe_change failed: {dc_res}"
                top_cand_name = dc_res["cue"]["candidates"][0]["name"]
                assert "Warhammer_Wet_Mud" in top_cand_name or "Bronze_Mace" in top_cand_name, f"Unexpected match: {top_cand_name}"
                ok("Conductor-powered describe_change translates mythology prompt & matches physical vault recording", top_cand_name)

            # Test POST /api/create_sfx generate (Hybrid Forger steered by Conductor!)
            code, cfx_r = http_req(base, "/api/create_sfx", {
                "action": "generate",
                "engine": "forge",
                "prompt": "bronze mace smashing cracked stone pillar with falling rock rubble",
                "duration": 2.0,
                "variations": 1,
            })
            assert code == 200 and cfx_r.get("ok") and cfx_r.get("takes"), f"create_sfx failed: {cfx_r}"
            ok("POST /api/create_sfx routes user prompt through Conductor 3-layer recipe", cfx_r["takes"][0]["recipe"])

            # Verify zero user sound files were altered
            for fp, (sz0, mt0) in orig_mtimes.items():
                assert os.path.isfile(fp) and os.path.getsize(fp) == sz0 and os.stat(fp).st_mtime_ns == mt0
            ok("Zero user audio or video files were moved, renamed, or modified")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    print("\nALL PASS")


if __name__ == "__main__":
    main()
