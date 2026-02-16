from fastapi import APIRouter, Depends, Query
from pathlib import Path
import json
import os
import re
from contextlib import contextmanager

from services.test_generation_utils import runtime_collection, filter_all_pages
from utils.match_utils import normalize_page_name
from utils.project_context import (
    filter_metadata_by_project,
    set_current_project_id,
    reset_current_project_id,
)
from utils.smart_ai_utils import ensure_smart_ai_module
from database.project_storage import DatabaseBackedProjectStorage
from .projects_api import _ensure_project_structure, get_current_user, get_user_project
from database.models import User
from database.session import get_db

router = APIRouter()


@contextmanager
def _temporary_project_env(project_paths: dict, project_id: int):
    previous = {
        "SMARTAI_PROJECT_DIR": os.environ.get("SMARTAI_PROJECT_DIR"),
        "SMARTAI_SRC_DIR": os.environ.get("SMARTAI_SRC_DIR"),
        "SMARTAI_CHROMA_PATH": os.environ.get("SMARTAI_CHROMA_PATH"),
        "SMARTAI_PROJECT_ID": os.environ.get("SMARTAI_PROJECT_ID"),
    }
    token = set_current_project_id(project_id)
    os.environ["SMARTAI_PROJECT_DIR"] = project_paths["project_root"]
    os.environ["SMARTAI_SRC_DIR"] = project_paths["src_dir"]
    os.environ["SMARTAI_CHROMA_PATH"] = project_paths["chroma_path"]
    os.environ["SMARTAI_PROJECT_ID"] = str(project_id)
    try:
        yield
    finally:
        reset_current_project_id(token)
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def safe_slug(value: str) -> str:
    return re.sub(r"\W+", "_", (value or "").lower()).strip("_") or "page"


def _load_json_list(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "[]")
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _page_entries_from_enrichment(meta_dir: Path, prefix: str) -> dict:
    page_entries: dict = {}
    pattern = f"{prefix}_*.json"
    for f in meta_dir.glob(pattern):
        if f.name == f"{prefix}.json":
            continue
        page_key = f.stem[len(prefix) + 1 :]
        entries = _load_json_list(f)
        if not entries:
            continue
        keys = {normalize_page_name(page_key)}
        if page_key:
            keys.add(page_key)
            keys.add(page_key.lower())
        keys.discard("")
        for key in keys:
            page_entries.setdefault(key, []).extend(entries)
    if page_entries:
        return page_entries

    aggregate_path = meta_dir / f"{prefix}.json"
    aggregate_entries = _load_json_list(aggregate_path)
    for entry in aggregate_entries:
        if not isinstance(entry, dict):
            continue
        page_name = (entry.get("page_name") or entry.get("page") or "").strip()
        if not page_name:
            continue
        keys = {normalize_page_name(page_name)}
        keys.add(page_name)
        keys.add(page_name.lower())
        keys.discard("")
        for key in keys:
            page_entries.setdefault(key, []).append(entry)
    return page_entries


def _class_name_from_slug(slug: str) -> str:
    parts = [p for p in re.split(r"[_\-\s]+", slug or "") if p]
    if not parts:
        return "Page"
    return "".join(p.capitalize() for p in parts) + "Page"


def _short_text(text: str, max_words: int = 6) -> str:
    words = [w for w in re.split(r"\s+", (text or "").strip()) if w]
    return " ".join(words[:max_words]) if words else ""


def _extract_page_path(entry: dict) -> str:
    for key in ("page_path", "url_path", "route", "path", "url"):
        value = (entry.get(key) or "").strip()
        if value:
            return value
    return ""


def _build_meta_literal(entry: dict) -> str:
    return json.dumps(entry, ensure_ascii=True)


def _action_type(entry: dict) -> str:
    ocr_type = (entry.get("ocr_type") or "").lower()
    # Prefer explicit checkbox/toggle hints regardless of OCR type.
    hint_fields = (
        "input_type",
        "element_type",
        "detected_type",
        "role",
        "aria_role",
        "intent",
        "unique_name",
        "tag_name",
    )
    for key in hint_fields:
        val = (entry.get(key) or "").lower()
        if any(k in val for k in ("checkbox", "radio", "toggle", "switch")):
            return "check"
    if ocr_type in (
        "textbox",
        "text",
        "input",
        "textarea",
        "email",
        "password",
        "date",
        "datepicker",
        "time",
        "timepicker",
    ):
        return "input"
    if ocr_type in ("select", "dropdown", "combobox"):
        return "select"
    if ocr_type in ("file", "fileinput", "upload"):
        return "upload"
    if ocr_type in ("checkbox", "radio", "radiogroup", "toggle", "switch"):
        return "check"
    if ocr_type in (
        "button",
        "submit",
        "iconbutton",
        "link",
        "anchor",
        "imagebutton",
        "tab",
        "tabpanel",
        "accordion",
        "panel",
        "menu",
        "menubar",
    ):
        return "click"
    return "static"


