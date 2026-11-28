"""Models, prompts and settings, read from prompts.yaml next to this file (2026-11-28)."""
from pathlib import Path

import yaml

CONFIG = yaml.safe_load(Path(__file__).with_name("prompts.yaml").read_text(encoding="utf-8"))
