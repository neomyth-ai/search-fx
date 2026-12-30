#!/usr/bin/env python3
"""Search FX Video Spotter: visual cut/motion analysis, local CLIP-ViT ONNX + optional Gemini Flash
scene understanding, waveform-peak transient snapping against the user's sound library, and zero-plugin
Adobe Premiere Pro (xmeml v4 .xml) + DaVinci Resolve / Final Cut Pro (.fcpxml v1.10) timeline export.

Designed to run heavy analysis in a short-lived background worker (`Search FX --sfx-run spotter ...`) so
100% of vision & video frame memory returns to macOS the instant spotting completes.
"""

import base64
import fractions
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import numpy as np

try:
    import soundfile as sf
except Exception:
    sf = None

import sfxlib as L
import fx_dsp as FX
import sfx_forge as FG
import conductor as CD

find_ffmpeg = L.find_ffmpeg
find_ffprobe = L.find_ffprobe

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
VISION_URL = "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main"
VISION_META_URL = "https://huggingface.co/api/models/Xenova/clip-vit-base-patch32"
VISION_FILES = [
    "tokenizer.json",
    "preprocessor_config.json",
    "config.json",
    "onnx/vision_model_quantized.onnx",
    "onnx/text_model_quantized.onnx",
]
VISION_REQUIRED = (
    "tokenizer.json",
    "onnx/vision_model_quantized.onnx",
    "onnx/text_model_quantized.onnx",
)
VISION_GUESS_BYTES = {
    "onnx/vision_model_quantized.onnx": 89_120_000,
    "onnx/text_model_quantized.onnx": 64_500_000,
    "tokenizer.json": 2_225_000,
}

# ------------------------------------------------------------------ Filmmaker Visual -> Sound Spotting Bank
# Each entry maps (id, label, lane, visual_prompt_for_CLIP, acoustic_query_for_CLAP, shape_pref, default_gain_db)
SPOT_BANK = [
    # --- AMBIENCE / ROOM TONE (lane = "ambience") ---
    ("amb_rain_night", "Night Rain Ambience", "ambience", "a photo of rain falling on a dark wet street at night", "steady rain falling on wet street night ambience", "steady", -16.0),
    ("amb_rain_heavy", "Heavy Rainstorm", "ambience", "a photo of heavy rain pouring down outdoors in a storm", "heavy rain downpour storm ambience", "steady", -15.5),
    ("amb_thunder_sky", "Stormy Thunder Sky", "ambience", "a photo of dark storm clouds and ominous sky outdoors", "distant rolling thunder storm wind ambience", "evolving", -15.0),
    ("amb_forest_day", "Forest & Trees Wind", "ambience", "a photo of green forest woods and trees outdoors in daylight", "forest breeze rustling leaves and distant birds ambience", "steady", -17.0),
    ("amb_forest_night", "Night Woods Ambience", "ambience", "a photo of a dark spooky forest or woods at night", "eerie night forest crickets and dark wind ambience", "steady", -16.5),
    ("amb_wind_mountain", "High Mountain Wind", "ambience", "a photo of rocky mountains snow peaks or barren desert hills", "cold mountain wind blowing across open landscape", "steady", -16.0),
    ("amb_ocean_beach", "Ocean Waves & Shore", "ambience", "a photo of ocean waves sea water or a coastline beach", "ocean waves washing onto shore water ambience", "steady", -16.0),
    ("amb_river_stream", "Flowing River Water", "ambience", "a photo of a flowing river creek waterfall or stream", "flowing river stream water rushing ambience", "steady", -16.5),
    ("amb_city_day", "City Street Traffic", "ambience", "a photo of a busy city street with buildings and cars", "city street urban traffic and distant vehicles ambience", "steady", -17.0),
    ("amb_city_night", "Quiet Night Street", "ambience", "a photo of an empty urban alley or city street at night with neon lights", "quiet city night street hum and distant traffic ambience", "steady", -18.0),
    ("amb_crowd_market", "Crowd & Public Chatter", "ambience", "a photo of a crowd of many people gathered in a market street or plaza", "crowd murmur people talking in public space ambience", "steady", -16.5),
    ("amb_hall_stone", "Large Stone Hall / Temple", "ambience", "a photo inside a large stone hall temple palace church or cathedral", "large reverberant stone hall room tone echoing air", "steady", -18.5),
    ("amb_cave_dungeon", "Dark Cave / Underground", "ambience", "a photo inside a dark underground cave tunnel or stone dungeon", "dark cave underground room tone and distant water drips", "steady", -17.5),
    ("amb_fire_hearth", "Burning Fire & Flames", "ambience", "a photo of burning fire flames torches or a glowing campfire", "crackling fire flames burning embers steady", "steady", -15.0),
    ("amb_room_quiet", "Quiet Interior Room Tone", "ambience", "a photo of people inside a living room bedroom house or apartment", "quiet indoor room tone soft air ambience", "steady", -20.0),
    ("amb_office_tech", "Office / Control Room Hum", "ambience", "a photo inside an office desk room computer lab or studio", "subtle indoor room tone electronics air vent hum", "steady", -19.5),
    ("amb_industrial", "Industrial Factory / Warehouse", "ambience", "a photo inside an industrial warehouse factory or metal corridor", "industrial machinery hum ventilation drone room tone", "steady", -17.0),
    ("amb_scifi_ship", "Sci-Fi Cockpit / Spaceship", "ambience", "a futuristic sci-fi spaceship interior neon hologram screen", "futuristic sci-fi spaceship cabin low hum drone", "steady", -17.0),
    ("amb_village_rural", "Open Village / Countryside", "ambience", "a photo of a rural village courtyard dirt road or farmland outdoors", "outdoor countryside gentle breeze and distant rural ambience", "steady", -18.5),
    ("amb_horror_dark", "Dark Suspense Atmosphere", "ambience", "a dark shadowy horror scene in low light with silhouettes", "dark eerie horror ambient drone low tension texture", "evolving", -18.0),
    ("amb_temple_fire", "Firelit Temple / Courtyard", "ambience", "a photo inside an ancient stone temple shrine or palace lit by oil lamps and torches", "ancient stone temple hall with warm crackling fire torches and deep room air", "steady", -18.0),
    ("amb_jungle_ancient", "Jungle & Ancient Woods", "ambience", "a photo of dense jungle forest ancient trees vines and mist", "dense forest breeze rustling leaves and natural outdoor air", "steady", -18.0),
    ("amb_battlefield_smoke", "Smoky Battlefield Wind", "ambience", "a photo of a smoky battlefield dusty war ground with fire and embers", "open wind blowing across smoky ground with crackling embers low rumble", "steady", -17.5),

    # --- IMPACTS & SPOT HITS (lane = "hits") ---
    ("hit_door_wood", "Wooden Door Creak / Close", "hits", "a photo of a wooden door opening or closing indoors", "wooden door creak and heavy latch close", "one-shot", -6.0),
    ("hit_door_metal", "Heavy Metal Gate / Door", "hits", "a photo of an iron metal gate prison bars or heavy steel door", "heavy metal gate clang iron latch slam", "one-shot", -5.5),
    ("hit_punch_fight", "Body Fight Impact", "hits", "a photo of two people fighting punching kicking or wrestling", "heavy punch body hit fight impact thud", "one-shot", -4.5),
    ("hit_sword_blade", "Blade / Weapon Clash", "hits", "a photo of a warrior holding a sword knife spear or axe weapon", "sharp metal sword blade slash clang impact", "one-shot", -4.5),
    ("hit_mace_heavy", "Heavy Mace / Blunt Smash", "hits", "a photo of a warrior swinging a heavy mace warhammer club or weapon strike", "massive heavy bronze metal mace smash impact and deep chest thud", "one-shot", -4.0),
    ("hit_arrow_bow", "Bow Release & Arrow Whiz", "hits", "a photo of an archer shooting a bow and arrow or flying spear", "taut bowstring twang sharp arrow air whiz and wood thud", "one-shot", -5.0),
    ("hit_rock_crumble", "Stone Smash & Rock Debris", "hits", "a photo of crumbling stone pillar falling rocks rubble or cracked ground", "heavy boulder stone smash rock crack and falling gravel debris", "one-shot", -4.5),
    ("hit_shockwave_divine", "Shockwave / Energy Burst", "hits", "a photo of a glowing golden aura shockwave energy wave or divine burst", "deep thunderous shockwave boom with rushing wind and low sub", "one-shot", -4.5),
    ("hit_body_fall", "Heavy Body Fall Thud", "hits", "a photo of a person falling hitting the ground stumbling or knocked down", "heavy body fall thud hitting dirt floor with cloth impact", "one-shot", -5.5),
    ("hit_gunshot", "Gunfire / Muzzle Blast", "hits", "a photo of a person firing a gun rifle pistol or muzzle flash", "loud gunshot firearm blast echo", "one-shot", -3.5),
    ("hit_explosion", "Explosion & Debris Blast", "hits", "a photo of a fiery explosion blast smoke cloud or fireball", "big explosion blast boom debris impact", "one-shot", -3.5),
    ("hit_glass_break", "Shattering Glass", "hits", "a photo of broken shattering glass window or bottle smashing", "glass shatter smash breaking shards", "one-shot", -5.0),
    ("hit_lightning", "Lightning Thunderclap", "hits", "a photo of a bright lightning bolt flash in dark sky", "sharp lightning crack thunderclap boom", "one-shot", -4.0),
    ("hit_car_crash", "Vehicle Impact / Crash", "hits", "a photo of a car crash collision damaged vehicle sparks", "metal vehicle crash smash impact crunch", "one-shot", -4.5),
    ("hit_table_drop", "Object Slam / Wood Thud", "hits", "a close-up photo of hands slamming a table dropping an object or book", "heavy wooden table thud hand slap impact", "one-shot", -6.5),
    ("hit_water_splash", "Water Splash Impact", "hits", "a photo of water splashing waves crashing or someone falling in water", "big water splash plunge impact", "one-shot", -6.0),
    ("hit_bell_gong", "Temple Bell / Gong Hit", "hits", "a photo of a brass temple bell gong or ritual shrine", "resonant bronze temple bell chime deep ring", "one-shot", -6.5),
    ("hit_fire_burst", "Fire Flare / Torch Whoosh", "hits", "a photo of a bright burst of fire flame flare or torch ignition", "roaring fireball flame whoosh torch flare burst", "one-shot", -5.5),
    ("hit_ui_click", "Screen / UI Pop & Click", "hits", "a screenshot of software interface buttons cursor text or digital screen", "crisp UI button click digital pop", "one-shot", -8.0),
    ("hit_dramatic_boom", "Dramatic Reveal Boom", "hits", "a dramatic extreme close-up face shock eyes or title graphic", "deep cinematic impact boom sub hit", "one-shot", -6.0),

    # --- FOLEY & MOVEMENT (lane = "foley") ---
    ("fol_walk_stone", "Footsteps on Stone / Floor", "foley", "a full-body photo of a person walking down a hallway street or stone floor", "human footsteps walking on hard stone floor close foley", "steady", -13.0),
    ("fol_barefoot_dirt", "Steps on Dirt / Earth", "foley", "a full-body photo of barefoot or sandals walking on dirt earth mud or sand", "barefoot and leather footsteps stepping on dry dirt earth grit foley", "steady", -13.0),
    ("fol_run_chase", "Running Footsteps", "foley", "a full-body action photo of a person sprinting running fast with legs in motion", "fast human running footsteps on dirt gravel ground foley", "steady", -12.0),
    ("fol_walk_snow", "Footsteps in Snow", "foley", "a full-body photo of a person walking through white snow winter landscape", "human footsteps crunching in crusty snow", "steady", -12.5),
    ("fol_cloth_move", "Cloth & Movement Foley", "foley", "a medium close-up photo of a person turning shoulders robe coat or cape", "heavy cloth rustle fabric movement foley", "one-shot", -15.0),
    ("fol_armor_leather", "Armor & Weapon Handling", "foley", "a close-up photo of warrior armor leather straps shield sword hilt or gauntlets", "leather armor creak metal buckle and weapon grip foley", "one-shot", -13.5),
    ("fol_torch_crackle", "Close Torch & Flame Crackle", "foley", "a close-up photo of a burning hand torch oil lamp or flickering fire", "close torch flame crackle burning oil lamp foley", "steady", -14.5),
    ("fol_breath_effort", "Physical Effort / Movement", "foley", "a close-up photo of an intense straining warrior or athlete exerting physical effort", "quick cloth whip leather shift physical exertion movement foley", "one-shot", -15.0),
    ("fol_car_drive", "Vehicle Driving Pass-By", "foley", "a photo of a car truck SUV or bus driving on a road", "car engine driving pass by road tires", "evolving", -10.5),
    ("fol_motorcycle", "Motorcycle Engine", "foley", "a photo of a motorcycle or motorbike rider on a road", "motorcycle engine revving pass by", "evolving", -10.0),
    ("fol_horse_ride", "Horse Galloping", "foley", "a photo of a horse and rider galloping or horses running outdoors", "horse hooves galloping on dirt ground", "steady", -11.5),
    ("fol_chains_metal", "Metal Handling / Chains", "foley", "a close-up photo of metal chains tools iron shackles keys or machinery", "iron metal chain rattle clink handling foley", "one-shot", -12.5),
    ("fol_paper_write", "Paper / Page Handling", "foley", "a close-up photo of paper documents scroll letters maps or book pages", "paper scroll rustle page turn handling foley", "one-shot", -14.0),
    ("fol_typing_keys", "Keyboard Typing", "foley", "a close-up photo of hands typing on a laptop or computer keyboard", "mechanical keyboard typing keystrokes", "steady", -13.0),
    ("fol_birds_wings", "Birds / Wings Flapping", "foley", "a photo of birds flying crows eagles pigeons or wings in the sky", "heavy bird wings flapping flutter takeoff", "one-shot", -12.5),
    ("fol_liquid_pour", "Pouring Liquid / Water", "foley", "a close-up photo of pouring water tea wine cup or splashing vessel", "liquid water pouring into vessel splash foley", "one-shot", -12.5),

    # --- TRANSITIONS & SWEETENERS (lane = "transitions") ---
    ("trn_whoosh_fast", "Fast Cut / Air Whip", "transitions", "a motion-blurred fast action camera whip pan or dynamic cut", "fast organic air whip whoosh pass by", "one-shot", -9.5),
    ("trn_flame_whoosh", "Fire & Air Transition", "transitions", "a fiery motion-blurred whip pan glowing embers or dramatic flame cut", "deep fire flame whoosh air swell transition", "one-shot", -9.5),
    ("trn_riser_tense", "Suspense Riser Build", "transitions", "a tense dark dramatic silhouette shadow or suspenseful close-up", "low organic tension swell building to cut", "evolving", -11.0),
    ("trn_sub_drop", "Deep Sub Drop Transition", "transitions", "a bold title card logo slate or dramatic scene transition", "deep low sub bass drop impact transition", "one-shot", -9.0),
]

# Contrastive non-foley / static baselines so CLIP never mistakes talking close-ups or static scenery for running footsteps
VISUAL_CONTRAST_PROMPTS = (
    "a close-up portrait of a person's face talking listening or looking at someone",
    "a person standing still or sitting quietly without walking or running",
    "a static wide establishing shot of empty architecture mountains sky or room",
    "a title card text graphic logo or dark fade screen",
)

PERIOD_ERA_BANS = (
    "asphalt", "concrete", "sneaker", "trainers", "urban", "plastic", "nylon", "velcro",
    "factory", "industrial", "steam", "machinery", "motor", "turbine", "boiler", "engine",
    "car", "cars", "truck", "bus", "traffic", "freeway", "highway", "motorcycle", "motorbike",
    "siren", "police", "ambulance", "gun", "gunshot", "pistol", "rifle", "shotgun", "bullet",
    "laser", "blaster", "cyber", "scifi", "sci-fi", "spaceship", "robot", "mech",
    "computer", "keyboard", "typing", "phone", "smartphone", "telephone", "modem",
    "interface", "digital", "arcade", "8bit", "library", "restaurant", "cafe", "supermarket",
    "airport", "office", "elevator", "television", "radio", "fluorescent", "aircon", "hvac",
)

LANE_ORDER = ("vo", "ambience", "hits", "foley", "transitions", "music")
LANE_META = {
    "vo": {"title": "Voice-Over & ADR", "track_name": "VO_ADR_Narration", "default_gain": -1.5},
    "ambience": {"title": "Ambience & Room Tone", "track_name": "SFX_Ambience", "default_gain": -17.0},
    "hits": {"title": "Impacts & Spot Hits", "track_name": "SFX_Hits_Impacts", "default_gain": -5.5},
    "foley": {"title": "Foley & Movement", "track_name": "SFX_Foley_Movement", "default_gain": -10.5},
    "transitions": {"title": "Transitions & Risers", "track_name": "SFX_Transitions", "default_gain": -8.5},
    "music": {"title": "Music & Score", "track_name": "Music_Score", "default_gain": -14.0},
}

