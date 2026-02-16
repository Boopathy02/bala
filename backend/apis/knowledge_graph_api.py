from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database.models import Project
from database.project_storage import DatabaseBackedProjectStorage
from database.session import get_db
from services.knowledge_graph_engine import (
    affected_paths,
    build_graph,
    dead_ends,
    detect_cycles,
    enumerate_paths,
    shortest_paths,
    unreachable_nodes,
)
from services.knowledge_graph_infer import infer_graph_from_screens
from services.knowledge_graph_journeys import generate_journeys
from services.knowledge_graph_testgen import build_playwright_script
from services.navigation_brain import build_cached_brain, build_navigation_brain, build_plan
from services.screen_embedding import embed_images
from utils.chroma_client import get_collection
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction
from config.settings import get_chroma_path
from utils.journey_store import load_journeys, save_journeys
from utils.knowledge_graph_store import (
    ScreenRecord,
    activate_graph_version,
    add_screens,
    list_graph_versions,
    load_active_graph,
    load_graph_version,
    load_screens_index,
    load_versions_index,
    project_root_from_env,
    save_graph_version,
    screens_dir,
)
from utils.navigation_store import load_navigation_brain, save_navigation_brain
from utils.project_context import current_project_id
from utils.smart_ai_utils import ensure_smart_ai_module
from .projects_api import _project_root

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/graphs", tags=["knowledge-graph"])
legacy_router = APIRouter(prefix="/knowledge-graph", tags=["knowledge-graph"])

_graph_embedding_function = SentenceTransformerEmbeddingFunction(model_name="all-MiniLM-L6-v2")


class GraphAnalysisRequest(BaseModel):
    project_id: Optional[int] = None
    version: Optional[int] = None
    max_depth: int = Field(default=20, ge=1, le=200)
    max_paths: int = Field(default=200, ge=1, le=2000)
    node_ids: Optional[List[str]] = None
    edge_ids: Optional[List[str]] = None


class GraphGenerateTestsRequest(BaseModel):
    project_id: Optional[int] = None
    version: Optional[int] = None
    base_url: Optional[str] = None
    max_depth: int = Field(default=12, ge=1, le=200)
    max_paths: int = Field(default=100, ge=1, le=1000)
    headless: Optional[bool] = None


class NavigationPlanRequest(BaseModel):
    project_id: Optional[int] = None
    version: Optional[int] = None
    start_screen_id: str
    end_screen_id: str


class GraphReinferRequest(BaseModel):
    project_id: Optional[int] = None
    force: bool = False


def _slugify(value: str) -> str:
    cleaned = (value or "").strip().lower()
    return re.sub(r"[^a-z0-9_-]+", "-", cleaned).strip("-") or "screen"


def _resolve_project_root(db: Session, project_id: Optional[int]) -> Path:
    if project_id is not None:
        project = db.query(Project).filter(Project.id == project_id).first()
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return _project_root(project)
    return project_root_from_env()


def _file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_graph_path(project_root: Path, project_id: Optional[int], version: int) -> Path:
    project_key = f"project_{project_id}" if project_id is not None else project_root.name
    base_dir = project_root / "data" / "knowledge_graphs" / project_key / f"v{version}"
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir / "graph.json"


def _store_uploads(
    project_root: Path,
    files: List[UploadFile],
    payloads: List[bytes],
) -> List[ScreenRecord]:
    stored: List[ScreenRecord] = []
    target_dir = screens_dir(project_root)

    for upload, payload in zip(files, payloads):
        raw = upload.filename or "screen"
        name = Path(raw).stem.strip() or "screen"
        suffix = Path(raw).suffix or ".png"
        if not payload:
            continue

        image_hash = _file_hash(payload)
        screen_id = f"screen_{image_hash[:8]}"
        file_name = f"{screen_id}_{_slugify(name)}{suffix}"
        file_path = target_dir / file_name
        file_path.write_bytes(payload)

        try:
            from PIL import Image

            with Image.open(file_path) as img:
                width, height = img.size
        except Exception:
            width, height = 0, 0

        stored.append(
            ScreenRecord(
                screen_id=screen_id,
                name=name,
                file_name=file_name,
                relative_path=str(file_path.relative_to(project_root)).replace("\\", "/"),
                width=width,
                height=height,
                uploaded_at=datetime.utcnow().isoformat(),
                image_hash=image_hash,
            )
        )

    return stored


