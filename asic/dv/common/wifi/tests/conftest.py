import sys
from pathlib import Path

# make `dv` importable without an editable install (asic/ is three levels up)
ASIC = Path(__file__).resolve().parents[4]
if str(ASIC) not in sys.path:
    sys.path.insert(0, str(ASIC))