# ------------------------------------------------------------------ 10 Skill-Grounded Filmmaker Sound Design Styles
# Distilled from cinematic-director (Five-Layer Sound Brief, Continuity-Glue Rule, Silence Engineering & Genre Playbooks),
# audio-mixer (2-4 kHz Voice Pocket & Broadcast Bus Hierarchy), and 48 kHz Re-Recording Mastering Rules.
SOUND_DESIGN_STYLES = [
    {
        "id": "mythic_epic",
        "name": "Mythic & Period Epic",
        "short_name": "Mythic Epic",
        "tagline": "Temples, forests, fire & blades — zero modern noise.",
        "skill_source": "Period & Mythic",
        "lead_layer": "Iron, wood, cloth & fire",
        "restraint_rule": "Traffic, tech & UI clicks",
        "pacing_rule": "Continuous temple & outdoor air",
        "fx_signature": "Stone Hall reverb + warm tape",
        "lane_gains_db": {"ambience": 0.5, "hits": 1.5, "foley": 1.5, "transitions": 0.5, "music": 0.0},
        "boost_ids": (
            "amb_hall_stone", "amb_temple_fire", "amb_jungle_ancient", "amb_battlefield_smoke",
            "amb_fire_hearth", "amb_wind_mountain", "amb_forest_night", "amb_thunder_sky",
            "amb_crowd_market", "amb_cave_dungeon", "hit_sword_blade", "hit_mace_heavy", "hit_arrow_bow",
            "hit_rock_crumble", "hit_shockwave_divine", "hit_body_fall", "hit_bell_gong", "hit_fire_burst",
            "hit_door_wood", "hit_door_metal", "hit_punch_fight", "hit_dramatic_boom", "fol_horse_ride",
            "fol_barefoot_dirt", "fol_armor_leather", "fol_torch_crackle", "fol_birds_wings",
            "fol_chains_metal", "fol_walk_stone", "fol_cloth_move", "trn_flame_whoosh",
        ),
        "suppress_ids": ("amb_office_tech", "amb_scifi_ship", "amb_city_day", "amb_city_night", "hit_ui_click", "hit_gunshot", "hit_car_crash", "fol_typing_keys", "fol_car_drive", "fol_motorcycle"),
        "exclude_terms": PERIOD_ERA_BANS,
        "continuous_ambience": True,
        "transitions_mode": "normal",
        "track_fx": {
            "ambience": {"enabled": True, "rev_on": True, "rev_space": "stone_hall", "rev_mix": 0.24, "rev_decay": 2.3},
            "hits": {"enabled": True, "rev_on": True, "rev_space": "stone_hall", "rev_mix": 0.16, "rev_decay": 1.7, "punch_on": True, "transient_db": 2.0, "sub_bass": 0.22, "tape_drive": 0.18},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "vertical_ott",
        "name": "9:16 Vertical OTT",
        "short_name": "9:16 OTT",
        "tagline": "Fast vertical drama tuned for speech & phone punch.",
        "skill_source": "Vertical Short-Form",
        "lead_layer": "Clear speech & punchy hits",
        "restraint_rule": "Muddy rumble & long tails",
        "pacing_rule": "0–1s hook & crisp cliffhangers",
        "fx_signature": "Voice pocket + 115 Hz cut",
        "lane_gains_db": {"ambience": -2.0, "hits": 1.0, "foley": 0.5, "transitions": 1.0, "music": -1.0},
        "boost_ids": (
            "hit_dramatic_boom", "hit_punch_fight", "hit_table_drop", "hit_door_wood", "trn_whoosh_fast",
            "trn_riser_tense", "fol_cloth_move", "amb_room_quiet",
        ),
        "suppress_ids": ("amb_office_tech",),
        "exclude_terms": (),
        "continuous_ambience": True,
        "transitions_mode": "rich",
        "track_fx": {
            "ambience": {"enabled": True, "eq_on": True, "eq_low_cut_hz": 115.0, "eq_mid_hz": 2800.0, "eq_mid_db": -2.5},
            "hits": {"enabled": True, "punch_on": True, "transient_db": 2.5, "sub_bass": 0.18, "dyn_on": True, "comp_amt": 0.28},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "horror_dread",
        "name": "Horror & Supernatural",
        "short_name": "Horror",
        "tagline": "Low dread drones, eerie quiet & sharp scare hits.",
        "skill_source": "Horror & Suspense",
        "lead_layer": "Sub drones & shock hits",
        "restraint_rule": "Bright chatter & busy foley",
        "pacing_rule": "Silence drops before reveals",
        "fx_signature": "Dark cave tail + sub weight",
        "lane_gains_db": {"ambience": 1.5, "hits": 2.0, "foley": -2.5, "transitions": 1.5, "music": -1.5},
        "boost_ids": (
            "amb_horror_dark", "amb_cave_dungeon", "amb_forest_night", "amb_rain_night", "amb_thunder_sky",
            "hit_door_wood", "hit_door_metal", "hit_glass_break", "hit_lightning", "hit_dramatic_boom",
            "trn_riser_tense", "trn_sub_drop", "fol_chains_metal",
        ),
        "suppress_ids": ("hit_ui_click", "amb_office_tech", "fol_typing_keys"),
        "exclude_terms": ("upbeat", "cartoon", "comedy", "cheerful"),
        "continuous_ambience": True,
        "transitions_mode": "normal",
        "track_fx": {
            "ambience": {"enabled": True, "rev_on": True, "rev_space": "cathedral", "rev_mix": 0.30, "rev_decay": 3.0, "eq_on": True, "eq_high_cut_hz": 5800.0},
            "transitions": {"enabled": True, "rev_on": True, "rev_space": "cathedral", "rev_mix": 0.28, "rev_decay": 2.8, "punch_on": True, "sub_bass": 0.35},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "action_kinetic",
        "name": "Action & Combat",
        "short_name": "Action",
        "tagline": "Fights, chases & rapid cuts with tight hard impacts.",
        "skill_source": "Kinetic Action",
        "lead_layer": "Hard hits & whip whooshes",
        "restraint_rule": "Heavy background room beds",
        "pacing_rule": "Tight snap on every motion peak",
        "fx_signature": "Transient punch + sub slam",
        "lane_gains_db": {"ambience": -2.5, "hits": 2.5, "foley": 1.0, "transitions": 2.0, "music": 0.5},
        "boost_ids": (
            "hit_punch_fight", "hit_sword_blade", "hit_gunshot", "hit_explosion", "hit_car_crash",
            "hit_glass_break", "hit_fire_burst", "fol_run_chase", "fol_car_drive", "fol_motorcycle",
            "fol_horse_ride", "trn_whoosh_fast", "trn_sub_drop",
        ),
        "suppress_ids": ("amb_office_tech", "fol_paper_write", "fol_typing_keys"),
        "exclude_terms": (),
        "continuous_ambience": False,
        "transitions_mode": "rich",
        "track_fx": {
            "hits": {"enabled": True, "punch_on": True, "transient_db": 3.5, "sub_bass": 0.32, "tape_drive": 0.22, "dyn_on": True, "comp_amt": 0.35},
            "transitions": {"enabled": True, "punch_on": True, "transient_db": 2.0, "sub_bass": 0.24},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": False, "voice_pocket": True},
    },
    {
        "id": "thriller_noir",
        "name": "Thriller & Noir",
        "short_name": "Thriller",
        "tagline": "Night interiors, rain & close tension with dry foley.",
        "skill_source": "Psychological Thriller",
        "lead_layer": "Close steps, cloth & rain",
        "restraint_rule": "Long tails & trailer booms",
        "pacing_rule": "Steady night bed, sudden dry hits",
        "fx_signature": "Tight slap echo + dry foley",
        "lane_gains_db": {"ambience": -1.0, "hits": 0.5, "foley": 2.0, "transitions": -2.5, "music": -1.5},
        "boost_ids": (
            "amb_city_night", "amb_rain_night", "amb_room_quiet", "amb_industrial", "fol_walk_stone",
            "fol_cloth_move", "fol_chains_metal", "fol_car_drive", "fol_liquid_pour", "hit_door_wood",
            "hit_gunshot", "hit_glass_break", "trn_riser_tense",
        ),
        "suppress_ids": ("amb_scifi_ship", "hit_bell_gong", "fol_horse_ride", "trn_whoosh_fast"),
        "exclude_terms": ("sci-fi", "laser", "fantasy", "magic"),
        "continuous_ambience": True,
        "transitions_mode": "normal",
        "track_fx": {
            "foley": {"enabled": True, "eq_on": True, "eq_low_cut_hz": 90.0, "eq_mid_hz": 2400.0, "eq_mid_db": 2.0},
            "hits": {"enabled": True, "echo_on": True, "echo_ms": 85.0, "echo_mix": 0.14, "echo_feedback": 0.15},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "cinema_drama",
        "name": "Naturalistic Cinema Drama",
        "short_name": "Cinema Drama",
        "tagline": "Character scenes glued by one continuous room tone.",
        "skill_source": "Cinema Drama",
        "lead_layer": "Room air & human movement",
        "restraint_rule": "Whooshes, risers & sub booms",
        "pacing_rule": "Unbroken room air across cuts",
        "fx_signature": "Natural small-room air",
        "lane_gains_db": {"ambience": 1.5, "hits": -1.5, "foley": 1.5, "transitions": -8.0, "music": -2.0},
        "boost_ids": (
            "amb_room_quiet", "amb_city_day", "amb_village_rural", "amb_forest_day", "amb_ocean_beach",
            "amb_river_stream", "amb_rain_night", "fol_cloth_move", "fol_walk_stone", "fol_paper_write",
            "fol_liquid_pour", "hit_door_wood", "hit_table_drop",
        ),
        "suppress_ids": ("trn_whoosh_fast", "trn_riser_tense", "trn_sub_drop", "hit_dramatic_boom", "amb_scifi_ship"),
        "exclude_terms": ("trailer", "braaam", "whoosh", "riser", "sci-fi"),
        "continuous_ambience": True,
        "transitions_mode": "none",
        "track_fx": {
            "foley": {"enabled": True, "rev_on": True, "rev_space": "small_room", "rev_mix": 0.14, "rev_decay": 0.75},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "trailer_impact",
        "name": "Trailer & Teaser",
        "short_name": "Trailer",
        "tagline": "Promos & montages driven by risers, drops & booms.",
        "skill_source": "Trailer & Promo",
        "lead_layer": "Risers, sub drops & booms",
        "restraint_rule": "Everyday room hiss",
        "pacing_rule": "Hard build-and-stop cut hits",
        "fx_signature": "Sub boost + wide stereo",
        "lane_gains_db": {"ambience": -3.0, "hits": 2.5, "foley": -1.5, "transitions": 3.0, "music": 1.0},
        "boost_ids": (
            "trn_riser_tense", "trn_sub_drop", "trn_whoosh_fast", "hit_dramatic_boom", "hit_explosion",
            "hit_lightning", "hit_sword_blade", "hit_fire_burst", "hit_bell_gong", "amb_thunder_sky",
        ),
        "suppress_ids": ("amb_office_tech", "fol_paper_write", "fol_typing_keys"),
        "exclude_terms": (),
        "continuous_ambience": False,
        "transitions_mode": "rich",
        "track_fx": {
            "hits": {"enabled": True, "punch_on": True, "transient_db": 3.0, "sub_bass": 0.40, "stereo_width": 1.25},
            "transitions": {"enabled": True, "punch_on": True, "transient_db": 2.5, "sub_bass": 0.35, "stereo_width": 1.35},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": False, "voice_pocket": True},
    },
    {
        "id": "scifi_world",
        "name": "Sci-Fi & Cyber World",
        "short_name": "Sci-Fi",
        "tagline": "Futuristic tech, labs & HUDs with wide spatial air.",
        "skill_source": "Sci-Fi World",
        "lead_layer": "Tech pulses, servos & drones",
        "restraint_rule": "Rustic wood & rural foley",
        "pacing_rule": "Crisp HUD clicks on cuts",
        "fx_signature": "Studio plate + wide stereo",
        "lane_gains_db": {"ambience": 1.0, "hits": 1.5, "foley": 0.5, "transitions": 1.5, "music": 0.0},
        "boost_ids": (
            "amb_scifi_ship", "amb_industrial", "amb_office_tech", "amb_city_night", "hit_ui_click",
            "hit_door_metal", "hit_explosion", "hit_lightning", "fol_typing_keys", "fol_chains_metal",
            "trn_whoosh_fast", "trn_sub_drop", "trn_riser_tense",
        ),
        "suppress_ids": ("amb_village_rural", "fol_horse_ride", "hit_bell_gong"),
        "exclude_terms": ("medieval", "horse", "village", "farm"),
        "continuous_ambience": True,
        "transitions_mode": "rich",
        "track_fx": {
            "ambience": {"enabled": True, "rev_on": True, "rev_space": "plate", "rev_mix": 0.20, "rev_decay": 1.9, "stereo_width": 1.30},
            "transitions": {"enabled": True, "stereo_width": 1.30, "punch_on": True, "sub_bass": 0.25},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "doc_verite",
        "name": "Documentary & Verite",
        "short_name": "Documentary",
        "tagline": "Real locations & interviews with honest natural air.",
        "skill_source": "Documentary",
        "lead_layer": "Voice & true location air",
        "restraint_rule": "Whooshes, booms & hype SFX",
        "pacing_rule": "Smooth location air over B-roll",
        "fx_signature": "Natural dry floor + voice pocket",
        "lane_gains_db": {"ambience": 1.5, "hits": -3.0, "foley": 0.0, "transitions": -10.0, "music": -2.5},
        "boost_ids": (
            "amb_city_day", "amb_crowd_market", "amb_village_rural", "amb_forest_day", "amb_river_stream",
            "amb_ocean_beach", "amb_room_quiet", "amb_office_tech", "fol_walk_stone", "fol_cloth_move",
            "fol_paper_write", "fol_car_drive",
        ),
        "suppress_ids": ("trn_whoosh_fast", "trn_riser_tense", "trn_sub_drop", "hit_dramatic_boom", "hit_explosion", "amb_scifi_ship", "amb_horror_dark"),
        "exclude_terms": ("trailer", "braaam", "whoosh", "riser", "horror", "sci-fi"),
        "continuous_ambience": True,
        "transitions_mode": "none",
        "track_fx": {},
        "mix_console": {"dialogue_polish": True, "room_tone_glue": True, "voice_pocket": True},
    },
    {
        "id": "commercial_macro",
        "name": "Commercial & Product",
        "short_name": "Commercial",
        "tagline": "Product shots, UI & close-ups with crisp tactile detail.",
        "skill_source": "Commercial & Macro",
        "lead_layer": "Clicks, pours & crisp textures",
        "restraint_rule": "Low room rumble",
        "pacing_rule": "Synced detail on every close-up",
        "fx_signature": "140 Hz clean cut + air boost",
        "lane_gains_db": {"ambience": -4.0, "hits": 1.0, "foley": 3.0, "transitions": 0.5, "music": -0.5},
        "boost_ids": (
            "hit_ui_click", "hit_table_drop", "hit_water_splash", "hit_glass_break", "fol_liquid_pour",
            "fol_cloth_move", "fol_paper_write", "fol_typing_keys", "fol_walk_stone", "trn_whoosh_fast",
        ),
        "suppress_ids": ("amb_horror_dark", "amb_cave_dungeon", "amb_industrial", "hit_gunshot", "hit_explosion"),
        "exclude_terms": ("horror", "war", "explosion", "gunshot"),
        "continuous_ambience": True,
        "transitions_mode": "normal",
        "track_fx": {
            "foley": {"enabled": True, "eq_on": True, "eq_low_cut_hz": 140.0, "eq_mid_hz": 3200.0, "eq_mid_db": 2.5, "punch_on": True, "transient_db": 1.8},
        },
        "mix_console": {"dialogue_polish": True, "room_tone_glue": False, "voice_pocket": True},
    },
]
STYLE_SONIC_DIRECTIVES = {
    "mythic_epic": {
        "ai_directive": "organic iron, bronze, heavy timber, natural fire and stone temple resonance, realistic physical acoustics",
        "prefer_terms": ("stone", "iron", "metal", "sword", "blade", "wood", "fire", "flame", "torch", "wind", "temple", "hall", "cave", "cloth", "leather", "horse", "thunder", "bell", "drum"),
        "inappropriate_terms": ("modem", "computer", "laser", "cyber", "interface", "smartphone", "synth", "arcade", "8bit", "cartoon", "car_horn", "siren", "police", "robot", "spaceship", "typing", "keyboard"),
        "forge_profile": "heavy",
    },
    "vertical_ott": {
        "ai_directive": "tight focused 60-120 Hz punch and crisp close-mic transient detail, short clean decay with clear mid-range dialogue pocket",
        "prefer_terms": ("punch", "impact", "hit", "slap", "whoosh", "swish", "door", "cloth", "step", "thud", "riser", "room"),
        "inappropriate_terms": ("8bit", "arcade", "modem", "static_noise"),
        "forge_profile": "crisp",
    },
    "horror_dread": {
        "ai_directive": "ominous dark sub-bass dread, eerie cavernous room air and sharp organic shock transient, dark atmospheric tail",
        "prefer_terms": ("dark", "dread", "drone", "creak", "scrape", "cave", "wind", "breath", "whisper", "chain", "glass", "boom", "riser", "thunder", "rain"),
        "inappropriate_terms": ("upbeat", "cartoon", "comedy", "cheerful", "applause", "laugh", "arcade", "boing", "chirp"),
        "forge_profile": "heavy",
    },
    "action_kinetic": {
        "ai_directive": "hard physical impact snap, kinetic combat and velocity weight, tight punchy decay without muddy tail",
        "prefer_terms": ("punch", "hit", "impact", "crash", "metal", "blade", "glass", "gun", "explosion", "whoosh", "whip", "engine", "run", "chase", "slam"),
        "inappropriate_terms": ("cartoon", "boing", " lullaby", "office_hum", "typing"),
        "forge_profile": "heavy",
    },
    "thriller_noir": {
        "ai_directive": "close dry tactile foley, damp night street and tense quiet interior air, natural physical detail",
        "prefer_terms": ("rain", "step", "footstep", "cloth", "leather", "door", "lock", "key", "glass", "pour", "night", "room", "street", "breath", "pulse"),
        "inappropriate_terms": ("sci-fi", "laser", "fantasy", "magic", "cartoon", "boing", "cheerful", "spaceship"),
        "forge_profile": "crisp",
    },
    "cinema_drama": {
        "ai_directive": "naturalistic close-mic human foley and authentic quiet room air, subtle organic dynamics without hype",
        "prefer_terms": ("room", "air", "tone", "cloth", "rustle", "footstep", "walk", "wood", "door", "chair", "cup", "glass", "paper", "outside", "wind", "birds"),
        "inappropriate_terms": ("trailer", "braaam", "whoosh", "riser", "sci-fi", "laser", "explosion", "gunshot", "monster", "zombie", "arcade", "cartoon"),
        "forge_profile": "balanced",
    },
    "trailer_impact": {
        "ai_directive": "massive wide-stereo cinematic impact, deep sub-bass drop and high-energy riser build with crisp cutoff",
        "prefer_terms": ("boom", "hit", "drop", "sub", "braaam", "riser", "whoosh", "slam", "explosion", "thunder", "gong", "metal"),
        "inappropriate_terms": ("cartoon", "typing", "office", "snore", "chew"),
        "forge_profile": "heavy",
    },
    "scifi_world": {
        "ai_directive": "precision futuristic mechanism, clean glass HUD pulse, servo actuation and wide spatial hull resonance",
        "prefer_terms": ("servo", "hud", "pulse", "sci", "tech", "hum", "drone", "airlock", "metal", "door", "glitch", "scan", "whoosh", "power"),
        "inappropriate_terms": ("medieval", "horse", "village", "farm", "rooster", "cow", "banjo"),
        "forge_profile": "crisp",
    },
    "doc_verite": {
        "ai_directive": "honest documentary location ambience and unhyped natural real-world movement, clean neutral perspective",
        "prefer_terms": ("ambience", "room", "street", "crowd", "market", "wind", "trees", "water", "river", "walk", "cloth", "paper", "traffic"),
        "inappropriate_terms": ("trailer", "braaam", "whoosh", "riser", "horror", "sci-fi", "laser", "monster", "explosion", "cartoon"),
        "forge_profile": "balanced",
    },
    "commercial_macro": {
        "ai_directive": "ultra-clean close-mic macro product foley, crisp tactile click, pour and surface detail, zero low rumble",
        "prefer_terms": ("click", "snap", "pour", "fizz", "liquid", "glass", "cloth", "crisp", "tap", "swipe", "chime", "whoosh", "clean"),
        "inappropriate_terms": ("horror", "war", "explosion", "gunshot", "scream", "monster", "gore", "mud"),
        "forge_profile": "crisp",
    },
}
for _st_item in SOUND_DESIGN_STYLES:
    _sdir = STYLE_SONIC_DIRECTIVES.get(_st_item["id"], {})
    _st_item["ai_directive"] = _sdir.get("ai_directive", "clean realistic 48 kHz studio sound effect")
    _st_item["prefer_terms"] = _sdir.get("prefer_terms", ())
    _st_item["inappropriate_terms"] = tuple(dict.fromkeys(tuple(_st_item.get("exclude_terms") or ()) + tuple(_sdir.get("inappropriate_terms") or ())))
    _st_item["forge_profile"] = _sdir.get("forge_profile", "balanced")

SOUND_DESIGN_STYLES_BY_ID = {s["id"]: s for s in SOUND_DESIGN_STYLES}
_BANK_LABEL_TO_ID = {r[1].lower(): r[0] for r in SPOT_BANK}


def public_sound_design_styles():
    """Return clean metadata for all 10 skill-grounded Sound Design Styles for UI & Agent APIs."""
    keys = (
        "id", "name", "short_name", "tagline", "skill_source",
        "lead_layer", "restraint_rule", "pacing_rule", "fx_signature",
        "ai_directive", "forge_profile", "lane_gains_db",
    )
    return [{k: s[k] for k in keys} for s in SOUND_DESIGN_STYLES]


def _cue_bank_id(cue):
    if not isinstance(cue, dict):
        return ""
    if cue.get("bank_id"):
        return str(cue["bank_id"])
    return _BANK_LABEL_TO_ID.get(str(cue.get("label") or "").strip().lower(), "")


def recommend_sound_design_style(info, shots, cues=None, sims=None, guide_has_speech=False):
    """Analyze the video's visual motifs, aspect ratio, cut pacing (ASL), motion intensity, and dialogue presence
    to auto-select the #1 best Sound Design Style and generate plain-English reasons for all 10 options."""
    info = info or {}
    shots = shots or []
    cues = cues or []
    dur = max(0.5, float(info.get("duration") or 10.0))
    w = int(info.get("width") or 1920)
    h = int(info.get("height") or 1080)
    ar = float(w) / float(max(1, h))
    is_vertical = ar < 0.85
    ar_lbl = "9:16 vertical" if is_vertical else ("2.39:1 widescreen" if ar > 2.05 else ("1:1 square" if ar <= 1.18 else "16:9 widescreen"))
    n_shots = max(1, len(shots))
    asl = dur / float(n_shots)
    fast_cuts = sum(1 for s in shots if (float(s.get("end") or 0) - float(s.get("start") or 0)) <= 2.0)
    whip_cuts = sum(1 for s in shots if s.get("whip_in"))

    # Collect visual motif evidence either from live CLIP similarity matrix or from spotted cue labels/queries
    id_weights = {}
    top_labels = []
    if sims is not None and len(sims):
        mean_sims = np.asarray(sims, dtype=np.float32).max(axis=0)
        top_k = np.argsort(-mean_sims)[:10]
        for idx_b in top_k:
            row = SPOT_BANK[int(idx_b)]
            sc = float(mean_sims[int(idx_b)])
            if sc >= 0.205:
                id_weights[row[0]] = max(id_weights.get(row[0], 0.0), sc * 4.0)
                if len(top_labels) < 4 and row[1] not in top_labels:
                    top_labels.append(row[1])
    for c in cues:
        bid = _cue_bank_id(c)
        lbl = str(c.get("label") or "").strip()
        q_low = (lbl + " " + str(c.get("query") or "")).lower()
        if bid:
            id_weights[bid] = id_weights.get(bid, 0.0) + 1.0
            if len(top_labels) < 4 and lbl and lbl not in top_labels:
                top_labels.append(lbl)
        else:
            for r in SPOT_BANK:
                if any(tok in q_low for tok in r[0].split("_")[1:] if len(tok) >= 4):
                    id_weights[r[0]] = id_weights.get(r[0], 0.0) + 0.45

    scores = {s["id"]: 1.0 for s in SOUND_DESIGN_STYLES}
    for s in SOUND_DESIGN_STYLES:
        sid = s["id"]
        for bid in s["boost_ids"]:
            if bid in id_weights:
                scores[sid] += id_weights[bid] * 1.35
        for bid in s["suppress_ids"]:
            if bid in id_weights:
                scores[sid] -= id_weights[bid] * 0.75

    # Structural cinema & format intelligence (Format x Genre/Era separation from cinematic-director/genre-playbooks.md)
    mythic_hits = sum(id_weights.get(x, 0.0) for x in (
        "amb_hall_stone", "amb_temple_fire", "amb_jungle_ancient", "amb_battlefield_smoke",
        "amb_fire_hearth", "hit_sword_blade", "hit_mace_heavy", "hit_arrow_bow",
        "hit_shockwave_divine", "hit_bell_gong", "fol_horse_ride", "fol_armor_leather",
        "fol_barefoot_dirt", "fol_torch_crackle", "fol_birds_wings", "amb_wind_mountain",
    ))
    modern_hits = sum(id_weights.get(x, 0.0) for x in (
        "amb_city_day", "amb_city_night", "amb_office_tech", "amb_scifi_ship",
        "hit_gunshot", "hit_car_crash", "hit_ui_click", "fol_car_drive", "fol_motorcycle", "fol_typing_keys",
    ))
    horror_hits = sum(id_weights.get(x, 0.0) for x in ("amb_horror_dark", "amb_cave_dungeon", "amb_forest_night", "hit_lightning"))
    action_hits = sum(id_weights.get(x, 0.0) for x in ("hit_punch_fight", "hit_sword_blade", "hit_mace_heavy", "hit_rock_crumble", "hit_gunshot", "hit_explosion", "hit_car_crash", "fol_run_chase"))
    scifi_hits = sum(id_weights.get(x, 0.0) for x in ("amb_scifi_ship", "hit_ui_click", "amb_industrial"))
    noir_hits = sum(id_weights.get(x, 0.0) for x in ("amb_city_night", "amb_rain_night", "hit_gunshot"))
    macro_hits = sum(id_weights.get(x, 0.0) for x in ("hit_ui_click", "fol_liquid_pour", "fol_paper_write", "fol_typing_keys"))

    if mythic_hits >= 1.25 and mythic_hits > modern_hits * 1.35:
        world_era = "period_mythic"
    elif scifi_hits >= 1.35 and scifi_hits > mythic_hits:
        world_era = "scifi_futuristic"
    else:
        world_era = "contemporary"

    if mythic_hits >= 1.2:
        scores["mythic_epic"] += (4.8 if world_era == "period_mythic" else 3.2) + 0.45 * mythic_hits
    if is_vertical:
        scores["vertical_ott"] += 3.2 + (1.3 if guide_has_speech else 0.4) + (0.9 if asl <= 3.2 else 0.0)
    if horror_hits >= 1.1:
        scores["horror_dread"] += 2.6 + 0.45 * horror_hits
    if action_hits >= 1.2 or asl <= 2.1 or whip_cuts >= 3:
        scores["action_kinetic"] += 2.2 + (1.1 if asl <= 2.1 else 0.0) + 0.28 * whip_cuts
    if dur <= 75.0 and (whip_cuts >= 2 or fast_cuts >= max(3, n_shots // 2)):
        scores["trailer_impact"] += 2.3
    if scifi_hits >= 1.3:
        scores["scifi_world"] += 2.8
    if noir_hits >= 1.2:
        scores["thriller_noir"] += 2.4
    if macro_hits >= 1.2 and dur <= 90.0:
        scores["commercial_macro"] += 2.5
    if asl >= 4.2 and whip_cuts == 0:
        scores["cinema_drama"] += 2.5 + (1.0 if guide_has_speech else 0.0)
        scores["doc_verite"] += 1.9 + (0.8 if guide_has_speech else 0.0)

    ranked_ids = sorted(scores.keys(), key=lambda k: -scores[k])
    best_id = ranked_ids[0]
    ar_short = "9:16" if is_vertical else ("2.39:1" if ar > 2.05 else ("1:1" if ar <= 1.18 else "16:9"))
    sp_short = "Speech active" if guide_has_speech else ("Fast cuts" if asl <= 2.4 else "Visual action")
    motif_short = top_labels[0] if top_labels else ""
    auto_reason = "Matched %s cut · %d shot%s (%.1fs pace) · %s%s" % (
        ar_short, n_shots, "" if n_shots == 1 else "s", asl, sp_short,
        (" · " + motif_short) if motif_short else "",
    )

    options = []
    for rank_idx, sid in enumerate(ranked_ids):
        s = SOUND_DESIGN_STYLES_BY_ID[sid]
        options.append({
            "id": sid,
            "rank": rank_idx + 1,
            "recommended": sid == best_id,
            "why": s["tagline"],
        })
    return {
        "recommended_id": best_id,
        "world_era": world_era,
        "reason": auto_reason,
        "options": options,
    }


def apply_design_style_to_session(sess, style_id="auto", mode=None, rec=None):
    """Apply a Sound Design Style's lane mix balance, restraint rules, Track Bus FX, and Mix Console defaults
    to a spotted session (non-destructively so switching styles can always be undone or changed cleanly)."""
    if not isinstance(sess, dict):
        return sess
    rec = rec or recommend_sound_design_style(
        sess.get("video"), sess.get("shots"), cues=sess.get("cues"),
        guide_has_speech=bool(sess.get("guide_has_speech")),
    )
    req = str(style_id or "auto").strip().lower()
    if req == "auto" or req not in SOUND_DESIGN_STYLES_BY_ID:
        chosen_id = rec["recommended_id"]
        eff_mode = "auto"
    else:
        chosen_id = req
        eff_mode = mode or "manual"

    style = SOUND_DESIGN_STYLES_BY_ID[chosen_id]
    prev_id = sess.get("design_style")
    prev_gains = SOUND_DESIGN_STYLES_BY_ID[prev_id]["lane_gains_db"] if prev_id in SOUND_DESIGN_STYLES_BY_ID else {}
    new_gains = style["lane_gains_db"]
    suppress_set = set(style.get("suppress_ids") or ())
    suppress_transitions = (style.get("transitions_mode") == "none")

    for c in (sess.get("cues") or []):
        if not isinstance(c, dict):
            continue
        ln = c.get("lane") or "hits"
        if ln in new_gains or ln in prev_gains:
            delta = float(new_gains.get(ln, 0.0)) - float(prev_gains.get(ln, 0.0))
            if abs(delta) >= 0.05:
                c["gain_db"] = round(max(-36.0, min(12.0, float(c.get("gain_db") if c.get("gain_db") is not None else LANE_META.get(ln, {}).get("default_gain", -6.0)) + delta)), 1)
        if c.get("source") != "manual":
            bid = _cue_bank_id(c)
            should_suppress = (bid in suppress_set) or (suppress_transitions and ln == "transitions")
            if should_suppress and not c.get("muted"):
                c["muted"] = True
                c["style_suppressed"] = True
            elif not should_suppress and c.get("style_suppressed"):
                c["muted"] = False
                c.pop("style_suppressed", None)

    trk_fx = dict(sess.get("track_fx") or {})
    # Clear prior style-seeded track_fx lanes cleanly while preserving custom user presets
    for ln_k in LANE_ORDER:
        cur_f = trk_fx.get(ln_k)
        if isinstance(cur_f, dict) and cur_f.get("_from_style"):
            trk_fx.pop(ln_k, None)
    for ln_k, fx_patch in (style.get("track_fx") or {}).items():
        cur_f = trk_fx.get(ln_k)
        if not isinstance(cur_f, dict) or not FX.has_active_fx(cur_f) or cur_f.get("_from_style"):
            norm_f = FX.normalize_fx_chain(fx_patch)
            norm_f["_from_style"] = chosen_id
            trk_fx[ln_k] = norm_f
    sess["track_fx"] = trk_fx

    mc = dict(sess.get("mix_console") or {})
    for mk, mv in (style.get("mix_console") or {}).items():
        mc[mk] = mv
    sess["mix_console"] = mc

    sess["design_style"] = chosen_id
    sess["design_style_ver"] = 2
    sess["design_style_name"] = style["name"]
    sess["design_style_short"] = style["short_name"]
    sess["design_style_mode"] = eff_mode
    sess["design_style_auto_id"] = rec["recommended_id"]
    sess["design_style_reason"] = rec["reason"] if chosen_id == rec["recommended_id"] else (
        "%s (Auto-match: %s)" % (
            style["tagline"], SOUND_DESIGN_STYLES_BY_ID[rec["recommended_id"]]["short_name"]
        )
    )
    sess["design_style_options"] = rec["options"]
    return sess


def enrich_session_design_style(sess):
    """Populate Sound Design Style intelligence on pre-existing sessions loaded from disk without mutating cue gains."""
    if not isinstance(sess, dict) or not isinstance(sess.get("video"), dict):
        return sess
    if (sess.get("design_style_ver") == 2
            and sess.get("design_style") in SOUND_DESIGN_STYLES_BY_ID
            and sess.get("design_style_reason")
            and isinstance(sess.get("design_style_options"), list)
            and len(sess["design_style_options"]) == len(SOUND_DESIGN_STYLES)):
        return sess
    rec = recommend_sound_design_style(
        sess.get("video"), sess.get("shots"), cues=sess.get("cues"),
        guide_has_speech=bool(sess.get("guide_has_speech")),
    )
    cur_id = sess.get("design_style")
    if cur_id not in SOUND_DESIGN_STYLES_BY_ID:
        cur_id = rec["recommended_id"]
        sess["design_style_mode"] = "auto"
    style = SOUND_DESIGN_STYLES_BY_ID[cur_id]
    sess["design_style"] = cur_id
    sess["design_style_ver"] = 2
    sess["design_style_name"] = style["name"]
    sess["design_style_short"] = style["short_name"]
    sess.setdefault("design_style_mode", "auto")
    sess["design_style_auto_id"] = rec["recommended_id"]
    sess["design_style_reason"] = rec["reason"] if cur_id == rec["recommended_id"] else (
        "%s (Auto-match: %s)" % (
            style["tagline"], SOUND_DESIGN_STYLES_BY_ID[rec["recommended_id"]]["short_name"]
        )
    )
    sess["design_style_options"] = rec["options"]
    return sess


# ------------------------------------------------------------------ Local Vision Model (CLIP-ViT ONNX)
def vision_model_dir(data_root=None):
    if os.environ.get("SFX_VISION_MODELS"):
        return os.environ["SFX_VISION_MODELS"]
    if data_root:
        return os.path.join(data_root, "models", "clip")
    import appdata as A
    return os.path.join(A.data_dir(), "models", "clip")


def vision_model_ready(vdir=None):
    d = vdir or vision_model_dir()
    for f in VISION_REQUIRED:
        p = os.path.join(d, f)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            return False
    return True


def find_vision_model_in(folder):
    if not folder:
        raise ValueError("No folder given.")
    p = os.path.realpath(os.path.abspath(os.path.expanduser(str(folder).strip())))
    if not os.path.isdir(p):
        raise ValueError("That folder isn't there: %s" % folder)
    cands = [p, os.path.dirname(p), os.path.join(p, "clip"), os.path.join(p, "models", "clip")]
    try:
        for sub in sorted(os.listdir(p)):
            sp = os.path.join(p, sub)
            if not sub.startswith(".") and os.path.isdir(sp):
                cands.extend([sp, os.path.join(sp, "clip"), os.path.join(sp, "models", "clip")])
    except OSError:
        pass
    for c in cands:
        if vision_model_ready(c):
            return c
    raise ValueError("That folder doesn't hold the Search FX local vision model (look for tokenizer.json and onnx/vision_model_quantized.onnx).")


class ClipVision(object):
    """Pure-ONNX CLIP-ViT-B/32 visual encoder (~155 MB, MIT license). Caches bank text embeddings to disk so the
    text encoder unloads immediately, and frees the vision session on .close() so idle RAM stays 0 MB."""

    MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32).reshape(1, 3, 1, 1)
    STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32).reshape(1, 3, 1, 1)

    def __init__(self, vdir=None, threads=2):
        self.vdir = vdir or vision_model_dir()
        self.threads = max(1, int(threads or 2))
        self._vs = None
        self._ts = None
        self._tok = None

    def _make_session(self, rel):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = self.threads
        so.inter_op_num_threads = 1
        so.enable_cpu_mem_arena = False
        so.enable_mem_pattern = False
        so.log_severity_level = 3
        return ort.InferenceSession(os.path.join(self.vdir, rel), sess_options=so, providers=["CPUExecutionProvider"])

    def close(self):
        self._vs = None
        self._ts = None
        self._tok = None

    @staticmethod
    def _resize_crop_224(rgb):
        """Fast pure-NumPy bilinear resize (shortest edge -> 224) + 224x224 center crop. Zero PIL/OpenCV needed."""
        h, w = rgb.shape[:2]
        if h <= 0 or w <= 0:
            return np.zeros((224, 224, 3), dtype=np.float32)
        scale = 224.0 / float(min(h, w))
        nh, nw = max(224, int(round(h * scale))), max(224, int(round(w * scale)))
        ys = np.clip((np.arange(nh, dtype=np.float32) + 0.5) * (h / float(nh)) - 0.5, 0, h - 1)
        xs = np.clip((np.arange(nw, dtype=np.float32) + 0.5) * (w / float(nw)) - 0.5, 0, w - 1)
        y0 = np.floor(ys).astype(np.int32)
        x0 = np.floor(xs).astype(np.int32)
        y1 = np.minimum(y0 + 1, h - 1)
        x1 = np.minimum(x0 + 1, w - 1)
        wy = (ys - y0).reshape(nh, 1, 1)
        wx = (xs - x0).reshape(1, nw, 1)
        src = rgb.astype(np.float32)
        top = src[y0][:, x0] * (1.0 - wx) + src[y0][:, x1] * wx
        bot = src[y1][:, x0] * (1.0 - wx) + src[y1][:, x1] * wx
        out = top * (1.0 - wy) + bot * wy
        cy, cx = (nh - 224) // 2, (nw - 224) // 2
        return out[cy:cy + 224, cx:cx + 224]

    def embed_images(self, frames):
        if not frames:
            return np.zeros((0, 512), dtype=np.float32)
        if self._vs is None:
            self._vs = self._make_session("onnx/vision_model_quantized.onnx")
        batch = np.stack([self._resize_crop_224(f) for f in frames], axis=0) / 255.0
        chw = np.transpose(batch, (0, 3, 1, 2)).astype(np.float32)
        pix = (chw - self.MEAN) / self.STD
        out = self._vs.run(None, {"pixel_values": pix})[0].astype(np.float32)
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.maximum(norms, 1e-8)

    def embed_texts(self, texts):
        if not texts:
            return np.zeros((0, 512), dtype=np.float32)
        if self._tok is None:
            from tokenizers import Tokenizer
            self._tok = Tokenizer.from_file(os.path.join(self.vdir, "tokenizer.json"))
            self._tok.enable_padding(pad_id=49407, pad_token="<|endoftext|>")
            self._tok.enable_truncation(max_length=77)
        if self._ts is None:
            self._ts = self._make_session("onnx/text_model_quantized.onnx")
        encs = self._tok.encode_batch(list(texts))
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        feed = {"input_ids": ids}
        in_names = {i.name for i in self._ts.get_inputs()}
        if "attention_mask" in in_names:
            feed["attention_mask"] = np.array([e.attention_mask for e in encs], dtype=np.int64)
        out = self._ts.run(None, feed)[0].astype(np.float32)
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.maximum(norms, 1e-8)

    def bank_vectors(self, include_contrast=False, include_materials=False):
        sig_h = hashlib.sha1()
        for row in SPOT_BANK:
            sig_h.update((row[0] + "|" + row[3] + "\n").encode("utf-8"))
        for cp in VISUAL_CONTRAST_PROMPTS:
            sig_h.update(("CONTRAST|" + cp + "\n").encode("utf-8"))
        for mk, mp in CD.VISUAL_MATERIAL_PROBES:
            sig_h.update(("MAT|" + mk + "|" + mp + "\n").encode("utf-8"))
        try:
            st = os.stat(os.path.join(self.vdir, "onnx/text_model_quantized.onnx"))
            sig_h.update(("%d:%d" % (st.st_size, int(st.st_mtime))).encode("utf-8"))
        except OSError:
            pass
        sig = sig_h.hexdigest()[:16]
        cache_p = os.path.join(self.vdir, "spot_bank_vectors.npz")
        n_b = len(SPOT_BANK)
        n_c = len(VISUAL_CONTRAST_PROMPTS)
        n_m = len(CD.VISUAL_MATERIAL_PROBES)
        n_total = n_b + n_c + n_m
        all_vecs = None
        try:
            if os.path.isfile(cache_p):
                with np.load(cache_p) as z:
                    if str(z["sig"]) == sig and z["vecs"].shape == (n_total, 512):
                        all_vecs = z["vecs"].astype(np.float32)
        except Exception:
            all_vecs = None
        if all_vecs is None:
            prompts = [r[3] for r in SPOT_BANK] + list(VISUAL_CONTRAST_PROMPTS) + [mp for _, mp in CD.VISUAL_MATERIAL_PROBES]
            all_vecs = self.embed_texts(prompts)
            self._ts = None
            self._tok = None
            try:
                tmp = cache_p + ".%d.tmp.npz" % os.getpid()
                np.savez(tmp, sig=np.array(sig), vecs=all_vecs)
                os.replace(tmp, cache_p)
            except Exception:
                pass
        b_vecs = all_vecs[:n_b]
        c_vecs = all_vecs[n_b:n_b + n_c]
        m_vecs = all_vecs[n_b + n_c:]
        if include_contrast and include_materials:
            return b_vecs, c_vecs, m_vecs
        return (b_vecs, c_vecs) if include_contrast else b_vecs


# ------------------------------------------------------------------ Video & Audio Decoding (macOS AVFoundation + ffmpeg)
_AV_CACHE = {}


def _load_avfoundation():
    if _AV_CACHE.get("ready"):
        return _AV_CACHE
    import objc
    import Foundation
    import Quartz
    CMTime = objc.createStructType("CMTime", b"{CMTime=qiIq}", ["value", "timescale", "flags", "epoch"])
    objc.registerMetaDataForSelector(b"AVAsset", b"duration", {"retval": {"type": b"{CMTime=qiIq}"}})
    objc.registerMetaDataForSelector(b"AVAssetImageGenerator", b"copyCGImageAtTime:actualTime:error:", {
        "retval": {"type": b"^{CGImage=}"},
        "arguments": {2: {"type": b"{CMTime=qiIq}"}, 3: {"type": b"o^{CMTime=qiIq}"}, 4: {"type": b"o^@"}},
    })
    objc.registerMetaDataForSelector(b"AVAssetImageGenerator", b"setRequestedTimeToleranceBefore:",
                                     {"arguments": {2: {"type": b"{CMTime=qiIq}"}}})
    objc.registerMetaDataForSelector(b"AVAssetImageGenerator", b"setRequestedTimeToleranceAfter:",
                                     {"arguments": {2: {"type": b"{CMTime=qiIq}"}}})
    av = {}
    objc.loadBundle("AVFoundation", av, bundle_path="/System/Library/Frameworks/AVFoundation.framework", scan_classes=True)
    _AV_CACHE.update(ready=True, av=av, CMTime=CMTime, Foundation=Foundation, Quartz=Quartz)
    return _AV_CACHE


def probe_video(path):
    p = os.path.realpath(os.path.abspath(os.path.expanduser(str(path or "").strip())))
    if not os.path.isfile(p):
        raise ValueError("Video file not found: %s" % path)
    ext = os.path.splitext(p)[1].lower()
    if ext not in VIDEO_EXT:
        raise ValueError("Unsupported video format '%s'. Choose an .mp4, .mov, .m4v, or .webm file." % ext)

    # 1. Native macOS AVFoundation (works on every Mac with zero external tools)
    if sys.platform == "darwin":
        try:
            b = _load_avfoundation()
            asset = b["av"]["AVURLAsset"].URLAssetWithURL_options_(b["Foundation"].NSURL.fileURLWithPath_(p), None)
            dur_cm = asset.duration()
            dur = (dur_cm.value / float(dur_cm.timescale)) if dur_cm.timescale else 0.0
            vtracks = asset.tracksWithMediaType_("vide")
            atracks = asset.tracksWithMediaType_("soun")
            if vtracks and dur > 0:
                tr = vtracks[0]
                sz = tr.naturalSize()
                fps = float(tr.nominalFrameRate() or 24.0)
                if fps <= 1.0 or fps > 240.0:
                    fps = 24.0
                return {
                    "path": p,
                    "name": os.path.basename(p),
                    "stem": os.path.splitext(os.path.basename(p))[0],
                    "duration": round(float(dur), 4),
                    "fps": round(fps, 3),
                    "width": max(16, int(round(sz.width))),
                    "height": max(16, int(round(sz.height))),
                    "has_audio": bool(len(atracks) > 0),
                }
        except Exception:
            pass

    # 2. Fallback: ffprobe / ffmpeg
    ffprobe = find_ffprobe()
    if ffprobe:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
             "-of", "json", p],
            capture_output=True, text=True, timeout=30,
            **L.subproc_kw(),
        )
        if r.returncode == 0:
            d = json.loads(r.stdout or "{}")
            dur = float((d.get("format") or {}).get("duration") or 0.0)
            w, h, fps, has_a = 1920, 1080, 24.0, False
            for st in (d.get("streams") or []):
                if st.get("codec_type") == "video":
                    w = int(st.get("width") or w)
                    h = int(st.get("height") or h)
                    rf = str(st.get("r_frame_rate") or "24/1")
                    if "/" in rf:
                        num, den = rf.split("/", 1)
                        if float(den or 0) > 0:
                            fps = float(num) / float(den)
                elif st.get("codec_type") == "audio":
                    has_a = True
            if dur > 0:
                return {
                    "path": p,
                    "name": os.path.basename(p),
                    "stem": os.path.splitext(os.path.basename(p))[0],
                    "duration": round(dur, 4),
                    "fps": round(fps, 3),
                    "width": w,
                    "height": h,
                    "has_audio": has_a,
                }
    fp_info = L.probe_media_via_ffmpeg(p)
    if fp_info and fp_info.get("duration", 0) > 0:
        return {
            "path": p,
            "name": os.path.basename(p),
            "stem": os.path.splitext(os.path.basename(p))[0],
            "duration": round(float(fp_info["duration"]), 4),
            "fps": round(float(fp_info.get("fps") or 24.0), 3),
            "width": max(16, int(fp_info.get("width") or 1920)),
            "height": max(16, int(fp_info.get("height") or 1080)),
            "has_audio": bool(fp_info.get("has_audio")),
        }
    raise RuntimeError("Couldn't read video details from %s." % os.path.basename(p))


def _decode_frames_at_times(path, times, max_dim=256):
    """Decode exact RGB frames at the requested timestamps (seconds). Uses AVFoundation on macOS, else ffmpeg."""
    if not times:
        return []
    if sys.platform == "darwin":
        try:
            b = _load_avfoundation()
            CMTime, Quartz, Foundation = b["CMTime"], b["Quartz"], b["Foundation"]
            asset = b["av"]["AVURLAsset"].URLAssetWithURL_options_(Foundation.NSURL.fileURLWithPath_(path), None)
            gen = b["av"]["AVAssetImageGenerator"].assetImageGeneratorWithAsset_(asset)
            gen.setAppliesPreferredTrackTransform_(True)
            gen.setMaximumSize_(Foundation.NSMakeSize(max_dim, max_dim))
            tol = CMTime(int(0.04 * 600), 600, 1, 0)
            gen.setRequestedTimeToleranceBefore_(tol)
            gen.setRequestedTimeToleranceAfter_(tol)
            cs = Quartz.CGColorSpaceCreateDeviceRGB()
            flags = Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big
            out = []
            for t in times:
                cg, _, _ = gen.copyCGImageAtTime_actualTime_error_(CMTime(max(0, int(round(t * 600))), 600, 1, 0), None, None)
                if not cg:
                    out.append(out[-1].copy() if out else np.zeros((max_dim, max_dim, 3), dtype=np.uint8))
                    continue
                w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
                buf = bytearray(h * w * 4)
                ctx = Quartz.CGBitmapContextCreate(buf, w, h, 8, w * 4, cs, flags)
                Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cg)
                arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)[:, :, :3].copy()
                out.append(arr)
            return out
        except Exception:
            pass

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        out = []
        for t in times:
            r2 = subprocess.run(
                [ffmpeg, "-v", "error", "-ss", "%.3f" % max(0.0, t), "-i", path, "-frames:v", "1",
                 "-vf", "scale=224:224", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                capture_output=True, timeout=30,
                **L.subproc_kw(),
            )
            if len(r2.stdout) == 224 * 224 * 3:
                out.append(np.frombuffer(r2.stdout, dtype=np.uint8).reshape(224, 224, 3).copy())
            else:
                out.append(np.zeros((224, 224, 3), dtype=np.uint8))
        return out
    raise RuntimeError("No video frame decoder available.")


def _rgb_to_jpeg_b64(rgb, quality=0.72):
    """Encode an (H, W, 3) uint8 RGB array to base64 JPEG using macOS Quartz ImageIO or bundled ffmpeg (zero Pillow needed)."""
    if sys.platform == "darwin":
        try:
            import Foundation
            import Quartz
            h, w = rgb.shape[:2]
            rgba = np.zeros((h, w, 4), dtype=np.uint8)
            rgba[:, :, :3] = rgb
            rgba[:, :, 3] = 255
            raw = rgba.tobytes()
            prov = Quartz.CGDataProviderCreateWithData(None, raw, len(raw), None)
            cs = Quartz.CGColorSpaceCreateDeviceRGB()
            flags = Quartz.kCGImageAlphaPremultipliedLast | Quartz.kCGBitmapByteOrder32Big
            cg = Quartz.CGImageCreate(w, h, 8, 32, w * 4, cs, flags, prov, None, False, Quartz.kCGRenderingIntentDefault)
            data = Foundation.NSMutableData.data()
            dest = Quartz.CGImageDestinationCreateWithData(data, "public.jpeg", 1, None)
            Quartz.CGImageDestinationAddImage(dest, cg, {Quartz.kCGImageDestinationLossyCompressionQuality: quality})
            if Quartz.CGImageDestinationFinalize(dest):
                return base64.b64encode(bytes(data)).decode("ascii")
        except Exception:
            pass
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        try:
            h, w = rgb.shape[:2]
            qv = max(2, min(15, int(round((1.0 - float(quality)) * 20.0)) + 2))
            r = subprocess.run(
                [ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (w, h),
                 "-i", "pipe:0", "-frames:v", "1", "-q:v", str(qv), "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
                input=np.ascontiguousarray(rgb, dtype=np.uint8).tobytes(),
                capture_output=True, timeout=15,
                **L.subproc_kw(),
            )
            if r.returncode == 0 and r.stdout[:2] == b"\xff\xd8":
                return base64.b64encode(r.stdout).decode("ascii")
        except Exception:
            pass
    return ""


def scan_cuts_and_motion(path, info, progress=None):
    """Scan video at ~10-12 fps to locate frame-accurate scene cuts, visual impact spikes, and whip-pans."""
    dur = float(info["duration"])
    sample_fps = 12.0 if dur <= 120.0 else (8.0 if dur <= 360.0 else 5.0)
    sw, sh = 160, 90
    frames = None
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        try:
            r = subprocess.run(
                [ffmpeg, "-v", "error", "-i", path, "-vf", "fps=%.2f,scale=%d:%d" % (sample_fps, sw, sh),
                 "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                capture_output=True, timeout=120,
                **L.subproc_kw(),
            )
            frame_bytes = sw * sh * 3
            n = len(r.stdout) // frame_bytes
            if n >= 2:
                frames = np.frombuffer(r.stdout[:n * frame_bytes], dtype=np.uint8).reshape(n, sh, sw, 3)
        except Exception:
            frames = None

    if frames is None:
        # Pure macOS AVFoundation fallback (works without ffmpeg!)
        n_est = max(4, min(900, int(round(dur * min(sample_fps, 6.0)))))
        sample_fps = n_est / max(0.2, dur)
        ts = [min(dur - 0.02, i / sample_fps) for i in range(n_est)]
        decoded = []
        for idx, chunk_start in enumerate(range(0, len(ts), 24)):
            sub = _decode_frames_at_times(path, ts[chunk_start:chunk_start + 24], max_dim=160)
            for arr in sub:
                # Quick nearest-neighbor downsample to 90x160 for uniform motion math
                ah, aw = arr.shape[:2]
                yi = np.linspace(0, ah - 1, sh).astype(np.int32)
                xi = np.linspace(0, aw - 1, sw).astype(np.int32)
                decoded.append(arr[yi][:, xi])
            if progress:
                progress("scan", min(len(ts), chunk_start + 24), len(ts))
        frames = np.stack(decoded, axis=0) if decoded else np.zeros((2, sh, sw, 3), dtype=np.uint8)

    n = len(frames)
    dt = dur / float(max(1, n))
    f32 = frames.astype(np.float32)

    # Color histogram difference per frame (robust scene-cut signal) + center-weighted pixel motion
    # Partition into 4x4 spatial color blocks -> 48 numbers per frame
    bh, bw = sh // 3, sw // 4
    blocks = f32[:, :bh * 3, :bw * 4, :].reshape(n, 3, bh, 4, bw, 3).mean(axis=(2, 4))  # (n, 3, 4, 3)
    block_diff = np.abs(blocks[1:] - blocks[:-1]).mean(axis=(1, 2, 3))  # (n-1,)

    # Center-weighted pixel motion (foreground action spikes)
    wy = np.hanning(sh).reshape(1, sh, 1, 1) * 0.7 + 0.3
    wx = np.hanning(sw).reshape(1, 1, sw, 1) * 0.7 + 0.3
    pix_diff = (np.abs(f32[1:] - f32[:-1]) * wy * wx).mean(axis=(1, 2, 3))
    luma = f32.mean(axis=(1, 2, 3))
    luma_jump = np.abs(luma[1:] - luma[:-1])

    # Scene cuts: sharp spikes in block_diff well above local rolling median, ignoring brief 1-4 frame flashes
    # (lightning, gunshots, explosions) where the shot returns to the same composition right after the flash!
    med = float(np.median(block_diff)) if len(block_diff) else 0.0
    cut_thresh = max(24.0, med * 3.8)
    min_shot_frames = max(2, int(round(0.55 / max(0.02, dt))))
    flash_lookahead = max(2, int(round(0.25 / max(0.02, dt))))
    cut_idxs = [0]
    for i in range(1, len(block_diff)):
        score = float(block_diff[i])
        prev_s = float(block_diff[i - 1])
        next_s = float(block_diff[i + 1]) if i + 1 < len(block_diff) else 0.0
        if score >= cut_thresh and score >= prev_s and score >= next_s:
            pre_idx = max(0, i - 1)
            post_idx = min(n - 1, i + 1 + flash_lookahead)
            sustained_diff = float(np.abs(blocks[post_idx] - blocks[pre_idx]).mean())
            if sustained_diff < cut_thresh * 0.55:
                continue  # transient flash inside the same shot -> keep as an impact peak, not a cut!
            if (i + 1) - cut_idxs[-1] >= min_shot_frames:
                cut_idxs.append(i + 1)
    if n - cut_idxs[-1] < max(1, min_shot_frames // 2) and len(cut_idxs) > 1:
        cut_idxs.pop()

    # Snap cut timestamps to exact video frame grid
    vid_fps = float(info.get("fps") or 24.0)
    shots = []
    for s_idx, f0 in enumerate(cut_idxs):
        f1 = cut_idxs[s_idx + 1] if (s_idx + 1 < len(cut_idxs)) else n
        t0 = 0.0 if s_idx == 0 else round(round((f0 * dt) * vid_fps) / vid_fps, 4)
        t1 = dur if (s_idx + 1 == len(cut_idxs)) else round(round((f1 * dt) * vid_fps) / vid_fps, 4)
        if t1 <= t0 + 0.15:
            continue
        # Find top motion/flash peak INSIDE this shot (excluding the 1st/last cut transition frame)
        inner_lo = min(f1 - 1, f0 + 1)
        inner_hi = max(inner_lo, f1 - 2)
        peak_t = round((t0 + t1) * 0.5, 4)
        peak_strength = 0.0
        mean_motion = 0.0
        whip_transition = False
        if inner_hi > inner_lo and inner_hi <= len(pix_diff):
            seg = pix_diff[inner_lo:inner_hi] + 0.5 * luma_jump[inner_lo:inner_hi]
            if len(seg):
                rel_k = int(np.argmax(seg))
                local_med = float(np.median(seg))
                peak_val = float(seg[rel_k])
                peak_strength = round(peak_val / max(3.5, local_med + 2.0), 3)
                mean_motion = round(float(pix_diff[inner_lo:inner_hi].mean()), 3)
                raw_pt = (inner_lo + rel_k + 0.5) * dt
                peak_t = round(min(t1 - 0.04, max(t0 + 0.04, round(raw_pt * vid_fps) / vid_fps)), 4)
        if f0 > 0 and f0 - 1 < len(pix_diff):
            # High pre-cut motion blur / whip pan right into the cut
            pre = float(pix_diff[max(0, f0 - 2):min(len(pix_diff), f0)].mean()) if f0 >= 2 else 0.0
            whip_transition = bool(pre > max(16.0, med * 2.4))
        shots.append({
            "shot": len(shots) + 1,
            "start": t0,
            "end": t1,
            "mid": round((t0 + t1) * 0.5, 4),
            "peak_t": peak_t,
            "peak_strength": peak_strength,
            "mean_motion": mean_motion,
            "whip_in": whip_transition,
        })
    if not shots:
        shots = [{"shot": 1, "start": 0.0, "end": dur, "mid": round(dur * 0.5, 4),
                  "peak_t": round(dur * 0.5, 4), "peak_strength": 1.0, "mean_motion": 4.0, "whip_in": False}]
    return shots


def analyze_guide_audio(path, info):
    """Extract 16 kHz scratch audio envelope, speech-active mask (so SFX stay out of dialogue's way),
    and sharp on-set acoustic transients (for ±1-frame hit snapping)."""
    dur = float(info["duration"])
    n_bins = max(1, int(math.ceil(dur / 0.025)))
    empty = {"has_audio": False, "speech_bins": np.zeros(n_bins, dtype=bool), "transients": []}
    if not info.get("has_audio") or sf is None:
        return empty
    tmp_wav = os.path.join(tempfile.gettempdir(), "sfx-spot-guide-%d.wav" % os.getpid())
    pcm = None
    sr = 16000
    try:
        if os.path.exists("/usr/bin/afconvert"):
            rc = subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", path, tmp_wav],
                                capture_output=True, timeout=45)
            if rc.returncode == 0 and os.path.isfile(tmp_wav):
                pcm, sr = sf.read(tmp_wav, dtype="float32")
        ffmpeg_bin = find_ffmpeg()
        if pcm is None and ffmpeg_bin:
            rc = subprocess.run([ffmpeg_bin, "-y", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000", tmp_wav],
                                capture_output=True, timeout=45, **L.subproc_kw())
            if rc.returncode == 0 and os.path.isfile(tmp_wav):
                pcm, sr = sf.read(tmp_wav, dtype="float32")
    except Exception:
        pcm = None
    finally:
        try:
            if os.path.exists(tmp_wav):
                os.remove(tmp_wav)
        except OSError:
            pass

    if pcm is None or len(pcm) < 400:
        return empty
    if pcm.ndim > 1:
        pcm = pcm.mean(axis=1)

    hop = max(1, int(round(sr * 0.025)))
    n_frames = len(pcm) // hop
    if n_frames < 2:
        return empty
    win = pcm[:n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt(np.mean(win * win, axis=1) + 1e-12)
    db = 20.0 * np.log10(np.maximum(rms, 1e-6))

    # Speech-band energy ratio (300 - 3400 Hz) + sustained cadence -> dialogue mask
    spec = np.abs(np.fft.rfft(win, axis=1))
    freqs = np.fft.rfftfreq(hop, d=1.0 / sr)
    speech_band = (freqs >= 300.0) & (freqs <= 3400.0)
    tot_e = np.sum(spec * spec, axis=1) + 1e-9
    sp_ratio = np.sum(spec[:, speech_band] ** 2, axis=1) / tot_e
    noise_floor = float(np.percentile(db, 25))
    active = (db > max(-42.0, noise_floor + 7.0)) & (sp_ratio > 0.48)
    # Smooth dialogue mask over ~250ms windows
    kernel = np.ones(9, dtype=np.float32) / 9.0
    speech_bins = np.convolve(active.astype(np.float32), kernel, mode="same") > 0.4

    # Sharp acoustic transients (sudden >8 dB onset jump within 25-50ms)
    onset = np.maximum(0.0, db[1:] - db[:-1])
    transients = []
    vid_fps = float(info.get("fps") or 24.0)
    for k in range(1, len(onset) - 1):
        if onset[k] >= 8.5 and db[k + 1] >= max(-34.0, noise_floor + 10.0):
            if onset[k] >= onset[k - 1] and onset[k] >= onset[k + 1]:
                t_sec = round(round(((k + 1) * 0.025) * vid_fps) / vid_fps, 4)
                if not transients or (t_sec - transients[-1]) >= 0.22:
                    transients.append(t_sec)
    return {"has_audio": True, "speech_bins": speech_bins, "transients": transients}


def _snap_to_guide_transient(t_hit, transients, max_dist=0.16):
    if not transients:
        return t_hit
    best = min(transients, key=lambda x: abs(x - t_hit))
    return best if abs(best - t_hit) <= max_dist else t_hit


def _speech_overlap(speech_bins, t0, t1):
    if speech_bins is None or not len(speech_bins):
        return 0.0
    i0 = max(0, min(len(speech_bins) - 1, int(t0 / 0.025)))
    i1 = max(i0 + 1, min(len(speech_bins), int(math.ceil(t1 / 0.025))))
    return float(speech_bins[i0:i1].mean())


# ------------------------------------------------------------------ Spotting Planners (Local CLIP-ViT & Optional Gemini Turbo)
def _plan_cues_local_clip(path, info, shots, guide, density="balanced", design_style="auto", vdir=None, progress=None):
    """100% offline visual spotting using CLIP-ViT-B/32 ONNX + 24/30fps cut & motion-peak timing + Sound Design Style steering."""
    dur = float(info["duration"])
    vid_fps = float(info.get("fps") or 24.0)
    # Sample 2 keyframes per shot: shot midpoint (scene/ambience/foley) + motion peak (spot action/impact)
    times = []
    shot_frame_map = []
    for sh in shots:
        i_mid = len(times)
        times.append(sh["mid"])
        if abs(sh["peak_t"] - sh["mid"]) >= 0.25 and (sh["end"] - sh["start"]) >= 0.8:
            i_pk = len(times)
            times.append(sh["peak_t"])
        else:
            i_pk = i_mid
        shot_frame_map.append((i_mid, i_pk))

    if progress:
        progress("vision", 0, len(times))
    frames = _decode_frames_at_times(path, times, max_dim=256)
    clip = ClipVision(vdir=vdir)
    try:
        bank_vecs, contrast_vecs, mat_vecs = clip.bank_vectors(include_contrast=True, include_materials=True)
        img_vecs = clip.embed_images(frames)
    finally:
        clip.close()
    if progress:
        progress("vision", len(times), len(times))

    raw_sims = img_vecs @ bank_vecs.T  # (N_frames, N_bank)
    contrast_sims = img_vecs @ contrast_vecs.T  # (N_frames, 4): [portrait_talk, standing_idle, static_scenery, title_slate]
    mat_sims = img_vecs @ mat_vecs.T  # (N_frames, N_materials)
    has_speech = bool(guide["has_audio"] and guide["speech_bins"].any())
    rec = recommend_sound_design_style(info, shots, sims=raw_sims, guide_has_speech=has_speech)
    world_era = rec.get("world_era") or "contemporary"
    chosen_id = rec["recommended_id"] if (not design_style or design_style == "auto" or design_style not in SOUND_DESIGN_STYLES_BY_ID) else design_style
    style = SOUND_DESIGN_STYLES_BY_ID[chosen_id]
    boost_set = set(style.get("boost_ids") or ())
    suppress_set = set(style.get("suppress_ids") or ())
    if world_era == "period_mythic":
        suppress_set = suppress_set | {
            "amb_city_day", "amb_city_night", "amb_office_tech", "amb_scifi_ship", "amb_industrial",
            "hit_gunshot", "hit_car_crash", "hit_ui_click", "fol_car_drive", "fol_motorcycle", "fol_typing_keys",
        }
        style_excl = list(dict.fromkeys(list(style.get("exclude_terms") or ()) + list(PERIOD_ERA_BANS)))
    else:
        style_excl = list(style.get("exclude_terms") or ())

    # Steer visual-to-sound similarity matrix using the active Sound Design Style's boost & restraint rules
    sims = raw_sims.copy()
    for k_b, row_b in enumerate(SPOT_BANK):
        if row_b[0] in boost_set:
            sims[:, k_b] += 0.032
        elif row_b[0] in suppress_set:
            sims[:, k_b] -= 0.160

    idx_by_lane = {ln: [k for k, r in enumerate(SPOT_BANK) if r[2] == ln and r[0] not in suppress_set] for ln in LANE_ORDER}
    for ln in LANE_ORDER:
        if not idx_by_lane[ln]:
            idx_by_lane[ln] = [k for k, r in enumerate(SPOT_BANK) if r[2] == ln]

    min_peak = {"sparse": 1.85, "balanced": 1.38, "rich": 1.08}.get(density, 1.38)
    foley_min_sim = {"sparse": 0.262, "balanced": 0.240, "rich": 0.222}.get(density, 0.240)
    hit_min_sim = {"sparse": 0.244, "balanced": 0.222, "rich": 0.204}.get(density, 0.222)
    locomotion_ids = {"fol_walk_stone", "fol_barefoot_dirt", "fol_run_chase", "fol_walk_snow", "fol_horse_ride"}

    def _shot_visual_context(frame_idx, sh_obj):
        top_amb = sorted(idx_by_lane["ambience"], key=lambda j: -float(sims[frame_idx, j]))[:2]
        env_tags = [SPOT_BANK[j][1] for j in top_amb]
        mat_order = sorted(range(len(CD.VISUAL_MATERIAL_PROBES)), key=lambda j: -float(mat_sims[frame_idx, j]))
        mat_tags = [CD.VISUAL_MATERIAL_PROBES[j][0] for j in mat_order[:2] if float(mat_sims[frame_idx, j]) >= 0.215]
        ps = float(sh_obj.get("peak_strength") or 0.0)
        mm = float(sh_obj.get("mean_motion") or 0.0)
        mot_lbl = "explosive" if ps >= 2.1 else ("kinetic" if (ps >= 1.45 or mm >= 8.5) else ("measured" if mm >= 4.0 else "still"))
        is_cu = bool(float(contrast_sims[frame_idx, 0]) >= 0.248)
        return {
            "env": env_tags,
            "materials": mat_tags,
            "motion": mot_lbl,
            "framing": "close-up" if is_cu else "medium/wide",
            "shot_dur": round(float(sh_obj["end"] - sh_obj["start"]), 2),
            "world_era": world_era,
        }

    cues = []
    # 1. AMBIENCE (Continuity-Glue Rule from cinematic-director/references/sound-and-dialogue.md):
    # Lay coherent unbroken scene beds (>= 7.5s on multi-shot cuts), absorbing brief cutaways instead of flipping every 1.8s,
    # and crossfade with 0.45s J-cut pre-laps across real scene location changes.
    raw_amb = []
    for s_i, sh in enumerate(shots):
        i_mid, _ = shot_frame_map[s_i]
        cand_idxs = idx_by_lane["ambience"]
        best_k = cand_idxs[int(np.argmax(sims[i_mid, cand_idxs]))]
        row = SPOT_BANK[best_k]
        sc = float(sims[i_mid, best_k])
        raw_amb.append({
            "cid": row[0], "label": row[1], "query": row[4], "shape": row[5],
            "gain_db": row[6], "start": sh["start"], "end": sh["end"], "score": sc,
            "ctx": _shot_visual_context(i_mid, sh),
        })

    # Smooth out isolated 1-shot cutaway flickers (< 4.8s) inside a continuing scene
    amb_runs = []
    hold_thresh = 7.5 if dur >= 16.0 else max(1.8, dur * 0.35)
    for idx_a, item_a in enumerate(raw_amb):
        if not amb_runs:
            amb_runs.append(dict(item_a))
            continue
        prev_a = amb_runs[-1]
        seg_len = item_a["end"] - item_a["start"]
        prev_len = prev_a["end"] - prev_a["start"]
        next_same_as_prev = (idx_a + 1 < len(raw_amb) and raw_amb[idx_a + 1]["cid"] == prev_a["cid"])
        weak_shift = (item_a["score"] - prev_a["score"]) < 0.055
        if (item_a["cid"] == prev_a["cid"]
                or (seg_len < 4.8 and (next_same_as_prev or weak_shift))
                or (prev_len < hold_thresh and weak_shift)):
            prev_a["end"] = item_a["end"]
            prev_a["score"] = max(prev_a["score"], item_a["score"])
        else:
            amb_runs.append(dict(item_a))

    # Consolidate remaining isolated middle ambience islands (< 5.5s on multi-shot episodes >= 12s) into their stronger adjacent scene bed
    if dur >= 12.0 and len(amb_runs) >= 3:
        cleaned_amb = [amb_runs[0]]
        for k_a in range(1, len(amb_runs) - 1):
            cur_a = amb_runs[k_a]
            nxt_a = amb_runs[k_a + 1]
            prv_a = cleaned_amb[-1]
            if (cur_a["end"] - cur_a["start"]) < 5.5:
                if prv_a["cid"] == nxt_a["cid"] or prv_a["score"] >= nxt_a["score"] - 0.015:
                    prv_a["end"] = cur_a["end"]
                    continue
                else:
                    nxt_a["start"] = cur_a["start"]
                    continue
            if cur_a["cid"] == prv_a["cid"]:
                prv_a["end"] = cur_a["end"]
                prv_a["score"] = max(prv_a["score"], cur_a["score"])
            else:
                cleaned_amb.append(cur_a)
        last_a = amb_runs[-1]
        if last_a["cid"] == cleaned_amb[-1]["cid"]:
            cleaned_amb[-1]["end"] = last_a["end"]
        else:
            cleaned_amb.append(last_a)
        amb_runs = cleaned_amb

    # Merge a trailing tiny orphan ambience tail (< 4.5s) into the preceding scene bed
    if len(amb_runs) >= 2 and (amb_runs[-1]["end"] - amb_runs[-1]["start"]) < min(4.5, dur * 0.25):
        amb_runs[-2]["end"] = amb_runs[-1]["end"]
        amb_runs.pop()

    for r_idx, run in enumerate(amb_runs):
        # J-cut pre-lap (0.45s before picture cut) & L-cut crossfade tail (0.50s past cut) at real location boundaries
        amb_start = max(0.0, run["start"] - (0.45 if r_idx > 0 else 0.0))
        amb_end = min(dur, run["end"] + (0.50 if r_idx + 1 < len(amb_runs) else 0.0))
        sp_ov = _speech_overlap(guide["speech_bins"], amb_start, amb_end)
        gain = round(run["gain_db"] - (3.5 if sp_ov > 0.32 else 0.0), 1)
        cues.append({
            "bank_id": run["cid"],
            "lane": "ambience",
            "start": round(amb_start, 4),
            "hit": round(amb_start, 4),
            "end": round(amb_end, 4),
            "fade_in": 0.48 if r_idx > 0 else 0.20,
            "fade_out": 0.55 if r_idx + 1 < len(amb_runs) else 0.30,
            "label": run["label"],
            "query": run["query"],
            "shape": run["shape"],
            "gain_db": gain,
            "confidence": round(run["score"], 3),
            "source": "local_vision",
            "exclude_terms": style_excl,
            "world_era": world_era,
            "shot_context": run.get("ctx") or {"world_era": world_era},
        })

    # Identify top Climax Strikes for Silence Engineering ("Breath Before the Strike", sound-and-dialogue.md)
    climax_strike_times = []
    for sh_cand in sorted(shots, key=lambda x: -float(x.get("peak_strength") or 0.0)):
        if float(sh_cand.get("peak_strength") or 0.0) < 2.20:
            break
        pt = _snap_to_guide_transient(sh_cand["peak_t"], guide["transients"])
        if pt >= 1.2 and all(abs(pt - prev_ct) >= 16.0 for prev_ct in climax_strike_times):
            climax_strike_times.append(pt)
            if len(climax_strike_times) >= max(1, int(dur // 22) + 1):
                break

    # 2. IMPACTS / HITS & FOLEY & TRANSITIONS per shot
    tr_mode = style.get("transitions_mode") or "normal"
    last_hit_t = -99.0
    last_loco_end = -99.0
    consec_loco = 0
    for s_i, sh in enumerate(shots):
        i_mid, i_pk = shot_frame_map[s_i]
        shot_dur = sh["end"] - sh["start"]
        s_ctx = _shot_visual_context(i_pk, sh)
        portrait_sim = float(contrast_sims[i_mid, 0])
        idle_sim = float(max(contrast_sims[i_mid, 1], contrast_sims[i_mid, 2]))
        slate_sim = float(contrast_sims[i_mid, 3])
        mm = float(sh.get("mean_motion") or 0.0)

        # Transition whoosh / riser at cut boundary when genuine whip-pan motion detected (steered by Design Style!)
        want_tr = False
        if tr_mode != "none" and s_i > 0:
            if sh["whip_in"]:
                want_tr = True
            elif density == "rich" and shot_dur <= 2.1 and s_i % 2 == 1:
                want_tr = True
            elif tr_mode == "rich" and shot_dur <= 1.75 and mm >= 6.0 and s_i % 3 == 1:
                want_tr = True
        if want_tr:
            t_cut = sh["start"]
            tr_idxs = idx_by_lane["transitions"]
            tk = tr_idxs[int(np.argmax(sims[i_mid, tr_idxs]))]
            trow = SPOT_BANK[tk]
            is_riser_tr = (trow[0] == "trn_riser_tense" or trow[5] == "evolving")
            cues.append({
                "bank_id": trow[0],
                "lane": "transitions",
                "start": round(max(0.0, t_cut - (1.45 if is_riser_tr else 0.35)), 4),
                "hit": round(t_cut, 4),
                "end": round(min(dur, t_cut + (0.12 if is_riser_tr else 0.72)), 4),
                "label": trow[1],
                "query": trow[4],
                "shape": trow[5],
                "gain_db": trow[6],
                "confidence": round(float(sims[i_mid, tk]), 3),
                "source": "local_vision",
                "exclude_terms": style_excl,
                "world_era": world_era,
                "shot_context": s_ctx,
            })

        # Spot Impact Hit at frame-exact motion peak (snapped to guide audio transient if within 160ms!)
        # Apply contrastive portrait/idle/slate guard so fast head turns in dialogue close-ups don't spam weapon clashes or gongs.
        hit_idxs = idx_by_lane["hits"]
        hk = hit_idxs[int(np.argmax(sims[i_pk, hit_idxs]))]
        h_sim = float(sims[i_pk, hk])
        hrow = SPOT_BANK[hk]
        pk_portrait = float(contrast_sims[i_pk, 0])
        pk_idle = float(max(contrast_sims[i_pk, 1], contrast_sims[i_pk, 2]))
        pk_slate = float(contrast_sims[i_pk, 3])
        has_guide_hit = bool(guide["transients"] and min(abs(sh["peak_t"] - gt) for gt in guide["transients"]) <= 0.15)
        t_hit = _snap_to_guide_transient(sh["peak_t"], guide["transients"])
        portrait_blocked = (
            not has_guide_hit
            and sh["peak_strength"] < (min_peak + 0.65)
            and (
                (pk_slate > h_sim + 0.015 and hrow[0] not in ("hit_dramatic_boom", "hit_ui_click"))
                or pk_portrait > h_sim + 0.014
                or pk_idle > h_sim + 0.018
            )
        )
        strong_motion = (sh["peak_strength"] >= min_peak) and not portrait_blocked
        strong_visual = (not portrait_blocked and h_sim >= (hit_min_sim + 0.028) and (h_sim - pk_portrait) >= -0.004)
        if (strong_motion and h_sim >= hit_min_sim) or strong_visual:
            if (t_hit - last_hit_t) >= 0.48:
                sp_ov = _speech_overlap(guide["speech_bins"], max(0.0, t_hit - 0.15), min(dur, t_hit + 0.4))
                if not (sp_ov > 0.72 and not strong_motion):
                    is_climax = any(abs(t_hit - ct) <= 0.12 for ct in climax_strike_times)
                    last_hit_t = t_hit
                    cues.append({
                        "bank_id": hrow[0],
                        "lane": "hits",
                        "start": round(max(0.0, t_hit - 0.25), 4),
                        "hit": round(t_hit, 4),
                        "end": round(min(dur, t_hit + (2.2 if is_climax else 1.75)), 4),
                        "label": hrow[1],
                        "query": hrow[4],
                        "shape": hrow[5],
                        "gain_db": round(hrow[6] + (1.2 if is_climax else 0.0) - (2.5 if sp_ov > 0.4 else 0.0), 1),
                        "confidence": round(h_sim, 3),
                        "hero_climax": is_climax,
                        "source": "local_vision",
                        "exclude_terms": style_excl,
                        "world_era": world_era,
                        "shot_context": s_ctx,
                    })

        # Foley / Movement cue: Contrastive CLIP + physical motion gate prevents spamming Running Footsteps on static close-ups!
        fol_order = sorted(idx_by_lane["foley"], key=lambda j: -float(sims[i_mid, j]))
        chosen_fol = None
        for fk in fol_order[:3]:
            frow = SPOT_BANK[fk]
            f_sim = float(sims[i_mid, fk])
            if f_sim < foley_min_sim or slate_sim > f_sim + 0.02:
                continue
            fid = frow[0]
            if fid in locomotion_ids:
                # Locomotion (walking/running/galloping) requires real body motion AND non-portrait framing!
                need_mm = 7.2 if fid == "fol_run_chase" else 4.2
                need_pk = 1.45 if fid == "fol_run_chase" else 1.12
                if portrait_sim > f_sim - 0.004 or idle_sim > f_sim + 0.008:
                    continue
                if mm < need_mm and sh["peak_strength"] < need_pk:
                    continue
                if consec_loco >= 2 and (sh["start"] - last_loco_end) <= 0.5:
                    continue  # avoid wall-to-wall non-stop footstep loops across 3+ consecutive cuts
            else:
                # Object / cloth / handling foley still needs slight movement or clear visual dominance over empty scenery
                if idle_sim > f_sim + 0.018 and mm < 2.5:
                    continue
            chosen_fol = (fk, frow, f_sim)
            break

        if chosen_fol is not None and shot_dur >= 0.95:
            fk, frow, f_sim = chosen_fol
            sp_ov = _speech_overlap(guide["speech_bins"], sh["start"], sh["end"])
            f_start = sh["start"]
            f_end = min(sh["end"], sh["start"] + min(shot_dur, 4.8))
            # Silence Engineering: leave a 0.42s quiet breath right before any climax hero strike!
            for ct in climax_strike_times:
                if f_start < ct <= f_end + 0.15 and (ct - 0.42) > f_start + 0.5:
                    f_end = round(ct - 0.42, 4)
                elif (ct - 0.45) <= f_start < ct:
                    f_start = min(f_end, round(ct + 0.25, 4))
            if (f_end - f_start) >= 0.65:
                if frow[0] in locomotion_ids:
                    consec_loco = (consec_loco + 1) if (sh["start"] - last_loco_end) <= 0.5 else 1
                    last_loco_end = sh["end"]
                else:
                    consec_loco = 0
                t_fhit = round(round((f_start + 0.10) * vid_fps) / vid_fps, 4)
                cues.append({
                    "bank_id": frow[0],
                    "lane": "foley",
                    "start": round(f_start, 4),
                    "hit": min(round(f_end, 4), t_fhit),
                    "end": round(f_end, 4),
                    "label": frow[1],
                    "query": frow[4],
                    "shape": frow[5],
                    "gain_db": round(frow[6] - (3.0 if sp_ov > 0.38 else 0.0), 1),
                    "confidence": round(f_sim, 3),
                    "source": "local_vision",
                    "exclude_terms": style_excl,
                    "world_era": world_era,
                    "shot_context": _shot_visual_context(i_mid, sh),
                })
        else:
            consec_loco = 0

    return sorted(cues, key=lambda c: (c["hit"], LANE_ORDER.index(c["lane"]))), rec


def _plan_cues_gemini_turbo(path, info, shots, guide, api_key, density="balanced", design_style="auto", progress=None):
    """Optional free-tier Gemini Flash scene spotter anchored to our exact 24/30fps cut & motion-peak timestamps."""
    dur = float(info["duration"])
    sample_shots = shots[:24]  # cap keyframes cleanly so payload stays fast & compact
    times = [sh["peak_t"] if sh["peak_strength"] >= 1.35 else sh["mid"] for sh in sample_shots]
    frames = _decode_frames_at_times(path, times, max_dim=384)
    parts = []
    shot_lines = []
    for sh, fr, ts in zip(sample_shots, frames, times):
        b64 = _rgb_to_jpeg_b64(fr, quality=0.70)
        shot_lines.append("Shot %d: %.2fs - %.2fs (motion peak at %.2fs, whip_cut=%s)" % (
            sh["shot"], sh["start"], sh["end"], sh["peak_t"], "yes" if sh["whip_in"] else "no"))
        if b64:
            parts.append({"text": "Keyframe for Shot %d at %.2fs:" % (sh["shot"], ts)})
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

    style_note = ""
    if design_style and design_style in SOUND_DESIGN_STYLES_BY_ID:
        st_obj = SOUND_DESIGN_STYLES_BY_ID[design_style]
        style_note = (
            "\nActive Sound Design Style: %s (%s).\n- Lead sound layer: %s\n- Restraint / avoid: %s\n- Pacing rule: %s\n"
            % (st_obj["name"], st_obj["tagline"], st_obj["lead_layer"], st_obj["restraint_rule"], st_obj["pacing_rule"])
        )

    cue_budget = {"sparse": "4 to 8", "balanced": "6 to 16", "rich": "10 to 24"}.get(density, "6 to 16")
    prompt = (
        "You are a Hollywood supervising sound editor spotting sound effects for a %.2fs video (%.2f fps).\n"
        "%sExact frame-detected shots and motion peaks:\n%s\n\n"
        "Return ONLY valid JSON with key \"cues\" containing %s sound effect cues across these 4 lanes:\n"
        "- \"ambience\": continuous room tone or environment beds spanning scene cuts\n"
        "- \"hits\": frame-accurate spot impacts/actions anchored to the motion peak timestamps\n"
        "- \"foley\": footsteps, cloth, vehicles, props, movement\n"
        "- \"transitions\": subtle air whooshes, risers, or sub drops at major cuts/reveals\n"
        "Each cue object MUST have: {\"lane\": \"ambience|hits|foley|transitions\", \"start\": float, \"hit\": float, "
        "\"end\": float, \"label\": \"short plain-English title\", \"query\": \"acoustic sound description for a sound-effects search engine (describe how the sound physically sounds, never story names or music)\", "
        "\"shape\": \"steady|one-shot|evolving\", \"gain_db\": float}.\n"
        "Never suggest background music or dialogue — sound effects, foley, ambiences, and transitions only."
    ) % (dur, float(info.get("fps") or 24.0), style_note, "\n".join(shot_lines), cue_budget)
    parts.append({"text": prompt})

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=%s" % urllib.parse.quote(api_key.strip())
    curl = shutil.which("curl")
    raw_resp = None
    if curl:
        tmp_in = os.path.join(tempfile.gettempdir(), "sfx-gem-%d.json" % os.getpid())
        try:
            with open(tmp_in, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            r = subprocess.run(
                [curl, "-fsSL", "--max-time", "45", "-H", "Content-Type: application/json", "-d", "@" + tmp_in, url],
                capture_output=True, text=True, timeout=55,
            )
            if r.returncode == 0 and r.stdout.strip():
                raw_resp = json.loads(r.stdout)
        finally:
            try:
                os.remove(tmp_in)
            except OSError:
                pass
    if raw_resp is None:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw_resp = json.loads(resp.read().decode("utf-8", "replace"))

    txt = raw_resp["candidates"][0]["content"]["parts"][0]["text"]
    parsed = json.loads(txt)
    rows = parsed.get("cues") if isinstance(parsed, dict) else parsed
    out = []
    for row in (rows or []):
        if not isinstance(row, dict):
            continue
        ln = str(row.get("lane") or "foley").lower()
        if ln not in LANE_META:
            ln = "hits" if "hit" in ln or "impact" in ln else ("ambience" if "amb" in ln else "foley")
        st_t = max(0.0, min(dur - 0.05, float(row.get("start") or 0.0)))
        ht_t = max(st_t, min(dur - 0.02, float(row.get("hit") if row.get("hit") is not None else st_t)))
        if ln == "hits":
            ht_t = _snap_to_guide_transient(ht_t, guide["transients"])
            st_t = min(st_t, max(0.0, ht_t - 0.25))
        en_t = max(ht_t + 0.2, min(dur, float(row.get("end") or (ht_t + 1.5))))
        q = re.sub(r"\s+", " ", str(row.get("query") or row.get("label") or "")).strip()
        if not q:
            continue
        out.append({
            "lane": ln,
            "start": round(st_t, 4),
            "hit": round(ht_t, 4),
            "end": round(en_t, 4),
            "label": str(row.get("label") or q)[:64],
            "query": q[:140],
            "shape": str(row.get("shape") or ("steady" if ln == "ambience" else "one-shot")),
            "gain_db": round(float(row.get("gain_db") if row.get("gain_db") is not None else LANE_META[ln]["default_gain"]), 1),
            "confidence": 0.92,
            "source": "gemini_turbo",
        })
    if not out:
        raise RuntimeError("Gemini returned 0 usable sound cues.")
    return sorted(out, key=lambda c: (c["hit"], LANE_ORDER.index(c["lane"])))


# ------------------------------------------------------------------ Library Matching & Waveform-Peak Frame Snapping
def _transient_offset_sec(peaks, dur, lane):
    """Locate the exact onset/impact peak time inside a sound effect using its 160-bar waveform peaks."""
    if not peaks or dur <= 0 or lane == "ambience":
        return 0.0
    arr = np.asarray(peaks, dtype=np.float32)
    mx = float(arr.max()) if len(arr) else 0.0
    if mx <= 1e-4:
        return 0.0
    if lane in ("hits", "transitions"):
        # First sharp transient reaching >= 72% of max peak so the attack lands squarely on the visual hit frame
        thresh = 0.72 * mx
        idx = int(np.argmax(arr >= thresh))
        return round(min(dur * 0.65, (idx + 0.35) / float(len(arr)) * dur), 4)
    # Foley: skip leading dead air (< 18% of peak)
    idx = int(np.argmax(arr >= 0.18 * mx))
    return round(min(dur * 0.4, (idx / float(len(arr))) * dur), 4)


def parse_sound_instruction(prompt, prev_query=""):
    """Turn a filmmaker's natural-language change request (e.g. 'heavier iron sword clang, no gore',
    'make it shorter and punchier', 'soft footsteps without rain') into a clean acoustic query, negative
    exclusions, duration bounds, shape hint, and gain adjustment."""
    raw = re.sub(r"\s+", " ", str(prompt or "")).strip()
    prev = re.sub(r"\s+", " ", str(prev_query or "")).strip()
    if not raw:
        return {"query": prev, "exclude_terms": set(), "dur_min": None, "dur_max": None, "shape": None, "gain_delta": 0.0}

    exclude_terms = set()
    # Extract negative phrases: "no X", "not X", "without X", "less X", "instead of X"
    neg_pat = re.compile(r"(?:,|\b)\s*(?:no|not|without|less|avoid|instead of)\s+([a-z0-9][a-z0-9\s\-]{0,28}?)(?=$|[,.;]|(?:\s+(?:and|with|but|more)\b))", re.I)
    for m in neg_pat.finditer(raw):
        phrase = m.group(1).strip().lower()
        for tok in re.findall(r"[a-z0-9]{3,}", phrase):
            if tok not in ("sound", "sounds", "sfx", "audio", "effect", "effects", "the", "that", "this", "one"):
                exclude_terms.add(tok)
    cleaned = neg_pat.sub(" ", raw)
    cleaned = re.sub(r"^(?:change(?:\s+it|\s+this)?\s+to|replace(?:\s+it|\s+with)?|use|give\s+me|make\s+it|i\s+want|need)\s+", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;:-")

    low = cleaned.lower()
    words = re.findall(r"[a-z0-9]+", low)
    dur_min, dur_max, shape, gain_delta = None, None, None, 0.0

    if any(w in words for w in ("shorter", "short", "quick", "tight", "tighter", "snappy", "brief")):
        dur_max = 3.2
        shape = "one-shot"
    elif any(w in words for w in ("longer", "long", "sustained", "extended", "continuous")):
        dur_min = 3.0
        shape = "steady"

    if any(w in words for w in ("louder", "bigger", "harder", "heavier", "stronger", "massive", "punchier")):
        gain_delta += 2.0
    elif any(w in words for w in ("softer", "quieter", "subtle", "gentle", "lighter", "distant", "faint")):
        gain_delta -= 3.0

    # If the user gave only a relative modifier ("shorter and heavier", "more metallic", "punchier"), keep the existing subject!
    modifier_vocab = {
        "and", "or", "with", "but", "the", "this", "that", "one", "for", "from", "into", "some", "too", "way",
        "sound", "sounds", "sfx", "audio", "effect", "effects", "take", "pick", "version", "hit", "cue",
        "more", "less", "just", "bit", "little", "very", "much", "shorter", "short", "quick", "tight", "tighter",
        "snappy", "brief", "longer", "long", "sustained", "extended", "continuous",
        "louder", "loud", "bigger", "big", "harder", "hard", "heavier", "heavy", "stronger", "strong",
        "massive", "punchier", "punchy", "softer", "soft", "quieter", "quiet", "subtle", "gentle",
        "lighter", "light", "distant", "faint", "reverb", "echo", "dry", "wet", "metallic",
        "wooden", "deep", "deeper", "low", "lower", "high", "higher", "bright", "brighter",
        "dark", "darker", "clean", "cleaner", "different", "another", "other", "alternative",
    }
    subject_words = [w for w in words if w not in modifier_vocab and len(w) >= 3]
    if not subject_words and prev:
        final_q = ("%s %s" % (cleaned, prev)).strip() if cleaned else prev
    else:
        final_q = cleaned or prev

    final_q = re.sub(r"\b(?:different|another|other|alternative)\b", " ", final_q, flags=re.I)
    final_q = re.sub(r"\s+", " ", final_q).strip() or prev or raw
    return {
        "query": final_q[:140],
        "exclude_terms": exclude_terms,
        "dur_min": dur_min,
        "dur_max": dur_max,
        "shape": shape,
        "gain_delta": gain_delta,
    }


def _record_matches_exclusions(r, exclude_terms):
    if not exclude_terms:
        return False
    hay = " ".join([
        str(r.get("name") or ""),
        str(r.get("rel") or ""),
        str(r.get("library") or ""),
        " ".join(r.get("heard") or []),
        " ".join(r.get("tags") or []),
    ]).lower()
    hay_toks = set(re.findall(r"[a-z0-9]+", hay))
    for term in exclude_terms:
        if term in hay_toks or (len(term) >= 4 and term in hay):
            return True
    return False


def ensure_candidate_peak(index, cand, lane, peaks_fn=None, bank_id=""):
    """Lazily compute peak_offset & env_stats on candidates beyond #28 when the user cycles to them with 1-click Next."""
    if cand is None or cand.get("peak_ready"):
        return cand
    rec_i = cand.get("i")
    p = cand.get("path")
    r = None
    if index is not None and isinstance(rec_i, int) and 0 <= rec_i < len(index.recs):
        r = index.recs[rec_i]
        p = p or index.path(r)
    if r is not None and p and os.path.isfile(p):
        sdur = float(cand.get("dur") or r.get("dur") or 1.0)
        pks = peaks_fn(index, r) if peaks_fn else L.waveform_peaks(r, p, bins=96)
        cand["peak_offset"] = _transient_offset_sec(pks, sdur, lane)
        cand["env_stats"] = FG.analyze_waveform_envelope(pks, sdur, lane, bank_id=bank_id)
    else:
        cand.setdefault("peak_offset", 0.0)
    cand["peak_ready"] = True
    return cand


def match_cue_to_library(index, cue, peaks_fn=None, used_counts=None, top_n=24,
                         exclude_indices=None, exclude_terms=None, dur_min_override=None, dur_max_override=None,
                         style_profile=None, exclude_paths=None, exclude_generated=False):
    """Match one spotted cue query against the user's local Search FX index, ranking by CLAP acoustic listening
    + physical waveform-envelope fit + semantic subject/material guards (without RRF filename rank crushing)."""
    used_counts = used_counts if used_counts is not None else {}
    if index is None or not getattr(index, "recs", None):
        cue_empty = dict(cue)
        cue_empty["candidates"] = []
        cue_empty["selected"] = 0
        cue_empty.setdefault("muted", False)
        cue_empty.setdefault("marked", False)
        cue_empty.setdefault("nudge_sec", 0.0)
        _recompute_cue_placement(cue_empty)
        return cue_empty

    ignore_rej = bool(cue.get("_ignore_rejected"))
    exclude_indices = set(exclude_indices or ())
    if not ignore_rej and cue.get("rejected_ids"):
        exclude_indices |= {x for x in cue["rejected_ids"] if isinstance(x, int)}
    rej_paths = set()
    for rp in tuple(exclude_paths or ()) + (() if ignore_rej else tuple(cue.get("rejected_paths") or ())):
        if rp:
            rej_paths.add(os.path.realpath(str(rp)))

    excl_gen = bool(exclude_generated and not cue.get("allow_generated_reuse"))
    style_inapp = set((style_profile or {}).get("inappropriate_terms") or ())
    style_pref = set((style_profile or {}).get("prefer_terms") or ())
    explicit_q_toks = set(re.findall(r"[a-z0-9]{3,}", ("%s %s" % (cue.get("query") or "", cue.get("label") or "")).lower()))
    exclude_terms = (set(exclude_terms or ()) | style_inapp) - explicit_q_toks
    ln = cue["lane"]
    bid = str(cue.get("bank_id") or "")
    q = cue["query"]
    dur_need = max(0.3, float(cue["end"]) - float(cue["start"]))

    filters = {"mode": "music" if ln == "music" else "sfx"}
    if dur_min_override is not None:
        filters["dur_min"] = float(dur_min_override)
    elif ln == "ambience":
        filters["dur_min"] = min(5.0, max(2.5, dur_need * 0.55))
    elif ln == "music":
        filters["dur_min"] = min(10.0, max(3.0, dur_need * 0.35))

    if dur_max_override is not None:
        filters["dur_max"] = float(dur_max_override)
    elif ln == "hits":
        filters["dur_max"] = 14.0
    elif ln == "transitions":
        filters["dur_max"] = 10.0

    pool_k = max(120, top_n * 5)
    hits = index.search(q, pool_k, filters, explain=True)
    if len(hits) < min(top_n, 6) and ln == "ambience" and dur_min_override is None and filters.get("dur_min", 0) > 2.2:
        hits = index.search(q, pool_k, {"mode": filters["mode"], "dur_min": 2.0}, explain=True)
    if len(hits) < min(top_n, 4) and ("dur_min" in filters or "dur_max" in filters):
        hits = index.search(q, pool_k, {"mode": filters["mode"]}, explain=True)
    if not hits and ln == "music":
        hits = index.search(q, pool_k, {}, explain=True)

    # Pass 1: Semantic subject/material fit + CLAP acoustic listening dominance (gentle -0.006*rank tie-breaker only!)
    want_shape = cue.get("shape")
    pre_scored = []
    for rank, h in enumerate(hits):
        if h["i"] in exclude_indices:
            continue
        r = index.recs[h["i"]]
        if _record_matches_exclusions(r, exclude_terms):
            continue
        rec_hay = ("%s %s %s" % (r.get("name") or "", r.get("rel") or "", r.get("desc") or "")).lower()
        if int(r.get("ch") or 2) > 2 or any(b in rec_hay for b in ("ambisonic", "b-format", "b_format", "fuma", "ambix")):
            continue
        p = index.path(r)
        if not p or not os.path.isfile(p):
            continue
        if rej_paths and os.path.realpath(p) in rej_paths:
            continue
        if excl_gen and FG.is_generated_sfx_record(r, p):
            continue
        if FG.offline_record_contradicts_cue(cue, r, style_profile=style_profile):
            continue

        snd_sc = float(h.get("sound") or 0.0)
        lbl_sc = float(h.get("label") or 0.0)
        anchor_hits = FG.count_cue_anchor_matches(cue, rec_hay)
        rdur = float(r.get("dur") or 0.0)

        # CLAP audio score (1.15x) + physical anchor tokens lead; RRF rank is only a tiny tie-breaker (-0.006/step)
        score = 1.15 * snd_sc + 0.22 * lbl_sc + min(0.48, 0.16 * anchor_hits)
        if want_shape and r.get("kind") == want_shape:
            score += 0.10
        if ln == "ambience":
            if rdur >= max(5.5, dur_need):
                score += 0.20
            elif rdur >= 4.5:
                score += 0.10
            elif 0.0 < rdur < 3.2:
                score -= 0.28
        elif ln == "hits" and rdur > 5.5:
            score -= 0.16
        elif ln == "transitions" and rdur > 5.5:
            score -= 0.22

        if style_pref:
            rec_toks = set(re.findall(r"[a-z0-9]{3,}", rec_hay))
            pref_hits = len(rec_toks & style_pref)
            if pref_hits:
                score += min(0.24, 0.09 * pref_hits)
        reuse_pen = 0.28 * float(used_counts.get(h["i"], 0))
        rank_tie = 0.006 * float(min(rank, 55))
        pre_scored.append((score - reuse_pen - rank_tie, h, r, p))

    pre_scored.sort(key=lambda x: -x[0])

    # Deduplicate fingerprints/identical names first, then run physical waveform-envelope verification on top 28
    deduped = []
    seen_names = set()
    seen_fps = set()
    for base_sc, h, r, p in pre_scored:
        fp = r.get("fp") or r.get("rel")
        if fp in seen_fps:
            continue
        if len(deduped) >= 1 and r.get("name") in seen_names:
            continue
        seen_fps.add(fp)
        seen_names.add(r.get("name"))
        deduped.append((base_sc, h, r, p))
        if len(deduped) >= max(36, top_n + 12):
            break

    env_checked = []
    env_limit = min(len(deduped), 28)
    for idx_d, (base_sc, h, r, p) in enumerate(deduped):
        sdur = float(r.get("dur") or 1.0)
        if idx_d < env_limit:
            pks = peaks_fn(index, r) if peaks_fn else L.waveform_peaks(r, p, bins=96)
            env = FG.analyze_waveform_envelope(pks, sdur, ln, bank_id=bid)
            pk_off = _transient_offset_sec(pks, sdur, ln)
            final_sc = base_sc + 0.34 * float(env.get("fit") or 0.0)
            env_checked.append((final_sc, h, r, p, pk_off, env, True))
        else:
            env_checked.append((base_sc - 0.05, h, r, p, 0.0, None, False))

    env_checked.sort(key=lambda x: -x[0])

    cands = []
    for final_sc, h, r, p, pk_off, env, pk_rdy in env_checked[:top_n]:
        pr = L.public_record(r, p)
        pr["i"] = h["i"]
        pr["peak_offset"] = pk_off
        pr["peak_ready"] = pk_rdy
        if env is not None:
            pr["env_stats"] = env
        pr["match_score"] = round(float(final_sc), 4)
        for k in ("kw", "sound", "label"):
            if k in h:
                pr[k] = h[k]
        cands.append(pr)

    if cands:
        used_counts[cands[0]["i"]] = used_counts.get(cands[0]["i"], 0) + 1
    cue_out = dict(cue)
    cue_out["candidates"] = cands
    cue_out["selected"] = 0
    cue_out.setdefault("muted", False)
    cue_out.setdefault("marked", False)
    cue_out.setdefault("nudge_sec", 0.0)
    _recompute_cue_placement(cue_out)
    return cue_out


def _recompute_cue_placement(cue, video_dur=None):
    """Compute exact timeline_in, timeline_out, and source_in so the WAV's transient peak lands on cue['hit'] + nudge.
    Preserves manual NLE edge trims when cue['custom_trim'] is True."""
    cands = cue.get("candidates") or []
    sel = min(max(0, int(cue.get("selected") or 0)), max(0, len(cands) - 1))
    cue["selected"] = sel
    nudge = float(cue.get("nudge_sec") or 0.0)
    ln = cue.get("lane") or "hits"
    hit_t = max(0.0, float(cue.get("hit") or 0.0) + nudge)

    cue.setdefault("fade_in", 0.35 if ln == "music" else (0.18 if ln == "ambience" else 0.015))
    cue.setdefault("fade_out", 0.80 if ln == "music" else (0.22 if ln == "ambience" else (0.04 if ln == "vo" else 0.06)))
    cue.setdefault("space", "dry")
    cue.setdefault("pan", 0.0)
    cue.setdefault("distance", 0.0)
    cue.setdefault("vol_points", [])
    if isinstance(cue.get("fx"), dict):
        cue["fx"] = FX.normalize_fx_chain(cue["fx"], legacy_cue=cue)

    if not cands:
        cue["timeline_in"] = round(max(0.0, float(cue.get("start") or 0.0) + nudge), 4)
        cue["timeline_out"] = round(max(cue["timeline_in"] + 0.2, float(cue.get("end") or (hit_t + 1.0)) + nudge), 4)
        cue["source_in"] = 0.0
        return cue

    cand = cands[sel]
    sdur = max(0.15, float(cand.get("dur") or 1.0))

    if cue.get("custom_trim"):
        t_in = max(0.0, float(cue.get("timeline_in") or 0.0))
        s_in = max(0.0, min(sdur - 0.05, float(cue.get("source_in") or 0.0)))
        max_out = t_in + max(0.05, sdur - s_in)
        if video_dur:
            max_out = min(float(video_dur), max_out)
        t_out = min(max_out, max(t_in + 0.08, float(cue.get("timeline_out") or max_out)))
        cue["timeline_in"] = round(t_in, 4)
        cue["timeline_out"] = round(t_out, 4)
        cue["source_in"] = round(s_in, 4)
        return cue

    pk = max(0.0, float(cand.get("peak_offset") or 0.0))

    if ln == "vo":
        t_in = max(0.0, float(cue.get("start") or hit_t) + nudge)
        max_end = t_in + sdur
        if video_dur:
            max_end = min(float(video_dur), max_end)
        cue["timeline_in"] = round(t_in, 4)
        cue["timeline_out"] = round(max(t_in + 0.12, max_end), 4)
        cue["source_in"] = 0.0
    elif ln in ("ambience", "music"):
        t_in = max(0.0, float(cue.get("start") or 0.0) + nudge)
        default_span = 12.0 if ln == "music" else 3.0
        want_end = max(t_in + 0.4, float(cue.get("end") or (t_in + default_span)) + nudge)
        if video_dur:
            want_end = min(video_dur, want_end)
        clip_len = min(sdur, want_end - t_in)
        cue["timeline_in"] = round(t_in, 4)
        cue["timeline_out"] = round(t_in + clip_len, 4)
        cue["source_in"] = 0.0
    elif ln == "transitions" and (
        str(cue.get("bank_id") or "") == "trn_riser_tense"
        or str(cue.get("shape") or "") == "evolving"
        or "riser" in ("%s %s" % (cue.get("label") or "", cue.get("query") or "")).lower()
    ):
        # Risers build tension INTO the cut (`hit_t`) and cut out cleanly right on/after the cut!
        env_st = cand.get("env_stats") if isinstance(cand.get("env_stats"), dict) else {}
        riser_pk = float(env_st.get("end_peak_sec") or 0.0)
        if riser_pk < min(0.35, sdur * 0.35):
            riser_pk = max(pk, min(sdur - 0.06, sdur * 0.88))
        pre = min(riser_pk, 2.4, hit_t)
        src_in = max(0.0, riser_pk - pre)
        t_in = max(0.0, hit_t - pre)
        tail = min(0.14, max(0.05, sdur - (src_in + pre)))
        t_out = hit_t + tail
        if video_dur:
            t_out = min(video_dur, t_out)
        cue["timeline_in"] = round(t_in, 4)
        cue["timeline_out"] = round(max(t_in + 0.12, t_out), 4)
        cue["source_in"] = round(src_in, 4)
        cue["fade_out"] = min(float(cue.get("fade_out") or 0.08), 0.09)
    elif ln in ("hits", "transitions"):
        # Align waveform peak directly onto hit_t, keeping up to 0.35s of natural pre-roll before the peak
        max_pre = 0.65 if ln == "transitions" else 0.30
        pre = min(pk, max_pre, hit_t)
        src_in = max(0.0, pk - pre)
        t_in = max(0.0, hit_t - pre)
        play_len = min(sdur - src_in, 4.5 if ln == "hits" else 3.5)
        t_out = t_in + max(0.15, play_len)
        if video_dur:
            t_out = min(video_dur, t_out)
        cue["timeline_in"] = round(t_in, 4)
        cue["timeline_out"] = round(max(t_in + 0.12, t_out), 4)
        cue["source_in"] = round(src_in, 4)
    else:
        # Foley: start at shot/action start, trimming leading dead air
        t_in = max(0.0, float(cue.get("start") or hit_t) + nudge)
        src_in = min(pk, max(0.0, sdur - 0.25))
        want_len = min(sdur - src_in, max(0.5, float(cue.get("end") or (t_in + 2.5)) - float(cue.get("start") or t_in)))
        t_out = t_in + max(0.2, want_len)
        if video_dur:
            t_out = min(video_dur, t_out)
        cue["timeline_in"] = round(t_in, 4)
        cue["timeline_out"] = round(max(t_in + 0.15, t_out), 4)
        cue["source_in"] = round(src_in, 4)
    return cue


def spot_video_to_cues(video_path, index, mode="auto", gemini_key="", density="balanced",
                       design_style="auto", sound_source="smart", data_root=None, sfxgen_dir=None,
                       conductor_dir=None, conductor_mode="auto",
                       elevenlabs_key="", preferred_create_engine="forge",
                       vdir=None, peaks_fn=None, progress=None):
    """End-to-end spotting pipeline: probe -> cut & motion scan -> guide audio & Clean diagnostics -> Vision AI + Sound Design Style -> AI Sound Conductor -> Multi-Query CLAP match + Smart/Full Sound Creation."""
    if progress:
        progress("probe", 0, 1)
    info = probe_video(video_path)
    if progress:
        progress("scan", 0, 100)
    shots = scan_cuts_and_motion(info["path"], info, progress=progress)
    if progress:
        progress("audio", 0, 1)
    guide = analyze_guide_audio(info["path"], info)
    guide_diag = CD.diagnose_guide_audio(info["path"], info=info, guide=guide)
    has_speech = bool(guide["has_audio"] and guide["speech_bins"].any())

    req_style = str(design_style or "auto").strip().lower()
    if req_style != "auto" and req_style not in SOUND_DESIGN_STYLES_BY_ID:
        req_style = "auto"

    engine_used = "local_vision"
    raw_cues = None
    vision_rec = None
    use_gemini = (mode in ("gemini", "auto") and bool((gemini_key or "").strip()))
    if use_gemini:
        if progress:
            progress("gemini", 0, len(shots))
        try:
            raw_cues = _plan_cues_gemini_turbo(
                info["path"], info, shots, guide, gemini_key,
                density=density, design_style=req_style, progress=progress,
            )
            engine_used = "gemini_turbo"
        except Exception as e:
            if mode == "gemini" and not vision_model_ready(vdir):
                raise RuntimeError("Gemini Turbo spotting failed (%s), and the local vision model isn't installed yet." % e)
            raw_cues = None

    if raw_cues is None:
        if not vision_model_ready(vdir):
            raise RuntimeError("Install the local vision model (~155 MB, one-time) or add a free Gemini API key to spot videos.")
        raw_cues, vision_rec = _plan_cues_local_clip(
            info["path"], info, shots, guide,
            density=density, design_style=req_style, vdir=vdir, progress=progress,
        )
        engine_used = "local_vision"

    rec = vision_rec or recommend_sound_design_style(info, shots, cues=raw_cues, guide_has_speech=has_speech)
    world_era = rec.get("world_era") or "contemporary"
    resolved_style_id = rec["recommended_id"] if (req_style == "auto" or req_style not in SOUND_DESIGN_STYLES_BY_ID) else req_style
    active_style_profile = dict(SOUND_DESIGN_STYLES_BY_ID.get(resolved_style_id) or SOUND_DESIGN_STYLES[0])
    active_style_profile["world_era"] = world_era
    active_style_profile["guide_has_speech"] = has_speech
    active_style_profile["is_vertical"] = bool(int(info.get("height") or 0) > int(info.get("width") or 0))
    if world_era == "period_mythic":
        active_style_profile["inappropriate_terms"] = tuple(dict.fromkeys(
            tuple(active_style_profile.get("inappropriate_terms") or ()) + PERIOD_ERA_BANS
        ))

    d_root = data_root or os.path.dirname(vdir or "") or tempfile.gettempdir()

    # Stage B: AI Sound Conductor translates unique visual beats into multi-angle CLAP queries, 3-layer forge recipes & AI prompts
    unique_specs = []
    seen_ckeys = {}
    for c in raw_cues:
        ck = "%s::%s::%s" % (
            c.get("lane") or "hits",
            c.get("bank_id") or (str(c.get("label") or c.get("query") or "")[:32].lower()),
            "climax" if c.get("hero_climax") else "std",
        )
        c["_cond_key"] = ck
        if ck not in seen_ckeys:
            seen_ckeys[ck] = True
            unique_specs.append({
                "key": ck,
                "lane": c.get("lane") or "hits",
                "raw_desc": "%s — %s" % (c.get("label") or "", c.get("query") or ""),
                "shot_context": c.get("shot_context") or {},
                "hero_climax": bool(c.get("hero_climax")),
                "is_note": False,
            })

    eff_cond_mode = conductor_mode
    if mode == "local" and eff_cond_mode == "auto":
        eff_cond_mode = "local"
    cond_map, cond_tier = CD.conduct_directives_batch(
        unique_specs,
        style_profile=active_style_profile,
        data_root=d_root,
        conductor_dir=conductor_dir or CD.conductor_model_dir(d_root),
        gemini_key=gemini_key if mode != "local" else "",
        mode=eff_cond_mode,
        progress=progress,
    )

    if progress:
        progress("match", 0, len(raw_cues))
    used_counts = {}
    matched = []
    for idx, c in enumerate(raw_cues):
        c["id"] = "cue_%03d" % (idx + 1)
        ck = c.pop("_cond_key", "")
        directive = cond_map.get(ck) or CD.deterministic_conduct_cue(
            c.get("query") or c.get("label") or "",
            lane=c.get("lane") or "hits",
            style_profile=active_style_profile,
            shot_context=c.get("shot_context"),
            hero_climax=bool(c.get("hero_climax")),
        )
        excl_t = set(c.get("exclude_terms") or ())
        prev_reuse = 0
        m = CD.multi_query_match_cue(
            index, c, directive,
            match_fn=match_cue_to_library,
            peaks_fn=peaks_fn,
            used_counts=used_counts,
            top_n=24,
            exclude_terms=excl_t,
            style_profile=active_style_profile,
            exclude_generated=True,
        )
        if m.get("candidates"):
            top_i = m["candidates"][0].get("i")
            if top_i is not None:
                prev_reuse = max(0, int(used_counts.get(top_i, 1)) - 1)
            m["_prior_reuse"] = prev_reuse
        _recompute_cue_placement(m, video_dur=info["duration"])
        matched.append(m)
        if progress:
            progress("match", idx + 1, len(raw_cues))

    src_mode = str(sound_source or "smart").strip().lower()
    if src_mode not in FG.VALID_SOUND_SOURCES:
        src_mode = "smart"
    create_stats = {"created_stems": 0, "created_cues": 0, "engine_used": "library"}
    if src_mode != "library":
        create_stats = FG.auto_create_cues_for_spot_session(
            cues=matched,
            index=index,
            sound_source=src_mode,
            data_root=d_root,
            model_dir=sfxgen_dir or FG.sfxgen_model_dir(d_root),
            elevenlabs_key=elevenlabs_key,
            preferred_engine=preferred_create_engine,
            style_profile=active_style_profile,
            progress=progress,
        )
        if create_stats.get("created_cues", 0) > 0:
            for m in matched:
                if m.get("created_by") in ("local_ai", "cloud_byok"):
                    m["conductor_route"] = "ai_synthesized"
                    m["conductor_note"] = "Synthesized by %s via Conductor acoustic brief" % (
                        "Offline Local AI" if m["created_by"] == "local_ai" else "Cloud Studio"
                    )
                elif m.get("created_by") == "forge":
                    m["conductor_route"] = "hybrid_forged"
                    m["conductor_note"] = "3-layer forged (Attack + Body + Tail) via Conductor recipe"
                _recompute_cue_placement(m, video_dur=info["duration"])
    for m in matched:
        m.pop("_prior_reuse", None)

    cond_brief = CD.build_conductor_session_brief(
        matched, cond_tier, active_style_profile, guide_diag, create_stats=create_stats,
    )

    sess = {
        "ok": True,
        "engine": engine_used,
        "conductor_engine": cond_tier,
        "conductor_brief": cond_brief,
        "guide_diagnosis": guide_diag,
        "density": density,
        "sound_source": src_mode,
        "created_sfx_stems": int(create_stats.get("created_stems") or 0),
        "created_sfx_cues": int(create_stats.get("created_cues") or 0),
        "created_sfx_engine": create_stats.get("engine_used") or "library",
        "created_at": time.time(),
        "video": info,
        "shots": shots,
        "world_era": world_era,
        "guide_has_speech": has_speech,
        "cues": matched,
    }
    apply_design_style_to_session(sess, style_id=req_style, mode=("auto" if req_style == "auto" else "manual"), rec=rec)
    return sess


def respot_existing_session(
    sess,
    index,
    scope="other_tracks",
    lanes=None,
    in_time=None,
    out_time=None,
    sound_source="smart",
    steering_prompt="",
    keep_approved=True,
    replan_cues=True,
    density=None,
    design_style=None,
    mode="auto",
    gemini_key="",
    data_root=None,
    sfxgen_dir=None,
    conductor_dir=None,
    conductor_mode="auto",
    elevenlabs_key="",
    preferred_create_engine="forge",
    vdir=None,
    peaks_fn=None,
    progress=None,
):
    """Cohesive Smart Re-Spot engine: re-spots targeted lanes (`other_tracks` = Ambience/Hits/Transitions keeping Foley,
    specific `lanes`, `range` = In->Out, or `all`), remembers previously rejected tracks so bad picks never repeat,
    applies optional Director steering notes, matches from real vault recordings (excluding old `Generated SFX`),
    and automatically synthesizes missing or weak tracks via the resilient AI/Forge cascade."""
    import copy
    import uuid

    if not isinstance(sess, dict) or not isinstance(sess.get("video"), dict):
        raise ValueError("No active video session to re-spot.")

    out_sess = copy.deepcopy(sess)
    video = dict(out_sess.get("video") or {})
    vdur = max(0.5, float(video.get("duration") or 30.0))
    vp = str(video.get("path") or "").strip()
    video_online = bool(vp and os.path.isfile(vp))

    locked_set = set(out_sess.get("locked_lanes") or ()) | {"vo"}
    scope_norm = str(scope or "other_tracks").strip().lower()
    if scope_norm not in ("other_tracks", "lanes", "range", "all"):
        scope_norm = "other_tracks"

    if lanes and isinstance(lanes, (list, tuple, set)):
        req_lanes = [str(x).strip().lower() for x in lanes if str(x).strip().lower() in LANE_META and str(x).strip().lower() != "vo"]
    elif scope_norm == "other_tracks":
        req_lanes = ["ambience", "hits", "transitions"]
    else:
        req_lanes = ["ambience", "hits", "foley", "transitions"]

    active_lanes = [ln for ln in req_lanes if ln not in locked_set]
    if not active_lanes:
        raise ValueError("Selected tracks are locked. Unlock at least one track before re-spotting.")

    use_range = (scope_norm == "range")
    if use_range:
        raw_in = in_time if in_time is not None else out_sess.get("in_point")
        raw_out = out_time if out_time is not None else out_sess.get("out_point")
        if raw_in is None or raw_out is None:
            raise ValueError("Mark both In (I) and Out (O) on the timeline first.")
        t_in = max(0.0, min(vdur - 0.08, float(raw_in)))
        t_out = max(t_in + 0.12, min(vdur, float(raw_out)))
    else:
        t_in, t_out = 0.0, vdur

    rej_by_lane = {k: list(v or []) for k, v in (out_sess.get("rejected_paths_by_lane") or {}).items()}
    rej_ids_by_lane = {k: list(v or []) for k, v in (out_sess.get("rejected_ids_by_lane") or {}).items()}

    def _in_respot_scope(c_obj):
        ln_c = str(c_obj.get("lane") or "hits").lower()
        if ln_c not in active_lanes:
            return False
        if keep_approved and bool(c_obj.get("approved")):
            return False
        if use_range:
            h_t = float(c_obj.get("hit") if c_obj.get("hit") is not None else (c_obj.get("timeline_in") or c_obj.get("start") or 0.0))
            return (t_in - 0.03 <= h_t <= t_out + 0.03)
        return True

    kept_cues = []
    replaced_cues = []
    used_counts = {}
    for old_c in (out_sess.get("cues") or []):
        if _in_respot_scope(old_c):
            ln_c = str(old_c.get("lane") or "hits").lower()
            ocands = list(old_c.get("candidates") or [])
            if ocands:
                osel = max(0, min(int(old_c.get("selected") or 0), len(ocands) - 1))
                chosen = ocands[osel]
                cp = str(chosen.get("path") or "").strip()
                if cp:
                    rp = os.path.realpath(cp)
                    cur_lp = rej_by_lane.setdefault(ln_c, [])
                    if rp not in cur_lp:
                        cur_lp.append(rp)
                    rej_by_lane[ln_c] = cur_lp[-48:]
                ci = chosen.get("i")
                if isinstance(ci, int) and ci >= 0:
                    cur_li = rej_ids_by_lane.setdefault(ln_c, [])
                    if ci not in cur_li:
                        cur_li.append(ci)
                    rej_ids_by_lane[ln_c] = cur_li[-48:]
            replaced_cues.append(old_c)
        else:
            kc = copy.deepcopy(old_c)
            kc_cands = kc.get("candidates") or []
            if kc_cands:
                ksel = max(0, min(int(kc.get("selected") or 0), len(kc_cands) - 1))
                ki = kc_cands[ksel].get("i")
                if isinstance(ki, int) and ki >= 0:
                    used_counts[ki] = used_counts.get(ki, 0) + 1
            kept_cues.append(kc)

    out_sess["rejected_paths_by_lane"] = rej_by_lane
    out_sess["rejected_ids_by_lane"] = rej_ids_by_lane

    steer_clean = re.sub(r"\s+", " ", str(steering_prompt or "")).strip()
    steer_parsed = parse_sound_instruction(steer_clean, prev_query="") if steer_clean else {
        "query": "", "exclude_terms": set(), "dur_min": None, "dur_max": None, "shape": None, "gain_delta": 0.0,
    }
    steer_subject = steer_parsed["query"] if (steer_clean and steer_parsed["query"].lower() != steer_clean.lower()) else steer_clean
    steer_excl = set(steer_parsed.get("exclude_terms") or ())
    # Strip negative clause from positive steering text so CLAP & AI prompts receive clean positive acoustic phrasing
    steer_positive = re.sub(
        r"(?:,|\b)\s*(?:no|not|without|less|avoid|instead of)\s+[a-z0-9][a-z0-9\s\-]{0,28}?(?=$|[,.;]|(?:\s+(?:and|with|but|more)\b))",
        " ",
        steer_clean,
        flags=re.I,
    )
    steer_positive = re.sub(r"\s+", " ", steer_positive).strip(" ,.;:-")

    eff_density = str(density or out_sess.get("density") or "balanced")
    if eff_density not in ("sparse", "balanced", "rich"):
        eff_density = "balanced"
    req_style = str(design_style or out_sess.get("design_style") or "auto").strip().lower()
    if req_style != "auto" and req_style not in SOUND_DESIGN_STYLES_BY_ID:
        req_style = "auto"

    d_root = data_root or os.path.dirname(vdir or "") or tempfile.gettempdir()
    sfx_lanes = [ln for ln in active_lanes if ln != "music"]

    shots = list(out_sess.get("shots") or [])
    guide = None
    vision_rec = None
    target_raw_cues = []

    if sfx_lanes:
        can_replan = bool(replan_cues and video_online and vision_model_ready(vdir))
        if can_replan:
            if not shots:
                if progress:
                    progress("scan", 0, 100)
                shots = scan_cuts_and_motion(vp, video, progress=progress)
            if progress:
                progress("audio", 0, 1)
            guide = analyze_guide_audio(vp, video)
            planned_all, vision_rec = _plan_cues_local_clip(
                vp, video, shots, guide,
                density=eff_density, design_style=req_style, vdir=vdir, progress=progress,
            )
            kept_same_lane = [kc for kc in kept_cues if kc.get("lane") in sfx_lanes]
            for rc in planned_all:
                r_ln = rc.get("lane") or "hits"
                if r_ln not in sfx_lanes:
                    continue
                h_t = float(rc.get("hit") if rc.get("hit") is not None else (rc.get("start") or 0.0))
                c_in = float(rc.get("start") or 0.0)
                c_out = float(rc.get("end") or (c_in + 1.5))
                if use_range:
                    if r_ln == "ambience":
                        if not (c_in < t_out and c_out > t_in):
                            continue
                        rc = dict(rc)
                        rc["start"] = round(max(t_in, c_in), 4)
                        rc["hit"] = rc["start"]
                        rc["end"] = round(min(t_out, c_out), 4)
                        if (rc["end"] - rc["start"]) < 0.35:
                            continue
                    elif not (t_in - 0.04 <= h_t <= t_out + 0.04):
                        continue
                # Avoid colliding onto an approved cue that the user locked/kept on the same lane
                collides = any(
                    kc.get("lane") == r_ln and abs(float(kc.get("hit") or kc.get("start") or 0.0) - h_t) <= 0.32
                    for kc in kept_same_lane
                )
                if not collides:
                    target_raw_cues.append(dict(rc))

        if not target_raw_cues and replaced_cues:
            for oc in replaced_cues:
                if oc.get("lane") not in sfx_lanes:
                    continue
                clean_c = {
                    k: copy.deepcopy(v) for k, v in oc.items()
                    if k not in ("candidates", "created_by", "auto_replaced_reason", "conductor_route", "conductor_note", "conductor_rescued_offline")
                }
                clean_c["selected"] = 0
                target_raw_cues.append(clean_c)

    has_speech = bool(out_sess.get("guide_has_speech")) if guide is None else bool(guide["has_audio"] and guide["speech_bins"].any())
    rec = vision_rec or recommend_sound_design_style(video, shots, cues=(kept_cues + target_raw_cues), guide_has_speech=has_speech)
    world_era = out_sess.get("world_era") or rec.get("world_era") or "contemporary"
    resolved_style_id = rec["recommended_id"] if (req_style == "auto" or req_style not in SOUND_DESIGN_STYLES_BY_ID) else req_style
    active_style_profile = dict(SOUND_DESIGN_STYLES_BY_ID.get(resolved_style_id) or SOUND_DESIGN_STYLES[0])
    active_style_profile["world_era"] = world_era
    active_style_profile["guide_has_speech"] = has_speech
    active_style_profile["is_vertical"] = bool(int(video.get("height") or 0) > int(video.get("width") or 0))
    if world_era == "period_mythic":
        active_style_profile["inappropriate_terms"] = tuple(dict.fromkeys(
            tuple(active_style_profile.get("inappropriate_terms") or ()) + PERIOD_ERA_BANS
        ))
    if steer_positive:
        active_style_profile["director_note"] = steer_positive
    if steer_excl:
        active_style_profile["inappropriate_terms"] = tuple(dict.fromkeys(
            tuple(active_style_profile.get("inappropriate_terms") or ()) + tuple(sorted(steer_excl))
        ))

    src_mode = str(sound_source or out_sess.get("sound_source") or "smart").strip().lower()
    if src_mode not in FG.VALID_SOUND_SOURCES:
        src_mode = "smart"

    matched_new = []
    cond_tier = out_sess.get("conductor_engine") or "neuro_acoustic"
    if target_raw_cues:
        unique_specs = []
        seen_ckeys = {}
        for c in target_raw_cues:
            if steer_positive:
                c["director_note"] = steer_positive
                # If single-lane respot with a specific positive prompt, steer the cue query directly too
                if len(active_lanes) == 1 and len(steer_positive) >= 4:
                    c["query"] = ("%s, %s" % (c.get("query") or c.get("label") or "", steer_positive)).strip(" ,")[:140]
            if steer_excl:
                c["exclude_terms"] = sorted(set(c.get("exclude_terms") or ()) | steer_excl)
            if steer_parsed.get("gain_delta"):
                c["gain_db"] = round(max(-36.0, min(12.0, float(c.get("gain_db") or -6.0) + float(steer_parsed["gain_delta"]))), 1)
            ck = "%s::%s::%s::%s" % (
                c.get("lane") or "hits",
                c.get("bank_id") or (str(c.get("label") or c.get("query") or "")[:32].lower()),
                "climax" if c.get("hero_climax") else "std",
                steer_positive[:24].lower(),
            )
            c["_cond_key"] = ck
            if ck not in seen_ckeys:
                seen_ckeys[ck] = True
                raw_d = "%s — %s" % (c.get("label") or "", c.get("query") or "")
                if steer_positive:
                    raw_d = "%s (Director note: %s)" % (raw_d, steer_positive)
                unique_specs.append({
                    "key": ck,
                    "lane": c.get("lane") or "hits",
                    "raw_desc": raw_d,
                    "shot_context": c.get("shot_context") or {},
                    "hero_climax": bool(c.get("hero_climax")),
                    "is_note": bool(steer_positive),
                })

        eff_cond_mode = conductor_mode
        if mode == "local" and eff_cond_mode == "auto":
            eff_cond_mode = "local"
        cond_map, cond_tier = CD.conduct_directives_batch(
            unique_specs,
            style_profile=active_style_profile,
            data_root=d_root,
            conductor_dir=conductor_dir or CD.conductor_model_dir(d_root),
            gemini_key=gemini_key if mode != "local" else "",
            mode=eff_cond_mode,
            progress=progress,
        )

        if progress:
            progress("match", 0, len(target_raw_cues))
        for idx_c, c in enumerate(target_raw_cues):
            ln_c = str(c.get("lane") or "hits").lower()
            c["id"] = c.get("id") if (not replan_cues and c.get("id")) else ("cue_rsp_%s_%d" % (uuid.uuid4().hex[:6], idx_c + 1))
            ck = c.pop("_cond_key", "")
            directive = cond_map.get(ck) or CD.deterministic_conduct_cue(
                c.get("query") or c.get("label") or "",
                lane=ln_c,
                style_profile=active_style_profile,
                shot_context=c.get("shot_context"),
                hero_climax=bool(c.get("hero_climax")),
            )
            c["rejected_paths"] = list(rej_by_lane.get(ln_c) or [])
            c["rejected_ids"] = list(rej_ids_by_lane.get(ln_c) or [])
            excl_t = set(c.get("exclude_terms") or ()) | steer_excl
            m = CD.multi_query_match_cue(
                index, c, directive,
                match_fn=match_cue_to_library,
                peaks_fn=peaks_fn,
                used_counts=used_counts,
                top_n=24,
                exclude_indices=c["rejected_ids"],
                exclude_terms=excl_t,
                style_profile=active_style_profile,
                exclude_paths=c["rejected_paths"],
                exclude_generated=True,
            )
            if not m.get("candidates") and src_mode == "library" and index is not None and getattr(index, "recs", None):
                c_fb = dict(c, _ignore_rejected=True)
                m = CD.multi_query_match_cue(
                    index, c_fb, directive,
                    match_fn=match_cue_to_library,
                    peaks_fn=peaks_fn,
                    used_counts=used_counts,
                    top_n=24,
                    exclude_terms=excl_t,
                    style_profile=active_style_profile,
                    exclude_generated=True,
                )
            if m.get("candidates"):
                top_i = m["candidates"][0].get("i")
                if top_i is not None:
                    m["_prior_reuse"] = max(0, int(used_counts.get(top_i, 1)) - 1)
            if use_range and ln_c == "ambience":
                m["timeline_in"] = round(float(c["start"]), 4)
                m["timeline_out"] = round(float(c["end"]), 4)
                m["source_in"] = 0.0
                m["custom_trim"] = True
            else:
                _recompute_cue_placement(m, video_dur=vdur)
            matched_new.append(m)
            if progress:
                progress("match", idx_c + 1, len(target_raw_cues))

    create_stats = {"created_stems": 0, "created_cues": 0, "engine_used": "library"}
    if src_mode != "library" and matched_new:
        create_stats = FG.auto_create_cues_for_spot_session(
            cues=matched_new,
            index=index,
            sound_source=src_mode,
            data_root=d_root,
            model_dir=sfxgen_dir or FG.sfxgen_model_dir(d_root),
            elevenlabs_key=elevenlabs_key,
            preferred_engine=preferred_create_engine,
            style_profile=active_style_profile,
            progress=progress,
        )
        if create_stats.get("created_cues", 0) > 0:
            for m in matched_new:
                if m.get("created_by") in ("local_ai", "cloud_byok"):
                    m["conductor_route"] = "ai_synthesized"
                    m["conductor_note"] = "Synthesized by %s via Smart Re-Spot" % (
                        "Offline Local AI" if m["created_by"] == "local_ai" else "Cloud Studio"
                    )
                elif m.get("created_by") == "forge":
                    m["conductor_route"] = "hybrid_forged"
                    m["conductor_note"] = "3-layer forged (Attack + Body + Tail) via Smart Re-Spot"
                if not m.get("custom_trim"):
                    _recompute_cue_placement(m, video_dur=vdur)
    for m in matched_new:
        m.pop("_prior_reuse", None)

    # Optional Music lane Smart Re-Spot (when user explicitly includes `music` or clicks Re-Spot on the Music track)
    if "music" in active_lanes:
        cue_words = " ".join(str(x.get("label") or "") for x in (kept_cues + matched_new)[:12]).lower()
        if steer_positive:
            mood = steer_positive
        elif any(w in cue_words for w in ("sword", "mace", "fight", "blast", "explosion", "fire")):
            mood = "intense dramatic action percussion score underscore"
        elif any(w in cue_words for w in ("horror", "dark", "cave", "night", "storm", "temple")):
            mood = "dark atmospheric tension underscore drone"
        else:
            mood = "cinematic film underscore emotional pulse"
        has_vo = has_speech or any(x.get("lane") == "vo" and not x.get("muted") for x in kept_cues)
        m_gain = -14.0 - (5.5 if (out_sess.get("auto_duck_music") and has_vo) else 0.0)
        mus_rej = list(rej_by_lane.get("music") or [])
        raw_mus = {
            "id": "cue_mus_%s" % uuid.uuid4().hex[:6],
            "lane": "music",
            "start": round(t_in if use_range else 0.0, 4),
            "hit": round(t_in if use_range else 0.0, 4),
            "end": round(t_out if use_range else vdur, 4),
            "label": "Score · %s" % mood[:42].title(),
            "query": mood,
            "shape": "evolving",
            "gain_db": round(m_gain, 1),
            "fade_in": 0.5,
            "fade_out": 1.4,
            "confidence": 1.0,
            "source": "smart_respot",
            "rejected_paths": mus_rej,
        }
        mus_m = match_cue_to_library(index, raw_mus, peaks_fn=peaks_fn, top_n=24, exclude_paths=mus_rej, exclude_generated=True)
        if (not mus_m.get("candidates") or src_mode == "create_ai") and src_mode != "library":
            try:
                stg_m = FG.staging_dir(d_root)
                tks_m, eng_m = FG.synthesize_stem_cascade(
                    prompt="Low atmospheric cinematic tension drone underscore: %s, smooth steady texture, no vocals, no speech" % mood,
                    duration_s=min(10.0, max(5.0, float(raw_mus["end"]) - float(raw_mus["start"]))),
                    lane="ambience",
                    variations=1,
                    preferred_engine=preferred_create_engine,
                    model_dir=sfxgen_dir or FG.sfxgen_model_dir(d_root),
                    elevenlabs_key=elevenlabs_key,
                    index=index,
                    out_dir=stg_m,
                    style_profile=active_style_profile,
                )
                if tks_m:
                    sp_m = FG.persist_take_to_generated_library(tks_m[0], d_root, custom_title=raw_mus["label"])
                    cand_m = FG.take_to_spot_candidate(tks_m[0], sp_m)
                    mus_m["candidates"] = [cand_m] + list(mus_m.get("candidates") or [])
                    mus_m["selected"] = 0
                    mus_m["created_by"] = eng_m
                    mus_m["conductor_route"] = "ai_synthesized" if eng_m != "forge" else "hybrid_forged"
                    create_stats["created_stems"] = int(create_stats.get("created_stems") or 0) + 1
                    create_stats["created_cues"] = int(create_stats.get("created_cues") or 0) + 1
            except Exception:
                pass
        if mus_m.get("candidates"):
            _recompute_cue_placement(mus_m, video_dur=vdur)
            matched_new.append(mus_m)

    merged_cues = kept_cues + matched_new
    merged_cues.sort(key=lambda x: (
        float(x.get("timeline_in") if x.get("timeline_in") is not None else (x.get("hit") or x.get("start") or 0.0)),
        LANE_ORDER.index(x.get("lane")) if x.get("lane") in LANE_ORDER else 99,
    ))

    out_sess["cues"] = merged_cues
    out_sess["shots"] = shots
    out_sess["density"] = eff_density
    out_sess["sound_source"] = src_mode
    out_sess["created_sfx_stems"] = int(out_sess.get("created_sfx_stems") or 0) + int(create_stats.get("created_stems") or 0)
    out_sess["created_sfx_cues"] = sum(1 for x in merged_cues if x.get("created_by"))
    if create_stats.get("created_stems"):
        out_sess["created_sfx_engine"] = create_stats.get("engine_used") or out_sess.get("created_sfx_engine") or "local_ai"
    out_sess["last_respot"] = {
        "at": time.time(),
        "scope": scope_norm,
        "lanes": active_lanes,
        "kept_cues": len(kept_cues),
        "replaced_cues": len(matched_new),
        "created_cues": int(create_stats.get("created_cues") or 0),
        "created_stems": int(create_stats.get("created_stems") or 0),
        "engine_used": create_stats.get("engine_used") or "library",
        "steering_prompt": steer_clean,
    }
    out_sess["conductor_brief"] = CD.build_conductor_session_brief(
        merged_cues, cond_tier, active_style_profile, out_sess.get("guide_diagnosis") or {}, create_stats=create_stats,
    )
    if design_style and design_style != out_sess.get("design_style"):
        apply_design_style_to_session(out_sess, style_id=req_style, mode=("auto" if req_style == "auto" else "manual"), rec=rec)
    else:
        enrich_session_design_style(out_sess)
    return out_sess


def analyze_video_inout_segment(video_path, t_in, t_out, design_style="auto", vdir=None):
    """Inspect the user's marked [t_in, t_out] video portion with Local CLIP Vision AI + motion energy + active
    Sound Design Skill, returning an immediate visual sound prompt, recommended track, and alternative detected layers."""
    info = probe_video(video_path)
    vdur = max(0.2, float(info.get("duration") or 1.0))
    fps = max(1.0, float(info.get("fps") or 24.0))
    a = max(0.0, min(vdur - 0.08, float(t_in or 0.0)))
    b = max(a + max(0.12, 2.0 / fps), min(vdur, float(t_out if t_out is not None else (a + 2.5))))
    seg_dur = round(b - a, 2)

    style_id = str(design_style or "auto").strip().lower()
    if style_id not in SOUND_DESIGN_STYLES_BY_ID:
        style_id = "vertical_ott" if (int(info.get("height") or 0) > int(info.get("width") or 0)) else "cinema_drama"
    style = SOUND_DESIGN_STYLES_BY_ID[style_id]
    boost_set = set(style.get("boost_ids") or ())
    suppress_set = set(style.get("suppress_ids") or ())

    n_samples = 4 if seg_dur >= 1.2 else 2
    if n_samples == 2:
        sample_times = [round(a + seg_dur * 0.28, 3), round(a + seg_dur * 0.72, 3)]
    else:
        sample_times = [round(a + seg_dur * f, 3) for f in (0.15, 0.40, 0.65, 0.88)]
    frames = _decode_frames_at_times(info["path"], sample_times, max_dim=256)

    # Measure frame-to-frame visual motion energy inside [t_in, t_out] to pick peak hit offset & lane bias
    motion_scores = [0.0]
    for idx_f in range(1, len(frames)):
        diff = np.abs(frames[idx_f].astype(np.float32) - frames[idx_f - 1].astype(np.float32)).mean() / 255.0
        motion_scores.append(float(diff))
    peak_rel_idx = int(np.argmax(motion_scores)) if motion_scores else 0
    peak_time = sample_times[min(peak_rel_idx, len(sample_times) - 1)]
    max_motion = max(motion_scores) if motion_scores else 0.0

    vdir_use = vdir or vision_model_dir()
    if not vision_model_ready(vdir_use):
        # Graceful fallback if CLIP isn't downloaded yet: infer from duration, motion & active Sound Design Skill
        rec_lane = "hits" if (seg_dur <= 1.6 or max_motion >= 0.09) else ("ambience" if seg_dur >= 5.5 else "foley")
        base_desc = {
            "hits": "focused physical impact synced to visual beat",
            "foley": "close tactile movement and surface foley",
            "ambience": "continuous environmental room and location air",
            "transitions": "smooth transition movement accent",
        }[rec_lane]
        full_prompt = "%s, %s" % (base_desc, style["ai_directive"])
        return {
            "ok": True,
            "in_time": round(a, 4),
            "out_time": round(b, 4),
            "duration": seg_dur,
            "hit_time": round(peak_time, 4),
            "visual_label": base_desc.title(),
            "suggested_prompt": full_prompt,
            "recommended_lane": rec_lane,
            "style_id": style["id"],
            "style_name": style["short_name"],
            "style_directive": style["ai_directive"],
            "alternatives": [],
        }

    clip = ClipVision(vdir=vdir_use)
    try:
        bank_vecs = clip.bank_vectors()
        img_vecs = clip.embed_images(frames)
    finally:
        clip.close()

    sims = (img_vecs @ bank_vecs.T).copy()
    for k_b, row_b in enumerate(SPOT_BANK):
        if row_b[0] in boost_set:
            sims[:, k_b] += 0.032
        elif row_b[0] in suppress_set:
            sims[:, k_b] -= 0.140

    mean_sims = sims.mean(axis=0)
    peak_sims = sims[min(peak_rel_idx, len(sims) - 1)]

    # Pick top candidate in each sound-design lane (`foley`, `hits`, `ambience`, `transitions`)
    lane_picks = {}
    for ln in ("foley", "hits", "ambience", "transitions"):
        idxs = [k for k, r in enumerate(SPOT_BANK) if r[2] == ln and r[0] not in suppress_set]
        if not idxs:
            idxs = [k for k, r in enumerate(SPOT_BANK) if r[2] == ln]
        vec_use = peak_sims if ln in ("hits", "transitions") else mean_sims
        best_k = idxs[int(np.argmax(vec_use[idxs]))]
        row = SPOT_BANK[best_k]
        lane_picks[ln] = {
            "bank_id": row[0],
            "label": row[1],
            "lane": ln,
            "query": row[4],
            "score": round(float(vec_use[best_k]), 3),
        }

    # Intelligent lane choice from segment length + visual motion spike + CLIP confidence
    if seg_dur >= 6.0 and max_motion < 0.065:
        rec_lane = "ambience"
    elif (seg_dur <= 1.5 and max_motion >= 0.055) or max_motion >= 0.115 or (lane_picks["hits"]["score"] > lane_picks["foley"]["score"] + 0.025):
        rec_lane = "hits"
    else:
        rec_lane = "foley"

    chosen = lane_picks[rec_lane]
    # Concise, editable prompt combining detected visual action with the active Sound Design Skill's acoustic bar
    core_q = " ".join(str(chosen["query"]).split()[:6])
    suggested_prompt = "%s — %s" % (core_q, style["ai_directive"])
    alts = []
    for ln_alt in ("foley", "hits", "ambience", "transitions"):
        pk = lane_picks[ln_alt]
        q_short = " ".join(str(pk["query"]).split()[:6])
        alts.append({
            "lane": ln_alt,
            "label": pk["label"],
            "prompt": "%s — %s" % (q_short, style["ai_directive"]),
        })

    return {
        "ok": True,
        "in_time": round(a, 4),
        "out_time": round(b, 4),
        "duration": seg_dur,
        "hit_time": round(peak_time if rec_lane in ("hits", "transitions") else a, 4),
        "visual_label": chosen["label"],
        "suggested_prompt": suggested_prompt,
        "recommended_lane": rec_lane,
        "style_id": style["id"],
        "style_name": style["short_name"],
        "style_directive": style["ai_directive"],
        "alternatives": alts,
    }


# ------------------------------------------------------------------ Premiere Pro (.xml) & DaVinci Resolve (.fcpxml) Exporters
def _fps_rate_spec(fps):
    """Map floating-point video FPS to exact Premiere (timebase, ntsc) and FCPXML rational frameDuration."""
    table = [
        (23.976, 24, True, 1001, 24000),
        (24.0, 24, False, 100, 2400),
        (25.0, 25, False, 100, 2500),
        (29.97, 30, True, 1001, 30000),
        (30.0, 30, False, 100, 3000),
        (48.0, 48, False, 100, 4800),
        (50.0, 50, False, 100, 5000),
        (59.94, 60, True, 1001, 60000),
        (60.0, 60, False, 100, 6000),
    ]
    best = min(table, key=lambda r: abs(r[0] - float(fps or 24.0)))
    if abs(best[0] - float(fps or 24.0)) <= 0.15:
        return {"fps": best[1] * (1000.0 / 1001.0) if best[2] else float(best[1]),
                "timebase": best[1], "ntsc": best[2], "fd_num": best[3], "fd_den": best[4]}
    tb = max(1, int(round(float(fps or 24.0))))
    return {"fps": float(tb), "timebase": tb, "ntsc": False, "fd_num": 1, "fd_den": tb}


def _file_url(path):
    p = os.path.abspath(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p
    return "file://localhost" + urllib.parse.quote(p, safe="/:")


def _db_to_linear(db):
    return round(float(10.0 ** (float(db) / 20.0)), 5)


def _pack_non_overlapping_lanes(items):
    """Greedy zero-overlap lane packer so no two clips ever collide on the same Premiere/Resolve audio track."""
    lanes = []
    for it in sorted(items, key=lambda x: (x["start_f"], x["end_f"])):
        placed = False
        for lane in lanes:
            if lane[-1]["end_f"] <= it["start_f"]:
                lane.append(it)
                placed = True
                break
        if not placed:
            lanes.append([it])
    return lanes


def _write_premiere_xmeml(out_xml, video, exported_cues, rate):
    fps = rate["fps"]
    tb_str = str(rate["timebase"])
    ntsc_str = "TRUE" if rate["ntsc"] else "FALSE"
    total_frames = max(1, int(round(float(video["duration"]) * fps)))

    def add_rate(parent):
        r = ET.SubElement(parent, "rate")
        ET.SubElement(r, "timebase").text = tb_str
        ET.SubElement(r, "ntsc").text = ntsc_str
        return r

    root = ET.Element("xmeml", {"version": "4"})
    seq = ET.SubElement(root, "sequence", {"id": "searchfx-seq-1"})
    ET.SubElement(seq, "name").text = "%s — Search FX Spotted" % video["stem"]
    ET.SubElement(seq, "duration").text = str(total_frames)
    add_rate(seq)
    tc = ET.SubElement(seq, "timecode")
    add_rate(tc)
    ET.SubElement(tc, "string").text = "00:00:00:00"
    ET.SubElement(tc, "frame").text = "0"
    ET.SubElement(tc, "displayformat").text = "DF" if rate["ntsc"] and rate["timebase"] in (30, 60) else "NDF"

    media = ET.SubElement(seq, "media")
    # --- VIDEO TRACK V1 ---
    v_sec = ET.SubElement(media, "video")
    v_fmt = ET.SubElement(v_sec, "format")
    v_sc = ET.SubElement(v_fmt, "samplecharacteristics")
    add_rate(v_sc)
    ET.SubElement(v_sc, "width").text = str(video["width"])
    ET.SubElement(v_sc, "height").text = str(video["height"])
    ET.SubElement(v_sc, "anamorphic").text = "FALSE"
    ET.SubElement(v_sc, "pixelaspectratio").text = "square"
    ET.SubElement(v_sc, "fielddominance").text = "none"

    v_trk = ET.SubElement(v_sec, "track")
    ET.SubElement(v_trk, "enabled").text = "TRUE"
    ET.SubElement(v_trk, "locked").text = "FALSE"
    v_ci = ET.SubElement(v_trk, "clipitem", {"id": "clipitem-video-1"})
    ET.SubElement(v_ci, "name").text = video["name"]
    ET.SubElement(v_ci, "enabled").text = "TRUE"
    ET.SubElement(v_ci, "duration").text = str(total_frames)
    add_rate(v_ci)
    ET.SubElement(v_ci, "start").text = "0"
    ET.SubElement(v_ci, "end").text = str(total_frames)
    ET.SubElement(v_ci, "in").text = "0"
    ET.SubElement(v_ci, "out").text = str(total_frames)
    v_file = ET.SubElement(v_ci, "file", {"id": "file-video-1"})
    ET.SubElement(v_file, "name").text = video["name"]
    ET.SubElement(v_file, "pathurl").text = _file_url(video["path"])
    add_rate(v_file)
    ET.SubElement(v_file, "duration").text = str(total_frames)
    vf_m = ET.SubElement(v_file, "media")
    vf_v = ET.SubElement(vf_m, "video")
    vf_vsc = ET.SubElement(vf_v, "samplecharacteristics")
    add_rate(vf_vsc)
    ET.SubElement(vf_vsc, "width").text = str(video["width"])
    ET.SubElement(vf_vsc, "height").text = str(video["height"])
    if video.get("has_audio"):
        vf_a = ET.SubElement(vf_m, "audio")
        vf_asc = ET.SubElement(vf_a, "samplecharacteristics")
        ET.SubElement(vf_asc, "depth").text = "16"
        ET.SubElement(vf_asc, "samplerate").text = "48000"
        ET.SubElement(vf_a, "channelcount").text = "2"

    # --- AUDIO SECTION ---
    a_sec = ET.SubElement(media, "audio")
    ET.SubElement(a_sec, "numOutputChannels").text = "2"
    a_fmt = ET.SubElement(a_sec, "format")
    a_sc = ET.SubElement(a_fmt, "samplecharacteristics")
    ET.SubElement(a_sc, "depth").text = "24"
    ET.SubElement(a_sc, "samplerate").text = "48000"

    file_defs_written = set()
    clip_counter = [1]

    def append_audio_track(track_title, clip_rows, enabled=True):
        trk = ET.SubElement(a_sec, "track")
        ET.SubElement(trk, "name").text = track_title
        ET.SubElement(trk, "enabled").text = "TRUE" if enabled else "FALSE"
        ET.SubElement(trk, "locked").text = "FALSE"
        for cr in clip_rows:
            cid = "sfx-clip-%d" % clip_counter[0]
            clip_counter[0] += 1
            ci = ET.SubElement(trk, "clipitem", {"id": cid})
            ET.SubElement(ci, "name").text = cr["clip_label"]
            ET.SubElement(ci, "enabled").text = "TRUE"
            ET.SubElement(ci, "duration").text = str(cr["file_frames"])
            add_rate(ci)
            ET.SubElement(ci, "start").text = str(cr["start_f"])
            ET.SubElement(ci, "end").text = str(cr["end_f"])
            ET.SubElement(ci, "in").text = str(cr["in_f"])
            ET.SubElement(ci, "out").text = str(cr["out_f"])

            fid = cr["file_id"]
            if fid not in file_defs_written:
                file_defs_written.add(fid)
                fe = ET.SubElement(ci, "file", {"id": fid})
                ET.SubElement(fe, "name").text = os.path.basename(cr["copied_path"])
                ET.SubElement(fe, "pathurl").text = _file_url(cr["copied_path"])
                add_rate(fe)
                ET.SubElement(fe, "duration").text = str(cr["file_frames"])
                fm = ET.SubElement(fe, "media")
                fa = ET.SubElement(fm, "audio")
                fasc = ET.SubElement(fa, "samplecharacteristics")
                ET.SubElement(fasc, "depth").text = str(cr.get("bits") or 24)
                ET.SubElement(fasc, "samplerate").text = str(cr.get("sr") or 48000)
                ET.SubElement(fa, "channelcount").text = str(max(1, int(cr.get("ch") or 2)))
            else:
                ET.SubElement(ci, "file", {"id": fid})

            st_tr = ET.SubElement(ci, "sourcetrack")
            ET.SubElement(st_tr, "mediatype").text = "audio"
            ET.SubElement(st_tr, "trackindex").text = "1"

            # Native Premiere Audio Levels gain filter
            flt = ET.SubElement(ci, "filter")
            eff = ET.SubElement(flt, "effect")
            ET.SubElement(eff, "name").text = "Audio Levels"
            ET.SubElement(eff, "effectid").text = "audiolevels"
            ET.SubElement(eff, "effectcategory").text = "audiolevels"
            ET.SubElement(eff, "effecttype").text = "audiolevels"
            ET.SubElement(eff, "mediatype").text = "audio"
            prm = ET.SubElement(eff, "parameter", {"authoringApp": "PremierePro"})
            ET.SubElement(prm, "parameterid").text = "level"
            ET.SubElement(prm, "name").text = "Level"
            ET.SubElement(prm, "valuemin").text = "0"
            ET.SubElement(prm, "valuemax").text = "3.98109"
            ET.SubElement(prm, "value").text = str(_db_to_linear(cr["gain_db"]))

    # A1: Guide / Scratch Dialogue Audio from Video (when present)
    if video.get("has_audio"):
        g_trk = ET.SubElement(a_sec, "track")
        ET.SubElement(g_trk, "name").text = "Video_Dialogue_Guide"
        ET.SubElement(g_trk, "enabled").text = "TRUE"
        ET.SubElement(g_trk, "locked").text = "FALSE"
        g_ci = ET.SubElement(g_trk, "clipitem", {"id": "clipitem-video-audio-1"})
        ET.SubElement(g_ci, "name").text = video["name"]
        ET.SubElement(g_ci, "enabled").text = "TRUE"
        ET.SubElement(g_ci, "duration").text = str(total_frames)
        add_rate(g_ci)
        ET.SubElement(g_ci, "start").text = "0"
        ET.SubElement(g_ci, "end").text = str(total_frames)
        ET.SubElement(g_ci, "in").text = "0"
        ET.SubElement(g_ci, "out").text = str(total_frames)
        ET.SubElement(g_ci, "file", {"id": "file-video-1"})
        gst = ET.SubElement(g_ci, "sourcetrack")
        ET.SubElement(gst, "mediatype").text = "audio"
        ET.SubElement(gst, "trackindex").text = "1"

    # A2..A5+: Active SFX Lanes (packed with zero overlaps)
    for ln in LANE_ORDER:
        items = [x for x in exported_cues if x["lane"] == ln and not x["is_alt"]]
        if not items:
            continue
        sub_lanes = _pack_non_overlapping_lanes(items)
        base_title = LANE_META[ln]["track_name"]
        for idx_l, sub in enumerate(sub_lanes):
            title = base_title if len(sub_lanes) == 1 else "%s_%d" % (base_title, idx_l + 1)
            append_audio_track(title, sub, enabled=True)

    # Bottom Muted Track(s): Alternates (Pick #2 ready right underneath on the timeline!)
    alt_items = [x for x in exported_cues if x["is_alt"]]
    if alt_items:
        alt_lanes = _pack_non_overlapping_lanes(alt_items)
        for idx_l, sub in enumerate(alt_lanes):
            title = "SFX_Alternates_Muted" if len(alt_lanes) == 1 else "SFX_Alternates_Muted_%d" % (idx_l + 1)
            append_audio_track(title, sub, enabled=False)

    # Sequence Markers explaining every spotted cue + user timeline markers
    for um in (video.get("_user_markers") or []):
        mk = ET.SubElement(seq, "marker")
        ET.SubElement(mk, "name").text = str(um.get("name") or "Marker")
        ET.SubElement(mk, "comment").text = str(um.get("note") or um.get("color") or "")
        ET.SubElement(mk, "in").text = str(max(0, min(total_frames - 1, int(round(float(um.get("time") or 0.0) * fps)))))
        ET.SubElement(mk, "out").text = "-1"
    for cr in [x for x in exported_cues if not x["is_alt"]]:
        mk = ET.SubElement(seq, "marker")
        ET.SubElement(mk, "name").text = "[%s] %s" % (cr["lane"].upper(), cr["cue_label"])
        ET.SubElement(mk, "comment").text = "Query: %s | Sound: %s" % (cr["query"], cr["sound_name"])
        ET.SubElement(mk, "in").text = str(cr["hit_f"])
        ET.SubElement(mk, "out").text = "-1"

    ET.indent(root, space="  ")
    xml_bytes = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(root, encoding="utf-8")
    with open(out_xml, "wb") as f:
        f.write(xml_bytes)


def _fmt_fcpxml_time(frames, rate):
    """Exact rational FCPXML time string aligned to frameDuration (`frames * fd_num / fd_den` s)."""
    num = int(frames) * int(rate["fd_num"])
    den = int(rate["fd_den"])
    fr = fractions.Fraction(num, den)
    if fr.numerator == 0:
        return "0s"
    if fr.denominator == 1:
        return "%ds" % fr.numerator
    # Keep denominator a multiple of frame rate convention for Resolve compatibility
    return "%d/%ds" % (num, den)


def _write_resolve_fcpxml(out_fcpxml, video, exported_cues, rate):
    fps = rate["fps"]
    total_frames = max(1, int(round(float(video["duration"]) * fps)))
    fd_str = "%d/%ds" % (rate["fd_num"], rate["fd_den"])
    tot_str = _fmt_fcpxml_time(total_frames, rate)

    root = ET.Element("fcpxml", {"version": "1.10"})
    res = ET.SubElement(root, "resources")
    ET.SubElement(res, "format", {
        "id": "r1",
        "name": "FFVideoFormatRateUndefined",
        "frameDuration": fd_str,
        "width": str(video["width"]),
        "height": str(video["height"]),
    })
    v_asset = ET.SubElement(res, "asset", {
        "id": "r_vid",
        "name": video["name"],
        "start": "0s",
        "duration": tot_str,
        "hasVideo": "1",
        "hasAudio": "1" if video.get("has_audio") else "0",
        "format": "r1",
        "audioSources": "1" if video.get("has_audio") else "0",
        "audioChannels": "2",
        "audioRate": "48000",
    })
    ET.SubElement(v_asset, "media-rep", {"kind": "original-media", "src": _file_url(video["path"])})

    written_assets = set()
    for cr in exported_cues:
        aid = "r_" + cr["file_id"].replace("-", "_")
        cr["fcp_asset_id"] = aid
        if aid in written_assets:
            continue
        written_assets.add(aid)
        a_el = ET.SubElement(res, "asset", {
            "id": aid,
            "name": os.path.basename(cr["copied_path"]),
            "start": "0s",
            "duration": _fmt_fcpxml_time(cr["file_frames"], rate),
            "hasVideo": "0",
            "hasAudio": "1",
            "audioSources": "1",
            "audioChannels": str(max(1, int(cr.get("ch") or 2))),
            "audioRate": str(cr.get("sr") or 48000),
        })
        ET.SubElement(a_el, "media-rep", {"kind": "original-media", "src": _file_url(cr["copied_path"])})

    lib = ET.SubElement(root, "library")
    ev = ET.SubElement(lib, "event", {"name": "Search FX Spotted"})
    proj = ET.SubElement(ev, "project", {"name": "%s — Search FX Spotted" % video["stem"]})
    seq = ET.SubElement(proj, "sequence", {
        "format": "r1",
        "duration": tot_str,
        "tcStart": "0s",
        "tcFormat": "DF" if rate["ntsc"] and rate["timebase"] in (30, 60) else "NDF",
        "audioLayout": "stereo",
        "audioRate": "48k",
    })
    spine = ET.SubElement(seq, "spine")
    v_clip = ET.SubElement(spine, "asset-clip", {
        "ref": "r_vid",
        "offset": "0s",
        "name": video["name"],
        "start": "0s",
        "duration": tot_str,
        "format": "r1",
        "tcFormat": "NDF",
    })

    # Attach active SFX cues as connected audio lanes (-1, -2, -3, ...) under the primary video clip
    lane_idx = -1
    for ln in LANE_ORDER:
        items = [x for x in exported_cues if x["lane"] == ln and not x["is_alt"]]
        if not items:
            continue
        for sub in _pack_non_overlapping_lanes(items):
            for cr in sub:
                dur_f = max(1, cr["end_f"] - cr["start_f"])
                ac = ET.SubElement(v_clip, "asset-clip", {
                    "ref": cr["fcp_asset_id"],
                    "lane": str(lane_idx),
                    "offset": _fmt_fcpxml_time(cr["start_f"], rate),
                    "name": cr["clip_label"],
                    "start": _fmt_fcpxml_time(cr["in_f"], rate),
                    "duration": _fmt_fcpxml_time(dur_f, rate),
                    "audioRole": "effects.%s" % ln,
                })
                ET.SubElement(ac, "adjust-volume", {"amount": "%.1fdB" % float(cr["gain_db"])})
            lane_idx -= 1

    # Disabled Alternates lane (`enabled="0"`) so Resolve/FCP editors can audition Pick #2 right on the timeline
    alt_items = [x for x in exported_cues if x["is_alt"]]
    for sub in _pack_non_overlapping_lanes(alt_items):
        for cr in sub:
            dur_f = max(1, cr["end_f"] - cr["start_f"])
            ac = ET.SubElement(v_clip, "asset-clip", {
                "ref": cr["fcp_asset_id"],
                "lane": str(lane_idx),
                "offset": _fmt_fcpxml_time(cr["start_f"], rate),
                "name": "[ALT 2] " + cr["clip_label"],
                "start": _fmt_fcpxml_time(cr["in_f"], rate),
                "duration": _fmt_fcpxml_time(dur_f, rate),
                "audioRole": "effects.alternates",
                "enabled": "0",
            })
            ET.SubElement(ac, "adjust-volume", {"amount": "%.1fdB" % float(cr["gain_db"])})
        lane_idx -= 1

    for um in (video.get("_user_markers") or []):
        mf = max(0, min(total_frames - 1, int(round(float(um.get("time") or 0.0) * fps))))
        ET.SubElement(v_clip, "marker", {
            "start": _fmt_fcpxml_time(mf, rate),
            "duration": fd_str,
            "value": "%s%s" % (um.get("name") or "Marker", (" — " + um["note"]) if um.get("note") else ""),
        })
    for cr in [x for x in exported_cues if not x["is_alt"]]:
        ET.SubElement(v_clip, "marker", {
            "start": _fmt_fcpxml_time(cr["hit_f"], rate),
            "duration": fd_str,
            "value": "[%s] %s — %s" % (cr["lane"].upper(), cr["cue_label"], cr["sound_name"]),
        })

    ET.indent(root, space="  ")
    xml_bytes = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding="utf-8")
    with open(out_fcpxml, "wb") as f:
        f.write(xml_bytes)


def export_spot_package(plan, index, dest_parent, include_alternates=True):
    """Copy used SFX files into a self-contained project folder (never modifying originals) and generate
    validated Premiere Pro (.xml) + DaVinci Resolve / Final Cut Pro (.fcpxml) timelines."""
    if not plan or not plan.get("video"):
        raise ValueError("No spotted video session to export yet.")
    video = plan["video"]
    dest_parent = os.path.realpath(os.path.abspath(os.path.expanduser(str(dest_parent or "").strip())))
    if not dest_parent or not os.path.isdir(dest_parent):
        raise ValueError("Destination folder not found: %s" % dest_parent)

    safe_stem = re.sub(r"[^A-Za-z0-9._\- ]+", "_", video["stem"]).strip() or "Video"
    pkg_dir = os.path.join(dest_parent, "SearchFX_Spotted_%s" % safe_stem)
    sfx_dir = os.path.join(pkg_dir, "SFX")
    os.makedirs(sfx_dir, exist_ok=True)

    rate = _fps_rate_spec(video.get("fps") or 24.0)
    fps = rate["fps"]
    total_frames = max(1, int(round(float(video["duration"]) * fps)))

    copied_map = {}   # original_path -> (copied_path, file_id)
    file_seq = [1]

    def stage_audio_copy(orig_path):
        rp = os.path.realpath(orig_path)
        if rp in copied_map:
            return copied_map[rp]
        if not os.path.isfile(rp):
            return None, None
        base = os.path.basename(rp)
        stem, ext = os.path.splitext(base)
        out_p = os.path.join(sfx_dir, base)
        n = 2
        while os.path.exists(out_p) and os.path.realpath(out_p) != rp:
            # If already identical size from an earlier export of this scene, reuse it cleanly
            if os.path.getsize(out_p) == os.path.getsize(rp):
                break
            out_p = os.path.join(sfx_dir, "%s_%d%s" % (stem, n, ext))
            n += 1
        if not os.path.exists(out_p):
            shutil.copy2(rp, out_p)
        fid = "sfx-file-%d" % file_seq[0]
        file_seq[0] += 1
        copied_map[rp] = (out_p, fid)
        return out_p, fid

    exported_cues = []
    track_fx_map = plan.get("track_fx") if isinstance(plan.get("track_fx"), dict) else {}
    wet_rendered_count = [0]

    # Include non-destructively AI-cleaned Video Guide audio stem on VO lane when present & unmuted
    guide_ov_p = str(plan.get("guide_override_path") or "").strip()
    if guide_ov_p and os.path.isfile(guide_ov_p) and not plan.get("guide_muted"):
        g_copied, g_fid = stage_audio_copy(guide_ov_p)
        if g_copied:
            g_lbl = str(plan.get("guide_override_label") or "AI Cleaned Guide Dialogue").strip()
            exported_cues.append({
                "lane": "vo",
                "is_alt": False,
                "is_dry_backup": False,
                "is_wet_fx": False,
                "cue_label": g_lbl,
                "query": "cleaned dialogue guide",
                "sound_name": os.path.basename(g_copied),
                "clip_label": "[CLEAN GUIDE] %s" % g_lbl,
                "copied_path": g_copied,
                "file_id": g_fid,
                "file_frames": total_frames,
                "start_f": 0,
                "end_f": total_frames,
                "in_f": 0,
                "out_f": total_frames,
                "hit_f": 0,
                "gain_db": 0.0,
                "sr": 48000,
                "ch": 2,
                "bits": 24,
            })

    for cue in (plan.get("cues") or []):
        if cue.get("muted"):
            continue
        cands = cue.get("candidates") or []
        if not cands:
            continue
        _recompute_cue_placement(cue, video_dur=video["duration"])
        sel = min(max(0, int(cue.get("selected") or 0)), len(cands) - 1)
        ln_key = cue.get("lane") or "hits"
        cue_fx = FX.normalize_fx_chain(cue.get("fx"), legacy_cue=cue)
        trk_fx = FX.normalize_fx_chain(track_fx_map.get(ln_key)) if isinstance(track_fx_map.get(ln_key), dict) else None
        cue_has_fx = FX.has_active_fx(cue_fx) or bool(trk_fx and FX.has_active_fx(trk_fx))

        picks_to_write = [(sel, False, cue_has_fx)]
        if include_alternates and cue_has_fx:
            # Option 2A: Place untouched Raw Dry WAV muted right underneath the Wet FX clip on Alternates!
            picks_to_write.append((sel, True, False))
        if include_alternates and len(cands) > 1:
            alt_idx = 1 if sel == 0 else 0
            picks_to_write.append((alt_idx, True, False))

        for c_idx, is_alt, render_wet in picks_to_write:
            cand = cands[c_idx]
            orig_p = cand.get("path")
            if not orig_p and index is not None and isinstance(cand.get("i"), int) and 0 <= cand["i"] < len(index.recs):
                orig_p = index.path(index.recs[cand["i"]])
            if not orig_p:
                continue

            if is_alt and c_idx != sel:
                tmp_cue = dict(cue, selected=c_idx)
                _recompute_cue_placement(tmp_cue, video_dur=video["duration"])
                t_in, t_out, s_in = tmp_cue["timeline_in"], tmp_cue["timeline_out"], tmp_cue["source_in"]
            else:
                t_in, t_out, s_in = cue["timeline_in"], cue["timeline_out"], cue["source_in"]

            wet_info = None
            if render_wet and sf is not None:
                safe_cid = re.sub(r"[^A-Za-z0-9_-]+", "", str(cue.get("id") or "cue"))
                orig_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(os.path.basename(orig_p))[0])[:44]
                wet_p = os.path.join(sfx_dir, "%s__FX_%s.wav" % (orig_stem, safe_cid))
                wet_info = FX.render_cue_wet_wav(orig_p, s_in, max(0.08, t_out - t_in), cue, track_fx=trk_fx, out_wav=wet_p, sr=48000)

            if wet_info and os.path.isfile(wet_info["path"]):
                copied_p = wet_info["path"]
                fid = "sfx-fx-file-%d" % file_seq[0]
                file_seq[0] += 1
                copied_map[copied_p] = (copied_p, fid)
                wet_rendered_count[0] += 1
                file_frames = max(1, int(round(float(wet_info["dur"]) * fps)))
                start_f = max(0, min(total_frames - 1, int(round(t_in * fps))))
                end_f = min(total_frames, start_f + file_frames)
                dur_f = max(1, end_f - start_f)
                in_f = 0
                out_f = min(file_frames, dur_f)
                fx_tag = ", ".join((wet_info.get("fx_modules") or ["FX"])[:3])
                clip_lbl = "%s [FX: %s] — %s" % (cue.get("label") or "Cue", fx_tag, cand.get("name") or os.path.basename(orig_p))
                c_sr, c_ch, c_bits = 48000, 2, 24
            else:
                copied_p, fid = stage_audio_copy(orig_p)
                if not copied_p:
                    continue
                sdur = max(0.15, float(cand.get("dur") or 1.0))
                file_frames = max(1, int(round(sdur * fps)))
                start_f = max(0, min(total_frames - 1, int(round(t_in * fps))))
                dur_f = max(1, int(round((t_out - t_in) * fps)))
                in_f = max(0, min(file_frames - 1, int(round(s_in * fps))))
                if in_f + dur_f > file_frames:
                    dur_f = max(1, file_frames - in_f)
                end_f = min(total_frames, start_f + dur_f)
                dur_f = max(1, end_f - start_f)
                out_f = min(file_frames, in_f + dur_f)
                prefix = "[DRY RAW] " if (is_alt and c_idx == sel and cue_has_fx) else ""
                clip_lbl = "%s%s — %s" % (prefix, cue.get("label") or "Cue", cand.get("name") or os.path.basename(copied_p))
                c_sr = cand.get("sr") or 48000
                c_ch = cand.get("ch") or 2
                c_bits = cand.get("bits") or 24

            hit_f = max(start_f, min(end_f, int(round((float(cue.get("hit") or t_in) + float(cue.get("nudge_sec") or 0.0)) * fps))))

            exported_cues.append({
                "lane": ln_key,
                "is_alt": is_alt,
                "is_dry_backup": bool(is_alt and c_idx == sel and cue_has_fx),
                "is_wet_fx": bool(wet_info),
                "cue_label": cue.get("label") or cue.get("query") or "SFX",
                "query": cue.get("query") or "",
                "sound_name": cand.get("name") or os.path.basename(copied_p),
                "clip_label": clip_lbl,
                "copied_path": copied_p,
                "file_id": fid,
                "file_frames": file_frames,
                "start_f": start_f,
                "end_f": end_f,
                "in_f": in_f,
                "out_f": out_f,
                "hit_f": hit_f,
                "gain_db": float(cue.get("gain_db") if cue.get("gain_db") is not None else -6.0),
                "sr": c_sr,
                "ch": c_ch,
                "bits": c_bits,
            })

    premiere_xml = os.path.join(pkg_dir, "%s_SearchFX_Premiere.xml" % safe_stem)
    resolve_fcpxml = os.path.join(pkg_dir, "%s_SearchFX_Resolve.fcpxml" % safe_stem)
    video_with_markers = dict(video, _user_markers=list(plan.get("markers") or []))
    _write_premiere_xmeml(premiere_xml, video_with_markers, exported_cues, rate)
    _write_resolve_fcpxml(resolve_fcpxml, video_with_markers, exported_cues, rate)

    readme_p = os.path.join(pkg_dir, "README_IMPORT.txt")
    L.write_text(readme_p, "\n".join([
        "Search FX — Video Spotter Timeline Package",
        "==========================================",
        "Video: %s (%.2fs @ %.3f fps, %dx%d)" % (video["name"], video["duration"], video["fps"], video["width"], video["height"]),
        "Copied Sound Files: %d audio files in SFX/ (original library untouched)" % len(copied_map),
        "",
        "Adobe Premiere Pro:",
        "  - Drag '%s' into your Premiere Project panel (or choose File > Import)." % os.path.basename(premiere_xml),
        "  - Open the imported '%s — Search FX Spotted' sequence." % video["stem"],
        "  - Pick #2 alternates sit on the muted bottom track ('SFX_Alternates_Muted') for 1-click swapping.",
        "",
        "DaVinci Resolve / Final Cut Pro:",
        "  - Drag '%s' into Resolve's Media Pool (or choose File > Import > Timeline...)." % os.path.basename(resolve_fcpxml),
        "",
    ]))

    return {
        "ok": True,
        "folder": pkg_dir,
        "sfx_dir": sfx_dir,
        "premiere_xml": premiere_xml,
        "resolve_fcpxml": resolve_fcpxml,
        "copied_files": len(copied_map),
        "wet_fx_files": wet_rendered_count[0],
        "placed_clips": sum(1 for x in exported_cues if not x["is_alt"]),
        "alt_clips": sum(1 for x in exported_cues if x["is_alt"]),
    }


def open_in_nle(target, xml_path, fcpxml_path, pkg_dir):
    """Launch or hand off the exported timeline directly to Premiere Pro, DaVinci Resolve, Finder, or File Explorer."""
    fm_name = "File Explorer" if sys.platform == "win32" else "Finder"
    if sys.platform not in ("darwin", "win32"):
        return {"ok": False, "error": "Direct NLE launch is available on macOS and Windows."}
    t = str(target or "").lower()
    if t in ("finder", "explorer"):
        L.open_folder(pkg_dir)
        return {"ok": True, "opened": fm_name}
    if t == "premiere":
        if sys.platform == "win32":
            import appdata as A
            inst = A.detect_nles(force=True)["installed"].get("premiere")
            if inst and os.path.isfile(inst["app"]):
                try:
                    subprocess.Popen([inst["app"], os.path.normpath(xml_path)], **L.subproc_kw())
                    return {"ok": True, "opened": inst["full_name"], "file": xml_path}
                except Exception:
                    pass
            L.reveal_in_file_manager(xml_path)
            return {"ok": True, "opened": fm_name, "note": "Premiere Pro wasn't detected in Program Files; revealed the Premiere .xml in File Explorer to drag into Premiere."}
        prem_apps = []
        try:
            for e in sorted(os.listdir("/Applications"), reverse=True):
                full = os.path.join("/Applications", e)
                if "premiere pro" in e.lower():
                    if e.endswith(".app") and os.path.isdir(full):
                        prem_apps.append(full)
                    elif os.path.isdir(full):
                        for sub in sorted(os.listdir(full), reverse=True):
                            if "premiere pro" in sub.lower() and sub.endswith(".app") and "uninstall" not in sub.lower():
                                prem_apps.append(os.path.join(full, sub))
        except OSError:
            pass
        for app_name in prem_apps + ["Adobe Premiere Pro", "Adobe Premiere Pro 2027", "Adobe Premiere Pro 2026", "Adobe Premiere Pro 2025"]:
            rc = subprocess.run(["open", "-a", app_name, xml_path], capture_output=True)
            if rc.returncode == 0:
                return {"ok": True, "opened": os.path.splitext(os.path.basename(app_name))[0], "file": xml_path}
        L.reveal_in_file_manager(xml_path)
        return {"ok": True, "opened": fm_name, "note": "Premiere Pro wasn't detected by standard name; revealed the Premiere .xml in Finder to drag into Premiere."}
    if t == "resolve":
        # Try DaVinci Resolve's built-in local Python Scripting API first if Resolve is running with scripting enabled
        if sys.platform == "win32":
            pdata = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
            script_mod = os.path.join(pdata, "Blackmagic Design", "DaVinci Resolve", "Support", "Developer", "Scripting", "Modules")
        else:
            script_mod = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"
        if os.path.isdir(script_mod):
            try:
                if script_mod not in sys.path:
                    sys.path.insert(0, script_mod)
                import DaVinciResolveScript as dvr  # type: ignore
                res_app = dvr.scriptapp("Resolve")
                if res_app:
                    pm = res_app.GetProjectManager()
                    proj = pm.GetCurrentProject() if pm else None
                    mp = proj.GetMediaPool() if proj else None
                    if mp:
                        tl = mp.ImportTimelineFromFile(fcpxml_path)
                        if tl:
                            return {"ok": True, "opened": "DaVinci Resolve (Imported directly into open project)", "file": fcpxml_path}
            except Exception:
                pass
        if sys.platform == "win32":
            import appdata as A
            inst = A.detect_nles(force=True)["installed"].get("resolve")
            if inst and os.path.isfile(inst["app"]):
                try:
                    subprocess.Popen([inst["app"], os.path.normpath(fcpxml_path)], **L.subproc_kw())
                    return {"ok": True, "opened": "DaVinci Resolve", "file": fcpxml_path}
                except Exception:
                    pass
            L.reveal_in_file_manager(fcpxml_path)
            return {"ok": True, "opened": fm_name, "note": "DaVinci Resolve wasn't found in Program Files; revealed the .fcpxml in File Explorer."}
        rc = subprocess.run(["open", "-a", "DaVinci Resolve", fcpxml_path], capture_output=True)
        if rc.returncode == 0:
            return {"ok": True, "opened": "DaVinci Resolve", "file": fcpxml_path}
        L.reveal_in_file_manager(fcpxml_path)
        return {"ok": True, "opened": fm_name, "note": "DaVinci Resolve wasn't found in Applications; revealed the .fcpxml in Finder."}
    raise ValueError("Unknown target: %s" % target)


# ------------------------------------------------------------------ Subprocess Worker Entry Point (`--sfx-run spotter`)
def main(argv=None):
    L.enable_background_qos()
    import argparse
    ap = argparse.ArgumentParser(description="Search FX Video Spotter worker")
    ap.add_argument("--video", default="")
    ap.add_argument("--respot-in", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", default="auto", choices=("auto", "local", "gemini"))
    ap.add_argument("--density", default="balanced", choices=("sparse", "balanced", "rich"))
    ap.add_argument("--style", default="auto")
    ap.add_argument("--sound-source", default="smart", choices=FG.VALID_SOUND_SOURCES)
    a = ap.parse_args(argv)
    if not a.video and not a.respot_in:
        ap.error("one of --video or --respot-in is required")

    def emit(phase, done=0, total=1):
        print("@@" + json.dumps({"phase": phase, "done": done, "total": total}), flush=True)

    emit("load_index", 0, 1)
    if os.environ.get("SFX_APP") == "1":
        import appdata as A
        os.environ.setdefault("SFX_MODELS", A.model_dir())
        ix = L.Index(sources=A.sources())
        cfg = A.load_settings()
        gem_key = str(cfg.get("gemini_api_key") or os.environ.get("SFX_GEMINI_API_KEY") or "").strip()
        xi_key = str(cfg.get("elevenlabs_api_key") or os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
        pref_c_eng = str(cfg.get("create_sfx_engine") or "forge")
        d_root = A.data_dir()
        vdir = vision_model_dir(d_root)
        sg_dir = A.sfxgen_dir()
        cd_dir = A.conductor_dir()
        cd_mode = str(cfg.get("conductor_mode") or "auto")
        peaks_cache = os.path.join(A.cache_dir(), "peaks")
    else:
        ix = L.Index()
        gem_key = str(os.environ.get("SFX_GEMINI_API_KEY") or "").strip()
        xi_key = str(os.environ.get("SFX_ELEVENLABS_API_KEY") or "").strip()
        pref_c_eng = "forge"
        d_root = os.environ.get("SFX_DATA") or tempfile.gettempdir()
        vdir = vision_model_dir()
        sg_dir = FG.sfxgen_model_dir(d_root)
        cd_dir = CD.conductor_model_dir(d_root)
        cd_mode = "auto"
        peaks_cache = None

    def cached_peaks(index, r):
        if peaks_cache:
            key = r.get("fp") or hashlib.sha1(r["rel"].encode("utf-8", "replace")).hexdigest()[:20]
            os.makedirs(peaks_cache, exist_ok=True)
            cp = os.path.join(peaks_cache, "%s.json" % key)
            pks = L.read_json(cp)
            if isinstance(pks, list) and len(pks) >= 32:
                return pks
            pks = L.waveform_peaks(r, index.path(r), bins=160)
            if pks:
                try:
                    L.write_json(cp, pks)
                except OSError:
                    pass
            return pks
        return L.waveform_peaks(r, index.path(r), bins=160)

    if a.respot_in:
        req = L.read_json(a.respot_in) or {}
        res = respot_existing_session(
            req.get("session") or {},
            ix,
            scope=req.get("scope") or "other_tracks",
            lanes=req.get("lanes"),
            in_time=req.get("in_time"),
            out_time=req.get("out_time"),
            sound_source=req.get("sound_source") or a.sound_source,
            steering_prompt=req.get("steering_prompt") or "",
            keep_approved=bool(req.get("keep_approved", True)),
            replan_cues=bool(req.get("replan_cues", True)),
            density=req.get("density"),
            design_style=req.get("design_style"),
            mode=req.get("mode") or a.mode,
            gemini_key=gem_key if (req.get("mode") or a.mode) != "local" else "",
            data_root=d_root,
            sfxgen_dir=sg_dir,
            conductor_dir=cd_dir,
            conductor_mode=cd_mode,
            elevenlabs_key=xi_key,
            preferred_create_engine=req.get("preferred_create_engine") or pref_c_eng,
            vdir=vdir,
            peaks_fn=cached_peaks,
            progress=emit,
        )
    else:
        res = spot_video_to_cues(
            a.video,
            ix,
            mode=a.mode,
            gemini_key=gem_key if a.mode != "local" else "",
            density=a.density,
            design_style=a.style,
            sound_source=a.sound_source,
            data_root=d_root,
            sfxgen_dir=sg_dir,
            conductor_dir=cd_dir,
            conductor_mode=cd_mode,
            elevenlabs_key=xi_key,
            preferred_create_engine=pref_c_eng,
            vdir=vdir,
            peaks_fn=cached_peaks,
            progress=emit,
        )
    L.write_json(a.out, res)
    emit("done", len(res.get("cues") or []), len(res.get("cues") or []))


if __name__ == "__main__":
    main()