def _navigation_payload(graph_payload: Dict[str, Any]) -> Dict[str, Any]:
    payload = build_cached_brain(graph_payload)
    payload["source_graph_version"] = graph_payload.get("version")
    return payload


def _has_user_confirmed_edges(graph_payload: Optional[Dict[str, Any]]) -> bool:
    if not graph_payload:
        return False
    edges = graph_payload.get("edges") or []
    for edge in edges:
        if edge.get("user_confirmed"):
            return True
    return False


def _reinfer_and_save_graph(project_root: Path, project_id: Optional[int]) -> int:
    all_screens = load_screens_index(project_root)
    inferred_graph = infer_graph_from_screens(all_screens)
    inferred_graph["project_id"] = project_id
    inferred_graph["inference"]["generated_at"] = datetime.utcnow().isoformat()
    inferred_graph["auto_inferred"] = True
    saved = save_graph_version(project_root, inferred_graph)

    _sync_graph_summary_to_chroma(
        project_id,
        inferred_graph.get("nodes") or [],
        inferred_graph.get("edges") or [],
        saved.version,
    )
    try:
        _store_graph_in_chroma(
            project_id,
            {
                "project_id": project_id,
                "version": saved.version,
                "created_at": inferred_graph.get("inference", {}).get("generated_at"),
                "start_screen_id": inferred_graph.get("start_screen_id"),
                "nodes": inferred_graph.get("nodes") or [],
                "edges": inferred_graph.get("edges") or [],
            },
        )
    except Exception:
        pass
    try:
        nav_payload = _navigation_payload({**inferred_graph, "version": saved.version})
        save_navigation_brain(project_root, saved.version, nav_payload)
    except Exception:
        pass

    try:
        brain = build_navigation_brain({**inferred_graph, "version": saved.version})
        journeys_payload = generate_journeys(brain, inferred_graph.get("start_screen_id"))
        save_journeys(
            project_root,
            saved.version,
            {
                "project_id": project_id,
                "source_graph_version": saved.version,
                **journeys_payload,
            },
        )
    except Exception:
        pass

    logger.info(
        "Knowledge graph auto-inferred: project=%s version=%s nodes=%s edges=%s",
        project_id,
        saved.version,
        len(inferred_graph.get("nodes") or []),
        len(inferred_graph.get("edges") or []),
    )
    return saved.version


