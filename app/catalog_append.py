"""Append FX_OVERLAYS, CAPTION_STYLES, ANIMATIONS, AUDIO_FX, SPEED_PRESETS to catalog.py"""

import os

catalog_path = "app/catalog.py"

# Read current content
with open(catalog_path, "r", encoding="utf-8", errors="replace") as f:
    content = f.read()

# Content to insert before ANIMATIONS
insert_marker = "ANIMATIONS = [\"None\", \"Fade\", \"Slide Up\", \"Slide Down\", \"Slide Left\", \"Slide Right\"]"

insertion = '''FX_OVERLAYS: list[dict] = [
    {"name": "Light Leak Warm", "cat": "Light", "file": "fx/light_leak_warm.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"x": [[0.0, 0.40], [3.0, 0.60]]}},
    {"name": "Light Leak Red", "cat": "Light", "file": "fx/light_leak_red.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"y": [[0.0, 0.42], [3.0, 0.58]]}},
    {"name": "Light Leak Blue", "cat": "Light", "file": "fx/light_leak_blue.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"scale": [[0.0, 1.0], [3.0, 1.14]]}},
    {"name": "Bokeh Gold", "cat": "Particles", "file": "fx/bokeh_gold.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"x": [[0.0, 0.43], [3.0, 0.57]]}},
    {"name": "Dust Particles", "cat": "Particles", "file": "fx/dust_particles.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.4, "keyframes": {"y": [[0.0, 0.53], [3.0, 0.47]]}},
    {"name": "Snowfall", "cat": "Particles", "file": "fx/snowfall.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.4, "keyframes": {"y": [[0.0, 0.47], [3.0, 0.53]]}},
    {"name": "Film Burn", "cat": "Light", "file": "fx/film_burn.png", "dur": 2.4, "scale": 1.0,
     "rotation": 0.0, "fade": 0.35, "keyframes": {"scale": [[0.0, 1.0], [2.4, 1.18]]}},
    {"name": "Prism Rainbow", "cat": "Optics", "file": "fx/prism_rainbow.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"rotation": [[0.0, -6.0], [3.0, 6.0]]}},
    {"name": "Confetti", "cat": "Party", "file": "fx/confetti.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.25, "keyframes": {"rotation": [[0.0, -8.0], [3.0, 8.0]]}},
    {"name": "Glitch Streaks", "cat": "Optics", "file": "fx/glitch_streaks.png", "dur": 2.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.15, "keyframes": {"x": [[0.0, 0.44], [0.6, 0.56], [1.2, 0.47], [2.0, 0.54]]}},
]
FX_CATS = ["All", "Light", "Particles", "Optics", "Party"]

CAPTION_STYLES = {
    "Clean Box": {"font": "Segoe UI", "size": 34, "color": "#ffffff", "bold": False, "box": True,
                  "box_color": "#000000", "box_opacity": 0.62, "shadow": False, "outline": 0, "y": 0.86, "animation": "None"},
    "Bold Pop": {"font": "Arial Black", "size": 38, "color": "#ffe066", "bold": True, "box": False,
                 "outline": 3, "outline_color": "#101418", "shadow": True, "y": 0.84, "animation": "None"},
    "Lower Third": {"font": "Segoe UI", "size": 32, "color": "#ffffff", "bold": True, "box": True,
                    "box_color": "#3d8bfd", "box_opacity": 0.9, "shadow": False, "outline": 0,
                    "align": "left", "x": 0.06, "y": 0.84, "animation": "None"},
    "Neon": {"font": "Segoe UI", "size": 36, "color": "#7df9ff", "bold": True, "box": True,
             "box_color": "#12002b", "box_opacity": 0.72, "outline": 1, "outline_color": "#3a0ca3", "shadow": False,
             "y": 0.86, "animation": "None"},
    "Minimal": {"font": "Segoe UI", "size": 32, "color": "#ffffff", "bold": False, "box": False,
                 "outline": 1, "outline_color": "#000000", "shadow": True, "y": 0.88, "animation": "None"},
}

ANIMATIONS = ["None", "Fade", "Slide Up", "Slide Down", "Slide Left", "Slide Right"]

AUDIO_FX = ["None", "Voice Enhance", "Noise Reduce", "Echo", "Bass Boost"]

SPEED_PRESETS = ["0.25x", "0.5x", "0.75x", "1x", "1.25x", "1.5x", "2x", "3x", "4x"]'''

if insert_marker in content:
    new_content = content.replace(
        insert_marker,
        insertion + "\n" + insert_marker,
        1  # only replace first occurrence
    )
    with open(catalog_path, "w", encoding="utf-8") as f:
        f.write(new_content)
    print(f"Inserted {len(insertion)} chars of asset metadata into {catalog_path}")
else:
    print(f"Marker '{insert_marker}' not found in {catalog_path}")
    print("Available markers in file:")
    for line in content.split("\n")[:20]:
        print(f"  {line[:60]}")
