"""Where the scripts read and write. OUT: the KiCad project (the folder above this one).
BUILD: intermediate files. KICAD: KiCad's own libraries (set KICAD_SHARE to override)."""
import os
from pathlib import Path

OUT = str(Path(__file__).resolve().parent.parent).replace("\\", "/") + "/"
BUILD = OUT + "scripts/build/"
os.makedirs(BUILD, exist_ok=True)
KICAD = os.environ.get("KICAD_SHARE", "C:/Program Files/KiCad/10.0/share/kicad").rstrip("/") + "/"
SYMBOLS = KICAD + "symbols/"
FOOTPRINTS = KICAD + "footprints/"
