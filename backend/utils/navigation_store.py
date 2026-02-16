from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from utils.knowledge_graph_store import knowledge_graph_dir


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _nav_brain_path(project_root: Path, version: int) -> Path:
    return knowledge_graph_dir(project_root) / f"navigation_brain_v{version}.json"


def save_navigation_brain(project_root: Path, version: int, payload: Dict[str, Any]) -> Path:
    path = _nav_brain_path(project_root, version)
    data = dict(payload)
    data.setdefault("version", version)
    data.setdefault("created_at", _utc_now())
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load_navigation_brain(project_root: Path, version: int) -> Optional[Dict[str, Any]]:
    path = _nav_brain_path(project_root, version)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return None
