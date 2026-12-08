"""Membuat `import app...` bisa dipakai saat skrip dijalankan dari folder mana pun."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
