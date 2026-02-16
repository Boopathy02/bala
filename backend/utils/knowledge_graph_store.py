from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ScreenRecord:
    screen_id: str
    name: str
    file_name: str
    relative_path: str
    width: int
    height: int
    uploaded_at: str
    image_hash: str


@dataclass
class GraphVersionRecord:
    version: int
    file_name: str
    created_at: str
    node_count: int
    edge_count: int
    start_screen_id: Optional[str]


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def project_root_from_env() -> Path:
    project_dir = os.environ.get("SMARTAI_PROJECT_DIR")
    if not project_dir:
        raise RuntimeError("SMARTAI_PROJECT_DIR is not set. Activate a project first.")
    return Path(project_dir).resolve()


def knowledge_graph_dir(project_root: Path) -> Path:
    return _ensure_dir(project_root / "knowledge_graphs")


def screens_dir(project_root: Path) -> Path:
    return _ensure_dir(project_root / "knowledge_graphs" / "screens")


def _screens_index_path(project_root: Path) -> Path:
    return knowledge_graph_dir(project_root) / "screens.json"


def _versions_index_path(project_root: Path) -> Path:
    return knowledge_graph_dir(project_root) / "versions.json"


def load_screens_index(project_root: Path) -> List[Dict[str, Any]]:
    path = _screens_index_path(project_root)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "[]")
    except Exception:
        return []
    return data if isinstance(data, list) else []


def save_screens_index(project_root: Path, records: List[Dict[str, Any]]) -> None:
    path = _screens_index_path(project_root)
    path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def add_screens(project_root: Path, new_records: List[ScreenRecord]) -> None:
    existing = load_screens_index(project_root)
    existing_by_hash = {r.get("image_hash"): r for r in existing if r.get("image_hash")}
    for record in new_records:
        if record.image_hash and record.image_hash in existing_by_hash:
            continue
        existing.append(record.__dict__)
    save_screens_index(project_root, existing)


def load_versions_index(project_root: Path) -> Dict[str, Any]:
    path = _versions_index_path(project_root)
    if not path.exists():
        return {"active_version": None, "versions": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {"active_version": None, "versions": []}
    if not isinstance(data, dict):
        return {"active_version": None, "versions": []}
    data.setdefault("active_version", None)
    data.setdefault("versions", [])
    return data


def save_versions_index(project_root: Path, payload: Dict[str, Any]) -> None:
    path = _versions_index_path(project_root)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def next_graph_version(project_root: Path) -> int:
    index = load_versions_index(project_root)
    versions = [v.get("version") for v in index.get("versions", []) if isinstance(v, dict)]
    numeric = [int(v) for v in versions if isinstance(v, int) or (isinstance(v, str) and str(v).isdigit())]
    return (max(numeric) + 1) if numeric else 1


def save_graph_version(project_root: Path, payload: Dict[str, Any]) -> GraphVersionRecord:
    kg_dir = knowledge_graph_dir(project_root)
    version = next_graph_version(project_root)
    file_name = f"graph_v{version}.json"

    graph_payload = dict(payload)
    graph_payload["version"] = version
    graph_payload.setdefault("created_at", _utc_now())

    file_path = kg_dir / file_name
    file_path.write_text(json.dumps(graph_payload, indent=2), encoding="utf-8")

    record = GraphVersionRecord(
        version=version,
        file_name=file_name,
        created_at=graph_payload.get("created_at"),
        node_count=len(graph_payload.get("nodes", []) or []),
        edge_count=len(graph_payload.get("edges", []) or []),
        start_screen_id=graph_payload.get("start_screen_id"),
    )

    index = load_versions_index(project_root)
    versions = index.get("versions", [])
    versions.append(record.__dict__)
    index["versions"] = versions
    index["active_version"] = version
    save_versions_index(project_root, index)

    return record


def list_graph_versions(project_root: Path) -> List[Dict[str, Any]]:
    index = load_versions_index(project_root)
    versions = index.get("versions", [])
    return versions if isinstance(versions, list) else []


def load_graph_version(project_root: Path, version: int) -> Dict[str, Any]:
    file_path = knowledge_graph_dir(project_root) / f"graph_v{version}.json"
    if not file_path.exists():
        raise FileNotFoundError("Graph version not found")
    return json.loads(file_path.read_text(encoding="utf-8") or "{}")


def load_active_graph(project_root: Path) -> Optional[Dict[str, Any]]:
    index = load_versions_index(project_root)
    active = index.get("active_version")
    if not active:
        return None
    try:
        return load_graph_version(project_root, int(active))
    except Exception:
        return None


def activate_graph_version(project_root: Path, version: int) -> None:
    index = load_versions_index(project_root)
    index["active_version"] = int(version)
    save_versions_index(project_root, index)
