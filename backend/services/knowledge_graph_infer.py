from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


_ACTION_KEYWORDS = {
    "add": "add",
    "create": "add",
    "new": "add",
    "apply": "apply",
    "application": "apply",
    "edit": "edit",
    "update": "edit",
    "view": "view",
    "detail": "view",
    "details": "view",
    "form": "form",
}

_ENTRY_KEYWORDS = {"login", "signin", "sign-in", "sign", "auth"}
_HUB_KEYWORDS = {"dashboard", "home", "overview", "menu"}
_STOPWORDS = {
    "page",
    "screen",
    "list",
    "form",
    "view",
    "details",
    "detail",
    "add",
    "create",
    "new",
    "edit",
    "update",
    "apply",
    "application",
    "dashboard",
    "home",
    "overview",
    "menu",
}

_LIST_KEYWORDS = {"list", "index", "directory", "catalog"}
_DETAIL_KEYWORDS = {"detail", "details", "view", "profile"}


@dataclass
class ScreenSignals:
    screen_id: str
    name: str
    tokens: List[str]
    entity_tokens: List[str]
    action: Optional[str]
    is_entry: bool
    is_hub: bool
    is_form: bool
    is_list: bool
    is_detail: bool
    is_leaf: bool


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _tokenize(text: str) -> List[str]:
    cleaned = _normalize(text)
    return [t for t in cleaned.split() if t]


def _singularize(token: str) -> str:
    if token.endswith("ies") and len(token) > 3:
        return token[:-3] + "y"
    if token.endswith("s") and len(token) > 3:
        return token[:-1]
    return token


def _infer_signals(screen_id: str, name: str) -> ScreenSignals:
    tokens = _tokenize(name)
    action = None
    for token in tokens:
        if token in _ACTION_KEYWORDS:
            action = _ACTION_KEYWORDS[token]
            break

    is_entry = any(t in _ENTRY_KEYWORDS for t in tokens)
    is_hub = any(t in _HUB_KEYWORDS for t in tokens)
    is_form = action in {"add", "apply", "edit", "form"}
    is_detail = any(t in _DETAIL_KEYWORDS for t in tokens) or action == "view"
    is_list = any(t in _LIST_KEYWORDS for t in tokens) or any(
        t.endswith("s") and len(t) > 3 for t in tokens
    )
    entity_tokens = []
    for token in tokens:
        if token in _STOPWORDS or token in _LIST_KEYWORDS or token in _DETAIL_KEYWORDS:
            continue
        if token in _ACTION_KEYWORDS:
            continue
        entity_tokens.append(_singularize(token))

    is_leaf = is_form or is_detail

    return ScreenSignals(
        screen_id=screen_id,
        name=name,
        tokens=tokens,
        entity_tokens=entity_tokens,
        action=action,
        is_entry=is_entry,
        is_hub=is_hub,
        is_form=is_form,
        is_list=is_list,
        is_detail=is_detail,
        is_leaf=is_leaf,
    )


def _entity_overlap(a: ScreenSignals, b: ScreenSignals) -> Tuple[int, List[str]]:
    overlap = sorted(set(a.entity_tokens).intersection(b.entity_tokens))
    return len(overlap), overlap


def _score_edge(source: ScreenSignals, target: ScreenSignals) -> Tuple[float, Dict[str, Any]]:
    reasons: List[str] = []
    score = 0.1

    overlap_count, overlap_tokens = _entity_overlap(source, target)
    if overlap_count:
        score += 0.45
        reasons.append(f"shared_entity:{','.join(overlap_tokens)}")

    if target.is_form:
        score += 0.35
        reasons.append("form_target")
    if target.is_detail:
        score += 0.2
        reasons.append("detail_target")
    if source.is_hub:
        score += 0.3
        reasons.append("hub_source")
    if source.is_hub and target.is_list:
        score += 0.25
        reasons.append("hub_to_list")
    if source.is_entry and target.is_hub:
        score += 0.7
        reasons.append("entry_to_hub")
    if source.is_list and (target.is_form or target.is_detail):
        if overlap_count:
            score += 0.45
            reasons.append("list_to_leaf_same_entity")
        else:
            score -= 0.4
            reasons.append("avoid_list_to_leaf_without_entity")

    if source.is_hub and target.is_form and not overlap_count:
        score -= 0.4
        reasons.append("avoid_hub_to_form_without_entity")
    if source.is_hub and target.is_hub:
        score -= 0.2
        reasons.append("avoid_hub_to_hub")
    if target.is_entry:
        score -= 0.5
        reasons.append("avoid_entry_target")

    if source.screen_id == target.screen_id:
        score = 0.0

    return min(score, 0.95), {"reasons": reasons, "overlap": overlap_tokens}


def _select_start(screens: List[ScreenSignals]) -> Optional[str]:
    for screen in screens:
        if screen.is_entry:
            return screen.screen_id
    for screen in screens:
        if screen.is_hub:
            return screen.screen_id
    return screens[0].screen_id if screens else None


