"""Machine-specific importer settings, stored in a local JSON file excluded from Git."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

CONFIG_PATH = Path(__file__).with_name("resolve_import.local.json")

# Server path /mnt/nas/media/<rest> is the share path media/<rest> on \\mdv_data\media (verified on the laptop).
DEFAULT_NAS_SERVER_PREFIX = "/mnt/nas"
DEFAULT_NAS_WINDOWS_ROOT = r"\\mdv_data\media"


def load_config(path: Path = CONFIG_PATH) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_config(config: dict, path: Path = CONFIG_PATH) -> None:
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def update_config(updates: dict, path: Path = CONFIG_PATH) -> dict:
    """Merge the given keys into the saved settings, keeping every other key."""
    config = load_config(path)
    config.update(updates)
    save_config(config, path)
    return config


def remembered_settings(
    api_url: str, local_root: str, project_id: int | None, nas_server_prefix: str, nas_windows_root: str
) -> dict:
    """Window settings to save. Empty values are skipped so a blank field never erases a saved setting."""
    values = {
        "api_url": api_url,
        "local_root": local_root,
        "last_project_id": project_id,
        "nas_server_prefix": nas_server_prefix,
        "nas_windows_root": nas_windows_root,
    }
    return {key: value for key, value in values.items() if value not in (None, "")}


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
