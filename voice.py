"""Launcher: python voice.py [--mode ptt|vad|text|wav] ...   (see --help)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from magicq_mcp.voice.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