@router.post("/screens/upload")
async def upload_screens(
    images: List[UploadFile] = File(...),
    project_id: Optional[int] = Form(None),
    auto_infer: Optional[bool] = Form(False),
    db: Session = Depends(get_db),
):
    if not images:
        raise HTTPException(status_code=400, detail="No files uploaded")

    project_root = _resolve_project_root(db, project_id)
    payloads: List[bytes] = []
    for upload in images:
        payloads.append(await upload.read())
    stored = _store_uploads(project_root, images, payloads)

    if not stored:
        raise HTTPException(status_code=400, detail="No valid images uploaded")

    add_screens(project_root, stored)

    image_paths = [project_root / rec.relative_path for rec in stored]
    embeddings = embed_images(image_paths)
    collection = get_collection(get_chroma_path(), "screen_nodes")
    pid = project_id if project_id is not None else current_project_id()

    metadatas = []
    ids = []
    documents = []
    for record in stored:
        meta = {
            "screen_id": record.screen_id,
            "screen_name": record.name,
            "image_path": record.relative_path,
            "file_name": record.file_name,
            "width": record.width,
            "height": record.height,
            "type": "screen",
        }
        if pid is not None:
            meta["project_id"] = pid
        metadatas.append(meta)
        ids.append(record.screen_id)
        documents.append(record.name or record.file_name)

    collection.upsert(ids=ids, documents=documents, metadatas=metadatas, embeddings=embeddings)

    inferred_version = None
    if auto_infer:
        active_graph = load_active_graph(project_root)
        should_infer = False
        if not active_graph:
            should_infer = True
        elif active_graph.get("auto_inferred"):
            should_infer = True
        elif not _has_user_confirmed_edges(active_graph):
            should_infer = True

        if should_infer:
            inferred_version = _reinfer_and_save_graph(
                project_root,
                project_id if project_id is not None else current_project_id(),
            )

    active_graph = load_active_graph(project_root)
    if active_graph:
        try:
            nav_payload = _navigation_payload(active_graph)
            version = int(active_graph.get("version") or 0)
            if version > 0:
                save_navigation_brain(project_root, version, nav_payload)
        except Exception:
            pass

    return {
        "status": "success",
        "count": len(stored),
        "screens": [rec.__dict__ for rec in stored],
        "inferred_graph_version": inferred_version,
    }


