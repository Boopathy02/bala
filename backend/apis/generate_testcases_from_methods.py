from fastapi import APIRouter, HTTPException
from pathlib import Path
import ast
import os
import re

router = APIRouter()


def next_test_index(tests_dir: Path) -> int:
    """Returns the next test index for file naming."""
    test_files = list(tests_dir.glob("test_*.py"))
    if not test_files:
        return 1
    indices = [
        int(re.search(r"test_(\d+)\.py", f.name).group(1))
        for f in test_files
        if re.match(r"test_\d+\.py", f.name)
    ]
    return max(indices, default=0) + 1


def read_page_methods(page_method_path: Path) -> str:
    """Reads the contents of a generated page methods file."""
    return page_method_path.read_text(encoding="utf-8")


def _extract_class_methods_from_page_file(file_path: Path) -> list[tuple[str, list[tuple[str, int]]]]:
    try:
        source = file_path.read_text(encoding="utf-8")
    except Exception:
        return []
    try:
        tree = ast.parse(source)
    except Exception:
        return []

    results: list[tuple[str, list[tuple[str, int]]]] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if node.name == "BasePage" or not node.name.endswith("Page"):
            continue
        methods: list[tuple[str, int]] = []
        for item in node.body:
            if not isinstance(item, ast.FunctionDef):
                continue
            if item.name in ("__init__", "open", "goto"):
                continue
            if item.name.startswith("_"):
                continue
            is_property = any(
                isinstance(dec, ast.Name) and dec.id == "property"
                for dec in item.decorator_list
            )
            if is_property:
                continue
            arg_count = max(len(item.args.args) - 1, 0)
            methods.append((item.name, arg_count))
        results.append((node.name, methods))
    return results


def _collect_page_files(pages_dir: Path) -> list[Path]:
    files = list(pages_dir.glob("*_page.py"))
    files += list(pages_dir.glob("*_page_methods.py"))
    return sorted(set(files))


@router.post("/rag/generate-from-method")
def generate_test_from_methods():
    src_dir = os.environ.get("SMARTAI_SRC_DIR")
    if not src_dir:
        raise HTTPException(status_code=400, detail="No active project. Start a project to set SMARTAI_SRC_DIR.")
    run_folder = Path(src_dir)
    pages_dir = run_folder / "pages"
    tests_dir = run_folder / "tests"

    tests_dir.mkdir(parents=True, exist_ok=True)
    pages_dir.mkdir(parents=True, exist_ok=True)

    method_files = _collect_page_files(pages_dir)
    if not method_files:
        return {"error": "No page objects or page methods found. Please generate page objects first."}

    imports = [
        "import os",
        "from playwright.sync_api import sync_playwright",
    ]

    test_invocations: list[str] = []
    class_inits: list[str] = []

    for method_file in method_files:
        if method_file.name.endswith("_page.py"):
            class_infos = _extract_class_methods_from_page_file(method_file)
            for class_name, methods in class_infos:
                imports.append(f"from pages.{method_file.stem} import {class_name}")
                instance_name = re.sub(r"page$", "", class_name, flags=re.IGNORECASE) or class_name
                instance_name = re.sub(r"[^a-zA-Z0-9_]", "_", instance_name).lower()
                instance_var = f"{instance_name}_page"
                class_inits.append(
                    f"        {instance_var} = {class_name}(page, BASE_URL)"
                )
                class_inits.append("        if BASE_URL:")
                class_inits.append(f"            {instance_var}.open()")
                for method_name, arg_count in methods:
                    if arg_count == 0:
                        test_invocations.append(f"        {instance_var}.{method_name}()")
                    elif arg_count == 1:
                        test_invocations.append(
                            f"        {instance_var}.{method_name}('demo_value')"
                        )
            continue

        methods_code = read_page_methods(method_file)
        for line in methods_code.splitlines():
            line = line.strip()
            if line.startswith("from ") or line.startswith("import "):
                imports.append(line)
            elif line.startswith("def "):
                pass

        func_defs = re.findall(r"def\s+([a-zA-Z_][a-zA-Z0-9_]*)\((.*?)\):", methods_code)
        for fn, params in func_defs:
            if "page, value" in params:
                test_invocations.append(f"        {fn}(page, 'demo_value')")
            elif "page" in params:
                test_invocations.append(f"        {fn}(page)")

        imports.append(f"from pages.{method_file.stem} import *")

    script_lines = []
    script_lines += sorted(set(imports))
    script_lines.append("")
    script_lines.append("BASE_URL = os.getenv('BASE_URL', '')")
    script_lines.append("")
    script_lines.append("def test_generated():")
    script_lines.append("    with sync_playwright() as p:")
    script_lines.append("        browser = p.chromium.launch(headless=False)")
    script_lines.append("        context = browser.new_context()")
    script_lines.append("        page = context.new_page()")
    if class_inits:
        script_lines += class_inits
    script_lines += test_invocations
    script_lines.append("        browser.close()")

    script_content = "\n".join(script_lines)

    idx = next_test_index(tests_dir)
    out_file = tests_dir / f"test_{idx}.py"
    out_file.write_text(script_content, encoding="utf-8")

    return {
        "filename": str(out_file),
        "status": "Test generated",
        "test_code": script_content,
    }
