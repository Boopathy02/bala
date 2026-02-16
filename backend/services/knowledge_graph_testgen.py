from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from services.knowledge_graph_engine import GraphModel, enumerate_paths


def build_playwright_script(
    graph: GraphModel,
    graph_payload: Dict[str, Any],
    project_id: Optional[int],
    base_url: Optional[str],
    max_depth: int,
    max_paths: int,
    headless: Optional[bool],
) -> Tuple[str, List[str]]:
    paths = enumerate_paths(graph, max_depth=max_depth, max_paths=max_paths)
    version = int(graph_payload.get("version") or 0)

    headless_literal = "True" if headless is None else ("True" if headless else "False")
    base_url_literal = (base_url or "").strip()
    base_url_literal = base_url_literal if base_url_literal else ""

    node_map = {
        node_id: {
            "name": node.name,
            "image_path": node.image_path,
        }
        for node_id, node in graph.nodes.items()
    }

    path_payloads = []
    test_names = []
    for idx, path in enumerate(paths, start=1):
        if not path:
            continue
        steps = []
        for edge in path:
            source_name = node_map.get(edge.source, {}).get("name") or edge.source
            target_name = node_map.get(edge.target, {}).get("name") or edge.target
            steps.append(
                {
                    "source_id": edge.source,
                    "source_name": source_name,
                    "target_id": edge.target,
                    "target_name": target_name,
                    "action_type": edge.action_type,
                    "label": edge.label,
                }
            )
        final_target = path[-1].target
        test_name = f"KG_TC_{idx:03d}_path_{idx}"
        test_names.append(test_name)
        path_payloads.append(
            {
                "name": test_name,
                "steps": steps,
                "final_target_id": final_target,
                "final_target_name": node_map.get(final_target, {}).get("name") or final_target,
                "final_image_path": node_map.get(final_target, {}).get("image_path") or "",
            }
        )

    lines: List[str] = []
    lines.append("# Auto-generated Knowledge Graph UI runner")
    lines.append("import os")
    lines.append("import sys")
    lines.append("import json")
    lines.append("import time")
    lines.append("import math")
    lines.append("from pathlib import Path as _Path")
    lines.append("from difflib import SequenceMatcher")
    lines.append("from playwright.sync_api import sync_playwright, expect")
    lines.append("from lib.smart_ai import patch_page_with_smartai")
    lines.append("from lib.allure_runtime import run_allure_case")
    lines.append("")
    lines.append("_SCRIPT_PATH = _Path(__file__).resolve()")
    lines.append("_ENV_SRC = os.getenv('SMARTAI_SRC_DIR', '').strip()")
    lines.append("if _ENV_SRC:")
    lines.append("    _SRC_ROOT = _Path(_ENV_SRC).resolve()")
    lines.append("else:")
    lines.append("    _SRC_ROOT = None")
    lines.append("    for _parent in _SCRIPT_PATH.parents:")
    lines.append("        if _parent.name == 'src':")
    lines.append("            _SRC_ROOT = _parent")
    lines.append("            break")
    lines.append("    if _SRC_ROOT is None:")
    lines.append("        _SRC_ROOT = _SCRIPT_PATH.parents[2]")
    lines.append("if str(_SRC_ROOT) not in sys.path:")
    lines.append("    sys.path.insert(0, str(_SRC_ROOT))")
    lines.append("")
    lines.append("_ENV_BACKEND = os.getenv('SMARTAI_BACKEND_ROOT', '').strip()")
    lines.append("if _ENV_BACKEND:")
    lines.append("    _BACKEND_ROOT = _Path(_ENV_BACKEND).resolve()")
    lines.append("else:")
    lines.append("    _BACKEND_ROOT = None")
    lines.append("    for _parent in _SCRIPT_PATH.parents:")
    lines.append("        if _parent.name == 'backend':")
    lines.append("            _BACKEND_ROOT = _parent")
    lines.append("            break")
    lines.append("    if _BACKEND_ROOT is None:")
    lines.append("        _BACKEND_ROOT = _SCRIPT_PATH.parents[7]")
    lines.append("if str(_BACKEND_ROOT) not in sys.path:")
    lines.append("    sys.path.insert(0, str(_BACKEND_ROOT))")
    lines.append("")
    lines.append("from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction")
    lines.append("from utils.chroma_client import get_collection")
    lines.append("from utils.match_utils import normalize_page_name")
    lines.append("from services.screen_embedding import embed_images")
    lines.append("")
    lines.append(f"PROJECT_ID = {int(project_id) if project_id is not None else 'None'}")
    lines.append(f"GRAPH_VERSION = {version}")
    base_url_value = json.dumps(base_url_literal) if base_url_literal else "''"
    lines.append(f"BASE_URL = {base_url_value}")
    lines.append(f"HEADLESS = {headless_literal}")
    lines.append("SIM_THRESHOLD = float(os.getenv('KG_SCREEN_SIM_THRESHOLD', '0.25'))")
    lines.append("")
    lines.append("EMBEDDING_FN = SentenceTransformerEmbeddingFunction(model_name='all-MiniLM-L6-v2')")
    lines.append("")
    lines.append(f"GRAPH_NODES = {json.dumps(node_map, indent=2)}")
    lines.append(f"GRAPH_PATHS = {json.dumps(path_payloads, indent=2)}")
    lines.append("")
    lines.append("def _project_root():")
    lines.append("    env_root = os.getenv('SMARTAI_PROJECT_DIR', '').strip()")
    lines.append("    if env_root:")
    lines.append("        return _Path(env_root).resolve()")
    lines.append("    for parent in _SCRIPT_PATH.parents:")
    lines.append("        if parent.name == 'organizations':")
    lines.append("            return parent.parent")
    lines.append("    return _SCRIPT_PATH.parents[5]")
    lines.append("")
    lines.append("def _normalize(val: str) -> str:")
    lines.append("    return (val or '').strip().lower()")
    lines.append("")
    lines.append("def _similarity(a: str, b: str) -> float:")
    lines.append("    if not a or not b:")
    lines.append("        return 0.0")
    lines.append("    return SequenceMatcher(None, a.lower(), b.lower()).ratio()")
    lines.append("")
    lines.append("def _load_metadata_for_page(page_name: str):")
    lines.append("    page_key = normalize_page_name(page_name)")
    lines.append("    collection = get_collection('element_metadata', EMBEDDING_FN)")
    lines.append("    where = {'page_name': page_key}")
    lines.append("    if PROJECT_ID is not None:")
    lines.append("        where['project_id'] = int(PROJECT_ID)")
    lines.append("    try:")
    lines.append("        records = collection.get(where=where, include=['metadatas']) or {}")
    lines.append("        return records.get('metadatas') or []")
    lines.append("    except Exception:")
    lines.append("        return []")
    lines.append("")
    lines.append("def _resolve_element(label: str, page_name: str):")
    lines.append("    candidates = _load_metadata_for_page(page_name)")
    lines.append("    if not candidates:")
    lines.append("        return None")
    lines.append("    best = None")
    lines.append("    best_score = 0.0")
    lines.append("    for meta in candidates:")
    lines.append("        fields = []")
    lines.append("        for key in ('label_text', 'get_by_text', 'placeholder', 'text', 'aria_label', 'title_text'):")
    lines.append("            val = meta.get(key)")
    lines.append("            if val:")
    lines.append("                fields.append(str(val))")
    lines.append("        for field in fields:")
    lines.append("            score = _similarity(label, field)")
    lines.append("            if score > best_score:")
    lines.append("                best_score = score")
    lines.append("                best = meta")
    lines.append("    return best")
    lines.append("")
    lines.append("def _infer_value(label: str) -> str:")
    lines.append("    text = _normalize(label)")
    lines.append("    if 'email' in text:")
    lines.append("        return 'test@example.com'")
    lines.append("    if 'password' in text or 'pwd' in text:")
    lines.append("        return 'Test@12345'")
    lines.append("    if 'name' in text:")
    lines.append("        return 'Test User'")
    lines.append("    if 'phone' in text:")
    lines.append("        return '5550101'")
    lines.append("    if 'amount' in text or 'price' in text or 'cost' in text:")
    lines.append("        return '10'")
    lines.append("    if 'search' in text:")
    lines.append("        return 'test'")
    lines.append("    return 'sample'")
    lines.append("")
    lines.append("def _perform_action(page, action_type: str, label: str, page_name: str):")
    lines.append("    meta = _resolve_element(label, page_name)")
    lines.append("    locator = None")
    lines.append("    if meta and meta.get('unique_name') and hasattr(page, 'smartAI'):")
    lines.append("        locator = page.smartAI(meta.get('unique_name'))")
    lines.append("    if locator is None and meta:")
    lines.append("        if meta.get('get_by_text'):")
    lines.append("            locator = page.get_by_text(meta.get('get_by_text'))")
    lines.append("        elif meta.get('css_selector'):")
    lines.append("            locator = page.locator(meta.get('css_selector'))")
    lines.append("        elif meta.get('xpath'):")
    lines.append("            locator = page.locator(meta.get('xpath'))")
    lines.append("    if locator is None and label:")
    lines.append("        locator = page.get_by_text(label)")
    lines.append("")
    lines.append("    action = _normalize(action_type)")
    lines.append("    if action in ('click', 'submit'):")
    lines.append("        if locator is None:")
    lines.append("            raise AssertionError(f'Unable to resolve click target for {label}')")
    lines.append("        locator.first.click()")
    lines.append("        return")
    lines.append("    if action in ('type', 'fill'):")
    lines.append("        if locator is None:")
    lines.append("            raise AssertionError(f'Unable to resolve input for {label}')")
    lines.append("        locator.first.fill(_infer_value(label))")
    lines.append("        return")
    lines.append("    if action == 'select':")
    lines.append("        if locator is None:")
    lines.append("            raise AssertionError(f'Unable to resolve select for {label}')")
    lines.append("        locator.first.select_option(_infer_value(label))")
    lines.append("        return")
    lines.append("    if action == 'hover':")
    lines.append("        if locator is None:")
    lines.append("            raise AssertionError(f'Unable to resolve hover target for {label}')")
    lines.append("        locator.first.hover()")
    lines.append("        return")
    lines.append("    if action == 'navigate':")
    lines.append("        if label and label.startswith('http'):")
    lines.append("            page.goto(label)")
    lines.append("            return")
    lines.append("        if locator is not None:")
    lines.append("            locator.first.click()")
    lines.append("            return")
    lines.append("        raise AssertionError('Navigate action has no URL or locator')")
    lines.append("    raise AssertionError(f'Unsupported action_type: {action_type}')")
    lines.append("")
    lines.append("def _assert_on_screen(page, target_image_path: str):")
    lines.append("    if not target_image_path:")
    lines.append("        return")
    lines.append("    project_root = _project_root()")
    lines.append("    abs_target = (project_root / target_image_path).resolve()")
    lines.append("    if not abs_target.exists():")
    lines.append("        return")
    lines.append("    tmp_dir = _SRC_ROOT / 'tmp'")
    lines.append("    tmp_dir.mkdir(parents=True, exist_ok=True)")
    lines.append("    snap_path = tmp_dir / f'kg_snap_{int(time.time() * 1000)}.png'")
    lines.append("    page.screenshot(path=str(snap_path), full_page=True)")
    lines.append("    embeddings = embed_images([abs_target, snap_path])")
    lines.append("    if not embeddings or len(embeddings) < 2:")
    lines.append("        return")
    lines.append("    a, b = embeddings[0], embeddings[1]")
    lines.append("    dot = sum(x * y for x, y in zip(a, b))")
    lines.append("    mag_a = math.sqrt(sum(x * x for x in a))")
    lines.append("    mag_b = math.sqrt(sum(x * x for x in b))")
    lines.append("    score = dot / ((mag_a * mag_b) + 1e-12)")
    lines.append("    if score < SIM_THRESHOLD:")
    lines.append("        raise AssertionError(f'Screen similarity below threshold: {score:.3f}')")
    lines.append("")
    lines.append("def _attach_smartai(page, page_name: str):")
    lines.append("    metadata = _load_metadata_for_page(page_name)")
    lines.append("    if metadata:")
    lines.append("        patch_page_with_smartai(page, metadata)")
    lines.append("")
    lines.append("RUN_TAGS = {}")
    lines.append("")
    lines.append("def _run_path(page, payload):")
    lines.append("    steps = payload.get('steps') or []")
    lines.append("    for step in steps:")
    lines.append("        _attach_smartai(page, step.get('source_name') or '')")
    lines.append("        _perform_action(page, step.get('action_type') or 'click', step.get('label') or '', step.get('source_name') or '')")
    lines.append("        time.sleep(0.5)")
    lines.append("    _assert_on_screen(page, payload.get('final_image_path') or '')")
    lines.append("")
    lines.append("def _open_browser():")
    lines.append("    p = sync_playwright().start()")
    lines.append("    browser = p.chromium.launch(headless=HEADLESS)")
    lines.append("    context = browser.new_context()")
    lines.append("    page = context.new_page()")
    lines.append("    if BASE_URL:")
    lines.append("        page.goto(BASE_URL)")
    lines.append("    return p, browser, page")
    lines.append("")

    for payload in path_payloads:
        name = payload["name"]
        lines.append(f"def {name}():")
        lines.append("    p, browser, page = _open_browser()")
        lines.append("    try:")
        lines.append(f"        _run_path(page, {json.dumps(payload)})")
        lines.append("    finally:")
        lines.append("        browser.close()")
        lines.append("        p.stop()")
        lines.append("")

    lines.append("if __name__ == '__main__':")
    lines.append("    import sys as _sys")
    lines.append("    failures = 0")
    lines.append("    for entry in GRAPH_PATHS:")
    lines.append("        name = entry.get('name')")
    lines.append("        if not name:")
    lines.append("            continue")
    lines.append("        func = globals().get(name)")
    lines.append("        if not callable(func):")
    lines.append("            continue")
    lines.append("        try:")
    lines.append("            print(f'\\n[kg_runner] Running {name}...\\n')")
    lines.append("            run_allure_case(name, func)")
    lines.append("            print(f'[kg_runner] {name}: PASS')")
    lines.append("        except Exception as exc:")
    lines.append("            failures += 1")
    lines.append("            print(f'[kg_runner] {name}: FAIL -> {exc}')")
    lines.append("    if failures:")
    lines.append("        _sys.exit(1)")
    lines.append("    _sys.exit(0)")

    return "\n".join(lines), test_names