def _clean_name(value: str) -> str:
    if not value:
        return ""
    value = value.lower()
    value = re.sub(r"[\W_]+", "_", value)
    value = re.sub(r"\b[0-9a-f]{6,}\b", "", value)
    noise = {
        "action",
        "info",
        "label",
        "link",
        "button",
        "image",
        "icon",
        "ocr",
        "field",
        "textbox",
        "input",
        "text",
        "img",
        "span",
        "div",
    }
    parts = [p for p in value.split("_") if p and p not in noise]
    if not parts:
        return ""
    deduped = []
    for p in parts:
        if not deduped or deduped[-1] != p:
            deduped.append(p)
    name = "_".join(deduped)
    name = name[:40].strip("_")
    if not name:
        return ""
    if not re.match(r"^[a-z_]", name):
        name = f"field_{name}"
    return name


def _name_from_entry(entry: dict) -> str:
    for key in ("intent", "unique_name", "label_text", "get_by_text", "placeholder"):
        value = (entry.get(key) or "").strip()
        name = _clean_name(value)
        if name:
            return name
    return "element"


def _needs_visible_helper(entry: dict, action_type: str) -> bool:
    if entry.get("dom_matched") is False:
        return True
    return False


def _needs_text_helper(entry: dict, action_type: str) -> bool:
    if action_type not in ("click", "static"):
        return False
    label = (entry.get("label_text") or entry.get("get_by_text") or "").strip()
    return bool(label and _is_text_safe(label))


def _is_text_safe(text: str) -> bool:
    if not text:
        return False
    if len(text) > 60:
        return False
    if re.search(r"\$\s*\d", text):
        return False
    if len(re.findall(r"\d", text)) >= 6:
        return False
    return True


def _wrapper_signature(method_name: str) -> str:
    if method_name.startswith(("fill_", "enter_", "type_", "select_", "upload_")):
        return f"def {method_name}(page, value):"
    if method_name.startswith(("click_", "clear_")):
        return f"def {method_name}(page):"
    if method_name.startswith(("get_", "is_", "verify_", "assert_")):
        return f"def {method_name}(page):"
    return f"def {method_name}(page, *args, **kwargs):"


