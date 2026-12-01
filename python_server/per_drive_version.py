"""Design 77.2: the product version (SemVer, 0.x while in development),
from the repository's VERSION file: the same one tools/gen_version.py
writes into the z/OS messages (ETAP001I, ETAP010I...).  It is not the ETP2
protocol's version (per_drive_protocol.VERSION, the wire contract)."""
from pathlib import Path

VERSION_FILE = Path(__file__).resolve().parents[1] / 'VERSION'


def product_version():
    """The text of VERSION, or 'unknown' when the file is not there (a
    server copied without the repository's root)."""
    try:
        return VERSION_FILE.read_text(encoding='utf-8').strip() or 'unknown'
    except OSError:
        return 'unknown'