@router.get("/screens")
def list_screens(db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    records = load_screens_index(project_root)
    return {"screens": records}


@router.get("/screens/{screen_id}/image")
def get_screen_image(screen_id: str, db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    records = load_screens_index(project_root)
    record = next((r for r in records if r.get("screen_id") == screen_id), None)
    if not record:
        raise HTTPException(status_code=404, detail="Screen not found")

    candidate = (project_root / record.get("relative_path", "")).resolve()
    if not str(candidate).startswith(str(project_root.resolve())):
        raise HTTPException(status_code=403, detail="Forbidden")
    if not candidate.exists():
        raise HTTPException(status_code=404, detail="Image not found")

    return FileResponse(candidate)


@router.post("")
def save_graph(payload: Dict[str, Any], db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)

    nodes = payload.get("nodes") or []
    edges = payload.get("edges") or []
    start_screen_id = payload.get("start_screen_id")

    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise HTTPException(status_code=400, detail="Invalid nodes/edges payload")

    saved = save_graph_version(
        project_root,
        {
            "project_id": project_id if project_id is not None else current_project_id(),
            "nodes": nodes,
            "edges": edges,
            "start_screen_id": start_screen_id,
        },
    )

    pid = project_id if project_id is not None else current_project_id()
    canonical_payload = {
        "project_id": pid,
        "version": saved.version,
        "created_at": saved.created_at,
        "start_screen_id": start_screen_id,
        "nodes": nodes,
        "edges": edges,
    }
    try:
        canonical_path = _canonical_graph_path(project_root, pid, saved.version)
        canonical_path.write_text(json.dumps(canonical_payload, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Failed to write canonical graph JSON: %s", exc)

    try:
        graph_payload = {
            "project_id": pid,
            "version": saved.version,
            "nodes": nodes,
            "edges": edges,
            "start_screen_id": start_screen_id,
        }
        nav_payload = _navigation_payload(graph_payload)
        save_navigation_brain(project_root, saved.version, nav_payload)
    except Exception:
        pass

    try:
        brain = build_navigation_brain(graph_payload)
        journeys_payload = generate_journeys(brain, start_screen_id)
        save_journeys(
            project_root,
            saved.version,
            {
                "project_id": pid,
                "source_graph_version": saved.version,
                **journeys_payload,
            },
        )
    except Exception:
        pass

    _sync_graph_summary_to_chroma(
        pid,
        nodes,
        edges,
        saved.version,
    )
    try:
        _store_graph_in_chroma(
            pid,
            {
                "project_id": pid,
                "version": saved.version,
                "created_at": saved.created_at,
                "start_screen_id": start_screen_id,
                "nodes": nodes,
                "edges": edges,
            },
        )
    except Exception:
        pass

    logger.info(
        "Knowledge graph saved: project=%s version=%s nodes=%s edges=%s",
        pid,
        saved.version,
        len(nodes),
        len(edges),
    )

    return {
        "status": "success",
        "version": saved.version,
        "file": saved.file_name,
    }


@legacy_router.post("/save")
def legacy_save_graph(payload: Dict[str, Any], db: Session = Depends(get_db), project_id: Optional[int] = None):
    return save_graph(payload=payload, db=db, project_id=project_id)


@router.get("/versions")
def graph_versions(db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    index = load_versions_index(project_root)
    return {
        "active_version": index.get("active_version"),
        "versions": list_graph_versions(project_root),
    }


@router.get("/active")
def get_active_graph(db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    graph = load_active_graph(project_root)
    if not graph:
        return {"graph": None}
    return {"graph": graph}


@router.get("/journeys")
def get_journeys(version: Optional[int] = None, db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    if version is None:
        index = load_versions_index(project_root)
        version = index.get("active_version")
    if not version:
        raise HTTPException(status_code=404, detail="No active graph version found.")
    payload = load_journeys(project_root, int(version))
    if not payload:
        raise HTTPException(status_code=404, detail="Journeys not found for this graph version.")
    return {"journeys": payload}


@router.get("/intelligence")
def graph_intelligence(version: Optional[int] = None, db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    graph_payload = _load_graph_payload(project_root, version)
    graph = build_graph(graph_payload)

    suggestions: List[Dict[str, Any]] = []
    if not graph.start_node_id:
        suggestions.append(
            {
                "type": "missing_start",
                "message": "Start screen is not set.",
            }
        )

    unreachable = unreachable_nodes(graph)
    if unreachable:
        suggestions.append(
            {
                "type": "unreachable_nodes",
                "nodes": unreachable,
                "message": f"{len(unreachable)} screen(s) are unreachable from the start screen.",
            }
        )

    dead = dead_ends(graph)
    if dead:
        suggestions.append(
            {
                "type": "dead_ends",
                "nodes": dead,
                "message": f"{len(dead)} screen(s) are dead ends without outgoing actions.",
            }
        )

    cycles = detect_cycles(graph)
    if cycles:
        suggestions.append(
            {
                "type": "cycles",
                "cycles": cycles,
                "message": f"{len(cycles)} potential loop(s) detected.",
            }
        )

    return {
        "version": graph_payload.get("version"),
        "start_screen_id": graph.start_node_id,
        "suggestions": suggestions,
    }


@router.post("/reinfer")
def reinfer_graph(payload: GraphReinferRequest, db: Session = Depends(get_db)):
    project_root = _resolve_project_root(db, payload.project_id)
    pid = payload.project_id if payload.project_id is not None else current_project_id()
    active_graph = load_active_graph(project_root)
    if active_graph and _has_user_confirmed_edges(active_graph) and not payload.force:
        raise HTTPException(
            status_code=409,
            detail="Graph has user-confirmed edges. Use force=true to override.",
        )
    version = _reinfer_and_save_graph(project_root, pid)
    return {"status": "success", "version": version}


@router.get("/suggestions")
def suggest_next_screens(
    screen_id: str,
    db: Session = Depends(get_db),
    project_id: Optional[int] = None,
    top_k: int = 6,
):
    if not screen_id:
        raise HTTPException(status_code=400, detail="screen_id is required")

    project_root = _resolve_project_root(db, project_id)
    records = load_screens_index(project_root)
    screen_by_id = {r.get("screen_id"): r for r in records if r.get("screen_id")}

    collection = get_collection(get_chroma_path(), "screen_nodes")
    pid = project_id if project_id is not None else current_project_id()
    where = {"project_id": int(pid)} if pid is not None else None

    existing = collection.get(ids=[screen_id], include=["embeddings", "metadatas"]) or {}

    embeddings = existing.get("embeddings")
    if embeddings is None:
        embed = None
    elif isinstance(embeddings, list):
        embed = embeddings[0] if embeddings else None
    else:
        try:
            embed = embeddings[0]
        except Exception:
            embed = None

    metadatas = existing.get("metadatas")
    if isinstance(metadatas, list):
        meta = metadatas[0] if metadatas else {}
    else:
        meta = metadatas or {}

    if embed is None:
        record = screen_by_id.get(screen_id)
        if record:
            image_path = project_root / record.get("relative_path", "")
            if image_path.exists():
                try:
                    embed = embed_images([image_path])[0]
                except Exception:
                    embed = None

    suggestions: List[Dict[str, Any]] = []

    def _add_suggestion(target_id: str, action_type: str, label: str, source: str, score: Optional[float] = None):
        if not target_id or target_id == screen_id:
            return
        name = screen_by_id.get(target_id, {}).get("name") or target_id
        key = f"{target_id}|{action_type}|{label}"
        for existing_s in suggestions:
            if existing_s.get("key") == key:
                return
        suggestions.append(
            {
                "key": key,
                "target_screen_id": target_id,
                "target_name": name,
                "action_type": action_type or "navigate",
                "label": label or "",
                "source": source,
                "score": score,
            }
        )

    outgoing_targets = meta.get("outgoing_targets") or []
    outgoing_actions = meta.get("outgoing_actions") or []
    outgoing_labels = meta.get("outgoing_labels") or []
    for idx, target in enumerate(outgoing_targets):
        _add_suggestion(
            target_id=target,
            action_type=outgoing_actions[idx] if idx < len(outgoing_actions) else "navigate",
            label=outgoing_labels[idx] if idx < len(outgoing_labels) else "",
            source="graph",
        )

    if embed is not None and len(suggestions) < top_k:
        query_kwargs = {
            "query_embeddings": [embed],
            "n_results": max(top_k + 2, 5),
            "include": ["metadatas", "distances"],
        }
        if where is not None:
            query_kwargs["where"] = where
        try:
            results = collection.query(**query_kwargs) or {}
        except Exception:
            if where is not None:
                query_kwargs.pop("where", None)
                results = collection.query(**query_kwargs) or {}
            else:
                raise
        ids_list = (results.get("ids") or [[]])[0]
        distances = (results.get("distances") or [[]])[0]
        metas = (results.get("metadatas") or [[]])[0]
        for idx, candidate_id in enumerate(ids_list):
            if len(suggestions) >= top_k:
                break
            if candidate_id == screen_id:
                continue
            score = distances[idx] if idx < len(distances) else None
            meta_item = metas[idx] if idx < len(metas) else {}
            outgoing = meta_item.get("outgoing_targets") or []
            if outgoing:
                actions = meta_item.get("outgoing_actions") or []
                labels = meta_item.get("outgoing_labels") or []
                for out_idx, target in enumerate(outgoing):
                    if len(suggestions) >= top_k:
                        break
                    _add_suggestion(
                        target_id=target,
                        action_type=actions[out_idx] if out_idx < len(actions) else "navigate",
                        label=labels[out_idx] if out_idx < len(labels) else "",
                        source="similar_screen",
                        score=score,
                    )
            else:
                _add_suggestion(
                    target_id=candidate_id,
                    action_type="navigate",
                    label="",
                    source="similar_screen",
                    score=score,
                )

    payload = [{k: v for k, v in s.items() if k != "key"} for s in suggestions[:top_k]]
    summary = _summarize_suggestions(screen_by_id.get(screen_id, {}).get("name") or screen_id, payload)
    return {"screen_id": screen_id, "suggestions": payload, "summary": summary}


@router.post("/analysis")
def analyze_graph(payload: GraphAnalysisRequest, db: Session = Depends(get_db)):
    project_root = _resolve_project_root(db, payload.project_id)
    graph_payload = _load_graph_payload(project_root, payload.version)
    graph = build_graph(graph_payload)

    analysis = {
        "version": graph_payload.get("version"),
        "start_screen_id": graph.start_node_id,
        "node_count": len(graph.nodes),
        "edge_count": len(graph.edges),
        "unreachable_nodes": unreachable_nodes(graph),
        "dead_ends": dead_ends(graph),
        "cycles": detect_cycles(graph),
        "shortest_paths": shortest_paths(graph),
    }

    if payload.node_ids or payload.edge_ids:
        affected = affected_paths(
            graph,
            node_ids=payload.node_ids,
            edge_ids=payload.edge_ids,
            max_depth=payload.max_depth,
            max_paths=payload.max_paths,
        )
        analysis["affected_paths"] = [[edge.edge_id for edge in path] for path in affected]

    return analysis


@router.post("/generate-tests")
def generate_graph_tests(payload: GraphGenerateTestsRequest, db: Session = Depends(get_db)):
    project_root = _resolve_project_root(db, payload.project_id)
    graph_payload = _load_graph_payload(project_root, payload.version)
    graph = build_graph(graph_payload)

    if not graph.start_node_id:
        raise HTTPException(status_code=400, detail="Start screen is not set.")

    version = int(graph_payload.get("version") or 0)
    src_dir = project_root / "generated_runs" / "src"
    tests_dir = src_dir / "tests" / "ui_scripts"
    metadata_dir = src_dir / "metadata"
    src_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)
    metadata_dir.mkdir(parents=True, exist_ok=True)

    project = None
    if payload.project_id is not None:
        project = db.query(Project).filter(Project.id == payload.project_id).first()
    storage = DatabaseBackedProjectStorage(project, src_dir, db) if project else None

    ensure_smart_ai_module(storage)

    script_content, test_names = build_playwright_script(
        graph=graph,
        graph_payload=graph_payload,
        project_id=payload.project_id,
        base_url=payload.base_url,
        max_depth=payload.max_depth,
        max_paths=payload.max_paths,
        headless=payload.headless,
    )

    script_name = f"knowledge_graph_v{version}_ui_script.py"
    script_path = tests_dir / script_name
    _write_with_storage(storage, src_dir, script_path, script_content)

    meta_payload = {
        "graph_version": version,
        "generated_at": datetime.utcnow().isoformat(),
        "test_count": len(test_names),
        "tests": test_names,
        "start_screen_id": graph.start_node_id,
    }
    meta_path = metadata_dir / f"knowledge_graph_v{version}_tests.json"
    _write_with_storage(storage, src_dir, meta_path, json.dumps(meta_payload, indent=2))

    return {
        "status": "success",
        "version": version,
        "script": str(script_path),
        "test_count": len(test_names),
        "tests": test_names,
        "metadata": str(meta_path),
    }


@router.post("/navigation/plan")
def navigation_plan(payload: NavigationPlanRequest, db: Session = Depends(get_db)):
    project_root = _resolve_project_root(db, payload.project_id)
    version = payload.version
    if version is None:
        index = load_versions_index(project_root)
        version = index.get("active_version")
    if not version:
        raise HTTPException(status_code=404, detail="No active graph version found.")

    nav_payload = load_navigation_brain(project_root, int(version))
    if not nav_payload:
        raise HTTPException(
            status_code=409,
            detail="Navigation brain not built. Save the graph to generate it.",
        )

    brain = build_navigation_brain(nav_payload)
    plan = build_plan(brain, payload.start_screen_id, payload.end_screen_id)
    if not plan:
        raise HTTPException(status_code=404, detail="No navigation path found.")

    return {
        "status": "success",
        "version": int(version),
        "plan": plan,
    }


@router.get("/{version}")
def get_graph_version(version: int, db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    try:
        graph = load_graph_version(project_root, version)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Graph version not found")
    return {"graph": graph}


@router.post("/activate/{version}")
def activate_graph(version: int, db: Session = Depends(get_db), project_id: Optional[int] = None):
    project_root = _resolve_project_root(db, project_id)
    activate_graph_version(project_root, version)
    return {"status": "success", "active_version": version}


def _summarize_suggestions(current_name: str, suggestions: List[Dict[str, Any]]) -> str:
    if not suggestions:
        return f"No suggested next steps for {current_name} yet. Add edges to build flow suggestions."
    lines = [f"From {current_name}, you could consider:"]
    for item in suggestions:
        target = item.get("target_name") or item.get("target_screen_id") or "another screen"
        action = item.get("action_type") or "navigate"
        label = item.get("label") or ""
        if label:
            lines.append(f"- {action} ({label}) leading to {target}.")
        else:
            lines.append(f"- {action} leading to {target}.")
    return " ".join(lines)


def _load_graph_payload(project_root: Path, version: Optional[int]) -> Dict[str, Any]:
    if version is not None:
        return load_graph_version(project_root, int(version))
    active = load_active_graph(project_root)
    if not active:
        raise HTTPException(status_code=404, detail="No active graph version found.")
    return active


def _write_with_storage(
    storage: Optional[DatabaseBackedProjectStorage],
    base_dir: Path,
    path: Path,
    content: str,
) -> None:
    path.write_text(content, encoding="utf-8")
    if not storage:
        return
    try:
        relative = path.relative_to(base_dir)
    except ValueError:
        return
    storage.write_file(relative.as_posix(), content, "utf-8")


def _sync_graph_summary_to_chroma(
    project_id: Optional[int],
    nodes: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    version: int,
) -> None:
    if not nodes:
        return

    outgoing: Dict[str, List[Dict[str, Any]]] = {}
    for edge in edges:
        src = edge.get("from")
        if not src:
            continue
        outgoing.setdefault(src, []).append(edge)

    collection = get_collection(get_chroma_path(), "screen_nodes")

    for node in nodes:
        screen_id = node.get("id")
        if not screen_id:
            continue
        summary = outgoing.get(screen_id, [])
        summary_trimmed = summary[:50]
        meta = {
            "graph_node_id": screen_id,
            "graph_version": version,
            "outgoing_count": len(summary),
            "outgoing_actions": [e.get("action_type") for e in summary_trimmed],
            "outgoing_labels": [e.get("label") for e in summary_trimmed],
            "outgoing_targets": [e.get("to") for e in summary_trimmed],
            "user_confirmed_edges": sum(1 for e in summary if e.get("user_confirmed")),
        }
        if project_id is not None:
            meta["project_id"] = project_id
        try:
            collection.update(ids=[screen_id], metadatas=[meta])
        except Exception:
            try:
                existing = collection.get(ids=[screen_id], include=["documents", "embeddings"])
                documents = existing.get("documents") or [""]
                embeddings = existing.get("embeddings") or None
                if embeddings:
                    collection.upsert(ids=[screen_id], metadatas=[meta], documents=documents, embeddings=embeddings)
            except Exception:
                pass


def _store_graph_in_chroma(
    project_id: Optional[int],
    graph_payload: Dict[str, Any],
) -> None:
    version = int(graph_payload.get("version") or 0)
    if version <= 0:
        return
    pid = project_id if project_id is not None else current_project_id()
    graph_id = f"project_{pid}_graph_v{version}" if pid is not None else f"graph_v{version}"
    document = json.dumps(graph_payload, ensure_ascii=True)
    metadata = {
        "project_id": pid,
        "graph_version": version,
        "node_count": len(graph_payload.get("nodes") or []),
        "edge_count": len(graph_payload.get("edges") or []),
        "start_screen_id": graph_payload.get("start_screen_id"),
        "type": "knowledge_graph",
    }
    collection = get_collection(get_chroma_path(), "knowledge_graphs", _graph_embedding_function)
    collection.upsert(ids=[graph_id], documents=[document], metadatas=[metadata])