def _generate_legacy_page_methods(
    page_slug: str,
    class_name: str,
    method_names: list[str],
    assert_entries: list[tuple[str, str, str]],
) -> str:
    lines: list[str] = [
        "from __future__ import annotations",
        "",
        f"from pages.{page_slug}_page import {class_name}",
        "from playwright.sync_api import expect",
        "",
        "_PAGE_OBJ_CACHE = {}",
        "",
        "def _get_page_obj(page):",
        "    key = id(page)",
        "    obj = _PAGE_OBJ_CACHE.get(key)",
        "    if obj is None:",
        f"        obj = {class_name}(page, \"\")",
        "        _PAGE_OBJ_CACHE[key] = obj",
        "    return obj",
        "",
    ]
    for name in method_names:
        lines.append(_wrapper_signature(name))
        if name.startswith(("fill_", "enter_", "type_", "select_", "upload_")):
            lines.append(f"    return _get_page_obj(page).{name}(value)")
        elif name.startswith(("click_", "clear_", "get_", "is_", "verify_", "assert_")):
            lines.append(f"    return _get_page_obj(page).{name}()")
        else:
            lines.append(f"    return getattr(_get_page_obj(page), \"{name}\")(*args, **kwargs)")
        lines.append("")

    for field_name, locator_name, action_type in assert_entries:
        if action_type != "input":
            continue
        assert_name = f"assert_enter_{field_name}"
        lines.append(f"def {assert_name}(page, expected: str, timeout: int = 6000):")
        lines.append(f"    locator = _get_page_obj(page).{locator_name}")
        lines.append("    expect(locator).to_have_value(str(expected), timeout=timeout)")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _generate_page_file(page_slug: str, entries: list[dict]) -> tuple[str, list[str], str, list[tuple[str, str, str]]]:
    class_name = _class_name_from_slug(page_slug)
    page_path = ""
    for entry in entries:
        page_path = _extract_page_path(entry)
        if page_path:
            break

    used_methods: dict = {}
    used_locators: dict = {}

    def unique_name(base: str, used: dict) -> str:
        name = base
        if name not in used:
            used[name] = 1
            return name
        used[name] += 1
        return f"{base}_{used[name]}"

    lines: list[str] = [
        "from __future__ import annotations",
        "",
        "from playwright.sync_api import Page, Locator",
        "import json",
        "import re",
        "",
        "class BasePage:",
        "    def __init__(self, page: Page, base_url: str) -> None:",
        "        self.page = page",
        "        self.base_url = base_url",
        "",
        '    def open(self, path: str = "/") -> None:',
        "        self.page.goto(f\"{self.base_url}{path}\")",
        "",
        "    def goto(self, url: str) -> None:",
        "        self.page.goto(url)",
        "",
        "def _short_text(text: str, max_words: int = 6) -> str:",
        "    words = [w for w in re.split(r\"\\s+\", (text or \"\").strip()) if w]",
        "    return \" \".join(words[:max_words]) if words else \"\"",
        "",
        "def _is_text_safe(text: str) -> bool:",
        "    if not text:",
        "        return False",
        "    if len(text) > 60:",
        "        return False",
        "    if re.search(r\"\\$\\s*\\d\", text):",
        "        return False",
        "    if len(re.findall(r\"\\d\", text)) >= 6:",
        "        return False",
        "    return True",
        "",
        "def resolve_locator(page: Page, meta: dict) -> Locator:",
        "    scope = page",
        "    frame = meta.get(\"frame\") or meta.get(\"frame_locator\") or meta.get(\"iframe\") or meta.get(\"frame_path\")",
        "    if frame:",
        "        if isinstance(frame, str):",
        "            parts = [p.strip() for p in frame.split(\">>\") if p.strip()]",
        "        elif isinstance(frame, list):",
        "            parts = [str(p).strip() for p in frame if str(p).strip()]",
        "        else:",
        "            parts = []",
        "        for sel in parts:",
        "            try:",
        "                scope = scope.frame_locator(sel)",
        "            except Exception:",
        "                scope = page",
        "                break",
        "",
        "    if isinstance(meta, dict) and meta.get(\"dom_matched\") is False:",
        "        unique_name = (meta.get(\"unique_name\") or \"\").strip()",
        "        if unique_name and hasattr(page, \"smartAI\"):",
        "            try:",
        "                return page.smartAI(unique_name)",
        "            except Exception:",
        "                pass",
        "",
        "    test_id = (meta.get(\"test_id\") or meta.get(\"data_testid\") or meta.get(\"data_test_id\") or \"\").strip()",
        "    if test_id:",
        "        return scope.get_by_test_id(test_id)",
        "",
        "    dom_id = (meta.get(\"id\") or meta.get(\"dom_id\") or \"\").strip()",
        "    if dom_id:",
        "        safe_id = dom_id.replace('\"', '\\\\\"')",
        "        if re.match(r\"^[A-Za-z_][A-Za-z0-9_-]*$\", dom_id):",
        "            return scope.locator(f\"#{dom_id}\")",
        "        return scope.locator(f\"[id=\\\"{safe_id}\\\"]\")",
        "",
        "    get_by_role = meta.get(\"get_by_role\")",
        "    if isinstance(get_by_role, dict):",
        "        role = (get_by_role.get(\"role\") or \"\").strip()",
        "        name = (get_by_role.get(\"name\") or \"\").strip()",
        "        if role and name:",
        "            return scope.get_by_role(role, name=name)",
        "        if role:",
        "            return scope.get_by_role(role)",
        "    elif isinstance(get_by_role, str):",
        "        role = get_by_role.strip()",
        "        if role:",
        "            return scope.get_by_role(role)",
        "",
        "    label = (meta.get(\"get_by_label\") or \"\").strip()",
        "    if label:",
        "        try:",
        "            return scope.get_by_label(label)",
        "        except Exception:",
        "            pass",
        "",
        "    placeholder = (meta.get(\"placeholder\") or \"\").strip()",
        "    if placeholder:",
        "        return scope.get_by_placeholder(placeholder)",
        "",
        "    text = (meta.get(\"get_by_text\") or meta.get(\"label_text\") or \"\").strip()",
        "    if text:",
        "        if _is_text_safe(text):",
        "            return scope.get_by_text(text)",
        "        snippet = _short_text(text, max_words=6)",
        "        if snippet:",
        "            return scope.get_by_text(re.compile(re.escape(snippet), re.IGNORECASE))",
        "",
        "    css = (meta.get(\"css_selector\") or \"\").strip()",
        "    if css:",
        "        return scope.locator(css)",
        "",
        "    xpath = (meta.get(\"xpath\") or \"\").strip()",
        "    if xpath:",
        "        return scope.locator(f\"xpath={xpath}\")",
        "",
        "    unique_name = (meta.get(\"unique_name\") or \"\").strip()",
        "    if unique_name and hasattr(page, \"smartAI\"):",
        "        try:",
        "            return page.smartAI(unique_name)",
        "        except Exception:",
        "            pass",
        "",
        "    return scope.locator(\"body\")",
        "",
        f"class {class_name}(BasePage):",
        "    def __init__(self, page: Page, base_url: str) -> None:",
        "        super().__init__(page, base_url)",
        "",
    ]

    if page_path:
        if page_path.startswith("http://") or page_path.startswith("https://"):
            lines.extend(
                [
                    "    def open(self) -> None:",
                    "        \"\"\"Open the page using its configured path.\"\"\"",
                    f"        self.goto({json.dumps(page_path)})",
                ]
            )
        else:
            lines.extend(
                [
                    "    def open(self) -> None:",
                    "        \"\"\"Open the page using its configured path.\"\"\"",
                    f"        super().open({json.dumps(page_path)})",
                ]
            )
    else:
        lines.extend(
            [
                '    def open(self, path: str = "/") -> None:',
                "        \"\"\"Open the page using a provided path.\"\"\"",
                "        super().open(path)",
            ]
        )

    generated_methods: list[str] = []
    assert_entries: list[tuple[str, str, str]] = []
    for entry in entries:
        name = _name_from_entry(entry)
        locator_name = unique_name(f"{name}_locator", used_locators)
        meta_literal = _build_meta_literal(entry)
        lines.extend(
            [
                "",
                "    @property",
                f"    def {locator_name}(self) -> Locator:",
                f"        meta = json.loads(r'''{meta_literal}''')",
                "        return resolve_locator(self.page, meta)",
            ]
        )

        action_type = _action_type(entry)
        if action_type == "input":
            fill_name = unique_name(f"fill_{name}", used_methods)
            clear_name = unique_name(f"clear_{name}", used_methods)
            value_name = unique_name(f"get_{name}_value", used_methods)
            type_name = unique_name(f"type_{name}", used_methods)
            press_name = unique_name(f"press_{name}", used_methods)
            generated_methods.extend([fill_name, clear_name, value_name])
            generated_methods.extend([type_name, press_name])
            assert_entries.append((name, locator_name, action_type))
            lines.extend(
                [
                    "",
                    f"    def {fill_name}(self, value: str) -> None:",
                    f"        \"\"\"Fill {name}.\"\"\"",
                    f"        self.{locator_name}.fill(value)",
                    "",
                    f"    def {type_name}(self, value: str, delay: int = 0) -> None:",
                    f"        \"\"\"Type into {name} without clearing.\"\"\"",
                    f"        if delay:",
                    f"            self.{locator_name}.type(value, delay=delay)",
                    f"        else:",
                    f"            self.{locator_name}.type(value)",
                    "",
                    f"    def {press_name}(self, key: str) -> None:",
                    f"        \"\"\"Press a key on {name}.\"\"\"",
                    f"        self.{locator_name}.press(key)",
                    "",
                    f"    def {clear_name}(self) -> None:",
                    f"        \"\"\"Clear {name}.\"\"\"",
                    f"        self.{locator_name}.fill(\"\")",
                    "",
                    f"    def {value_name}(self) -> str:",
                    f"        \"\"\"Return {name} value.\"\"\"",
                    f"        return self.{locator_name}.input_value()",
                ]
            )
        elif action_type == "select":
            select_name = unique_name(f"select_{name}", used_methods)
            value_name = unique_name(f"get_{name}_value", used_methods)
            generated_methods.extend([select_name, value_name])
            lines.extend(
                [
                    "",
                    f"    def {select_name}(self, value: str) -> None:",
                    f"        \"\"\"Select {name}.\"\"\"",
                    f"        locator = self.{locator_name}",
                    f"        try:",
                    f"            locator.select_option(value)",
                    f"            return",
                    f"        except Exception:",
                    f"            pass",
                    f"        # Combobox-style fallback",
                    f"        try:",
                    f"            locator.click(timeout=5000)",
                    f"        except Exception:",
                    f"            locator.click()",
                    f"        try:",
                    f"            self.page.get_by_role(\"option\", name=value).click(timeout=5000)",
                    f"            return",
                    f"        except Exception:",
                    f"            pass",
                    f"        self.page.get_by_text(value, exact=True).click()",
                    "",
                    f"    def {value_name}(self) -> str:",
                    f"        \"\"\"Return {name} value.\"\"\"",
                    f"        return self.{locator_name}.input_value()",
                ]
            )
        elif action_type == "check":
            check_name = unique_name(f"check_{name}", used_methods)
            uncheck_name = unique_name(f"uncheck_{name}", used_methods)
            generated_methods.extend([check_name, uncheck_name])
            label_text = (entry.get("label_text") or entry.get("get_by_text") or "").replace('"', '\\"')
            lines.extend(
                [
                    "",
                    f"    def {check_name}(self) -> None:",
                    f"        \"\"\"Check {name}.\"\"\"",
                    f"        page = self.page",
                    f"        label = \"{label_text}\"",
                    f"        if label:",
                    f"            try:",
                    f"                page.get_by_label(label).check()",
                    f"                return",
                    f"            except Exception:",
                    f"                pass",
                    f"            try:",
                    f"                page.locator(f\"label:has-text(\\\"{label_text}\\\")\").first.click()",
                    f"                return",
                    f"            except Exception:",
                    f"                pass",
                    f"        try:",
                    f"            self.{locator_name}.check()",
                    f"            return",
                    f"        except Exception:",
                    f"            self.{locator_name}.click()",
                    "",
                    f"    def {uncheck_name}(self) -> None:",
                    f"        \"\"\"Uncheck {name}.\"\"\"",
                    f"        page = self.page",
                    f"        label = \"{label_text}\"",
                    f"        if label:",
                    f"            try:",
                    f"                page.get_by_label(label).uncheck()",
                    f"                return",
                    f"            except Exception:",
                    f"                pass",
                    f"            try:",
                    f"                page.locator(f\"label:has-text(\\\"{label_text}\\\")\").first.click()",
                    f"                return",
                    f"            except Exception:",
                    f"                pass",
                    f"        try:",
                    f"            self.{locator_name}.uncheck()",
                    f"            return",
                    f"        except Exception:",
                    f"            self.{locator_name}.click()",
                ]
            )
        elif action_type == "upload":
            upload_name = unique_name(f"upload_{name}", used_methods)
            generated_methods.append(upload_name)
            lines.extend(
                [
                    "",
                    f"    def {upload_name}(self, file_path: str) -> None:",
                    f"        \"\"\"Upload file to {name}.\"\"\"",
                    f"        self.{locator_name}.set_input_files(file_path)",
                ]
            )
        elif action_type == "click":
            click_name = unique_name(f"click_{name}", used_methods)
            dblclick_name = unique_name(f"dblclick_{name}", used_methods)
            tap_name = unique_name(f"tap_{name}", used_methods)
            hover_name = unique_name(f"hover_{name}", used_methods)
            generated_methods.extend([click_name, dblclick_name, tap_name, hover_name])
            lines.extend(
                [
                    "",
                    f"    def {click_name}(self) -> None:",
                    f"        \"\"\"Click {name}.\"\"\"",
                    f"        self.{locator_name}.click()",
                    "",
                    f"    def {dblclick_name}(self) -> None:",
                    f"        \"\"\"Double click {name}.\"\"\"",
                    f"        self.{locator_name}.dblclick()",
                    "",
                    f"    def {tap_name}(self) -> None:",
                    f"        \"\"\"Tap {name}.\"\"\"",
                    f"        self.{locator_name}.tap()",
                    "",
                    f"    def {hover_name}(self) -> None:",
                    f"        \"\"\"Hover {name}.\"\"\"",
                    f"        self.{locator_name}.hover()",
                ]
            )
            if _needs_text_helper(entry, action_type):
                text_name = unique_name(f"get_{name}_text", used_methods)
                generated_methods.append(text_name)
                lines.extend(
                    [
                        "",
                        f"    def {text_name}(self) -> str:",
                        f"        \"\"\"Return {name} text.\"\"\"",
                        f"        return self.{locator_name}.inner_text()",
                    ]
                )
        else:
            if _needs_text_helper(entry, action_type):
                text_name = unique_name(f"get_{name}_text", used_methods)
                generated_methods.append(text_name)
                lines.extend(
                    [
                        "",
                        f"    def {text_name}(self) -> str:",
                        f"        \"\"\"Return {name} text.\"\"\"",
                        f"        return self.{locator_name}.inner_text()",
                    ]
                )

        if _needs_visible_helper(entry, action_type):
            visible_name = unique_name(f"is_{name}_visible", used_methods)
            generated_methods.append(visible_name)
            lines.extend(
                [
                    "",
                    f"    def {visible_name}(self) -> bool:",
                    f"        \"\"\"Return True if {name} is visible.\"\"\"",
                    f"        return self.{locator_name}.is_visible()",
                ]
            )

    return "\n".join(lines) + "\n", generated_methods, class_name, assert_entries