def _layer_layout(
    signals: List[ScreenSignals],
    edges: List[Dict[str, Any]],
    start_screen_id: Optional[str],
) -> Dict[str, Dict[str, float]]:
    adjacency: Dict[str, List[str]] = {}
    incoming: Dict[str, List[str]] = {}
    out_counts: Dict[str, int] = {}
    in_counts: Dict[str, int] = {}
    for edge in edges:
        adjacency.setdefault(edge["from"], []).append(edge["to"])
        incoming.setdefault(edge["to"], []).append(edge["from"])
        out_counts[edge["from"]] = out_counts.get(edge["from"], 0) + 1
        in_counts[edge["to"]] = in_counts.get(edge["to"], 0) + 1

    signal_by_id = {s.screen_id: s for s in signals}

    layers: Dict[str, int] = {}
    if start_screen_id:
        queue = [(start_screen_id, 0)]
        layers[start_screen_id] = 0
        while queue:
            node_id, depth = queue.pop(0)
            for neighbor in adjacency.get(node_id, []):
                if neighbor not in layers:
                    layers[neighbor] = depth + 1
                    queue.append((neighbor, depth + 1))

    for screen in signals:
        if screen.screen_id in layers:
            continue
        if screen.is_entry:
            layers[screen.screen_id] = 0
        elif screen.is_hub:
            layers[screen.screen_id] = 1
        elif screen.is_list:
            layers[screen.screen_id] = 2
        elif screen.is_leaf:
            layers[screen.screen_id] = 3
        else:
            layers[screen.screen_id] = 2

    columns: Dict[int, List[str]] = {}
    for screen_id, layer in layers.items():
        columns.setdefault(layer, []).append(screen_id)

    positions: Dict[str, Dict[str, float]] = {}
    spacing_x = 320
    spacing_y = 220
    max_layer = max(columns.keys()) if columns else 0
    y_rows: Dict[int, List[Tuple[str, float]]] = {}

    for layer in range(max_layer + 1):
        ids = columns.get(layer, [])
        if not ids:
            continue
        ids_sorted = sorted(
            ids,
            key=lambda sid: (
                -out_counts.get(sid, 0),
                in_counts.get(sid, 0),
                (signal_by_id.get(sid).name if sid in signal_by_id else sid),
            ),
        )

        row_candidates: List[Tuple[str, float]] = []
        for screen_id in ids_sorted:
            parents = incoming.get(screen_id, [])
            parent_ys = [positions[p]["y"] for p in parents if p in positions]
            if parent_ys:
                base_y = sum(parent_ys) / len(parent_ys)
            else:
                base_y = float(len(row_candidates) * spacing_y)
            row_candidates.append((screen_id, base_y))

        # Stabilize and avoid overlaps while keeping parent alignment
        row_candidates.sort(key=lambda item: item[1])
        resolved: List[Tuple[str, float]] = []
        last_y: Optional[float] = None
        for screen_id, base_y in row_candidates:
            resolved_y = float(base_y)
            if last_y is not None and resolved_y - last_y < spacing_y:
                resolved_y = last_y + spacing_y
            resolved.append((screen_id, resolved_y))
            last_y = resolved_y

        y_rows[layer] = resolved

        for screen_id, y in resolved:
            positions[screen_id] = {
                "x": float(layer * spacing_x),
                "y": y,
            }

    return positions


def infer_graph_from_screens(
    screen_records: List[Dict[str, Any]],
    min_confidence: float = 0.45,
) -> Dict[str, Any]:
    signals = [
        _infer_signals(record.get("screen_id"), record.get("name") or record.get("screen_id") or "")
        for record in screen_records
        if record.get("screen_id")
    ]
    start_screen_id = _select_start(signals)

    edges: List[Dict[str, Any]] = []
    for source in signals:
        candidates: List[Tuple[float, int, ScreenSignals, Dict[str, Any]]] = []
        for target in signals:
            if source.screen_id == target.screen_id:
                continue
            score, meta = _score_edge(source, target)
            if score < min_confidence:
                continue
            overlap_count = len(meta.get("overlap") or [])
            candidates.append((score, overlap_count, target, meta))

        candidates.sort(key=lambda item: item[0], reverse=True)

        if source.is_list:
            same_entity = [c for c in candidates if c[1] > 0]
            if same_entity:
                candidates = same_entity

        max_out = 4 if source.is_hub or source.is_entry else 2
        selected: List[Tuple[float, int, ScreenSignals, Dict[str, Any]]] = []
        used_entities: set = set()
        for score, overlap_count, target, meta in candidates:
            entity = target.entity_tokens[0] if target.entity_tokens else target.screen_id
            if source.is_hub and entity in used_entities:
                continue
            selected.append((score, overlap_count, target, meta))
            used_entities.add(entity)
            if len(selected) >= max_out:
                break

        for score, overlap_count, target, meta in selected:
            edges.append(
                {
                    "id": f"{source.screen_id}->{target.screen_id}",
                    "from": source.screen_id,
                    "to": target.screen_id,
                    "action_type": "click",
                    "label": f"Open {target.name}",
                    "user_confirmed": False,
                    "inferred": True,
                    "confidence": round(score, 3),
                    "signals": meta,
                }
            )

    positions = _layer_layout(signals, edges, start_screen_id)

    nodes = []
    for record in screen_records:
        screen_id = record.get("screen_id")
        if not screen_id:
            continue
        position = positions.get(screen_id, {"x": 0.0, "y": 0.0})
        nodes.append(
            {
                "id": screen_id,
                "name": record.get("name") or screen_id,
                "image_path": record.get("relative_path") or record.get("image_path"),
                "position": position,
            }
        )

    return {
        "nodes": nodes,
        "edges": edges,
        "start_screen_id": start_screen_id,
        "inference": {
            "generated_at": None,
            "min_confidence": min_confidence,
        },
    }
