"""Machine-specific importer settings, stored in a local JSON file excluded from Git."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

CONFIG_PATH = Path(__file__).with_name("resolve_import.local.json")

# Server path /mnt/nas/media/<rest> is the share path media/<rest> on \\192.168.1.3\media.
DEFAULT_NAS_SERVER_PREFIX = "/mnt/nas"
DEFAULT_NAS_WINDOWS_ROOT = r"\\192.168.1.3\media"


def load_config(path: Path = CONFIG_PATH) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_config(config: dict, path: Path = CONFIG_PATH) -> None:
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def get_or_prompt(
    config: dict,
    key: str,
    prompt: str,
    ask: Callable[[str], str] = input,
    path: Path = CONFIG_PATH,
) -> str:
    """Return a remembered setting, asking once and saving the answer."""
    value = config.get(key)
    if value:
        return value
    value = ask(prompt).strip()
    if not value:
        raise ValueError(f"{key} is required")
    config[key] = value
    save_config(config, path)
    return value