@router.post("/{project_id}/rag/generate-page-methods")
def generate_page_methods(
    project_id: int,
    pages: str | None = Query(None, description="Comma-separated page names to regenerate"),
    db=Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    project = get_user_project(db, project_id, current_user)
    project_paths = _ensure_project_structure(project)
    project_src_dir = project_paths["src_dir"]

    run_folder = Path(project_src_dir)
    pages_dir = run_folder / "pages"
    meta_dir = run_folder / "metadata"
    project_chroma_path = project_paths["chroma_path"]

    storage = DatabaseBackedProjectStorage(project, run_folder, db)
    with _temporary_project_env(project_paths, project.id):
        ensure_smart_ai_module(storage)
        collection = runtime_collection(project_chroma_path)

    if pages:
        target_pages = [
            normalize_page_name(p.strip())
            for p in pages.split(",")
            if p.strip()
        ]
        target_pages = [p for p in target_pages if p]
    else:
        target_pages = filter_all_pages(project_chroma_path)

    result = {}
    records = collection.get()
    page_entries: dict[str, list[dict]] = {}
    for meta in filter_metadata_by_project(records.get("metadatas", [])):
        original = (meta.get("page_name") or "").strip()
        keys = {normalize_page_name(original)}
        if original:
            keys.add(original)
            keys.add(original.lower())
        keys.discard("")
        for key in keys:
            page_entries.setdefault(key, []).append(meta)
    after_entries = _page_entries_from_enrichment(meta_dir, "after_enrichment")
    before_entries = _page_entries_from_enrichment(meta_dir, "before_enrichment")
    for key, entries in after_entries.items():
        page_entries.setdefault(key, []).extend(entries)
    for key, entries in before_entries.items():
        page_entries.setdefault(key, []).extend(entries)

    if not target_pages:
        target_pages = sorted(page_entries.keys())
        if not target_pages:
            target_pages = filter_all_pages(project_chroma_path)

    pages_dir.mkdir(parents=True, exist_ok=True)

    for page in target_pages:
        entries = list(page_entries.get(page, []))
        if not entries:
            direct_file = meta_dir / f"after_enrichment_{page}.json"
            if direct_file.exists():
                entries = _load_json_list(direct_file)
        if not entries:
            direct_file = meta_dir / f"before_enrichment_{page}.json"
            if direct_file.exists():
                entries = _load_json_list(direct_file)
        if not entries:
            continue

        page_slug = safe_slug(page)
        filename = pages_dir / f"{page_slug}_page.py"

        pom_code, method_names, class_name, assert_entries = _generate_page_file(page_slug, entries)
        filename.write_text(pom_code, encoding="utf-8")
        storage.write_file(filename.relative_to(run_folder).as_posix(), pom_code, "utf-8")

        legacy_name = pages_dir / f"{page_slug}_page_methods.py"
        legacy_code = _generate_legacy_page_methods(page_slug, class_name, method_names, assert_entries)
        legacy_name.write_text(legacy_code, encoding="utf-8")
        storage.write_file(legacy_name.relative_to(run_folder).as_posix(), legacy_code, "utf-8")
        result[page] = {"filename": str(filename)}

    return result
