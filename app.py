"""TexForge — self-hosted LaTeX editor (Overleaf-style) backed by tectonic.

Design notes:
  * No Docker, no CDN: CodeMirror/PDF.js assets are served from static/, tectonic is the
    compiler that already builds our papers, so what you see here is what the papers get.
  * Projects are plain directories under PROJECTS_ROOT plus any directory registered in
    projects.json (so ~/Speech/docs/paper_* trees can be edited in place, no copying).
  * Every path from the client is resolved and checked to stay inside its project root —
    the editor must never read or write outside a registered project.

Run:  ~/TexForge/.venv/bin/python app.py   (port 7000)
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory

HERE = Path(__file__).resolve().parent
PROJECTS_ROOT = HERE / "projects"
REGISTRY = HERE / "projects.json"
TECTONIC = os.path.expanduser("~/.local/bin/tectonic")
TEXT_EXT = {".tex", ".bib", ".cls", ".sty", ".txt", ".md", ".bbl", ".json", ".yaml", ".yml"}
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
MAX_COMPILE_S = 180

app = Flask(__name__, static_folder="static")


def load_registry() -> dict[str, str]:
    """name -> absolute root. Local dirs under projects/ are always included."""
    reg: dict[str, str] = {}
    if REGISTRY.exists():
        reg.update(json.loads(REGISTRY.read_text()))
    PROJECTS_ROOT.mkdir(exist_ok=True)
    for d in sorted(PROJECTS_ROOT.iterdir()):
        if d.is_dir() and d.name not in SKIP_DIRS:
            reg.setdefault(d.name, str(d))
    return reg


def project_root(name: str) -> Path:
    reg = load_registry()
    if name not in reg:
        raise KeyError(name)
    return Path(reg[name]).resolve()


def safe_path(name: str, rel: str) -> Path:
    """Resolve rel inside the project and refuse anything that escapes it."""
    root = project_root(name)
    p = (root / rel).resolve()
    if root not in p.parents and p != root:
        raise PermissionError(f"path escapes project: {rel}")
    return p


def tree(root: Path, base: Path) -> list[dict]:
    out = []
    for p in sorted(root.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        if p.name.startswith(".") or p.name in SKIP_DIRS:
            continue
        rel = str(p.relative_to(base))
        if p.is_dir():
            out.append({"name": p.name, "path": rel, "dir": True, "children": tree(p, base)})
        else:
            out.append({"name": p.name, "path": rel, "dir": False,
                        "editable": p.suffix.lower() in TEXT_EXT})
    return out


@app.get("/")
def index():
    return send_from_directory(HERE, "index.html")


@app.get("/static/<path:f>")
def static_file(f):
    return send_from_directory(app.static_folder, f)


@app.get("/api/projects")
def api_projects():
    reg = load_registry()
    return jsonify([{"name": k, "root": v} for k, v in sorted(reg.items())])


@app.post("/api/projects")
def api_add_project():
    """Register an existing directory (e.g. a paper tree) or create a new blank project."""
    d = request.get_json(force=True)
    name = (d.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name required"}), 400
    reg = json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {}
    path = (d.get("path") or "").strip()
    if path:                                          # register existing tree
        p = Path(os.path.expanduser(path)).resolve()
        if not p.is_dir():
            return jsonify({"error": f"not a directory: {p}"}), 400
        reg[name] = str(p)
    else:                                             # new blank project with a starter main.tex
        p = (PROJECTS_ROOT / name).resolve()
        p.mkdir(parents=True, exist_ok=True)
        main = p / "main.tex"
        if not main.exists():
            main.write_text("\\documentclass{article}\n\\begin{document}\n"
                            f"\\title{{{name}}}\n\\maketitle\n\nMerhaba TexForge.\n"
                            "\\end{document}\n", encoding="utf-8")
        reg[name] = str(p)
    REGISTRY.write_text(json.dumps(reg, indent=1, ensure_ascii=False))
    return jsonify({"ok": True, "name": name, "root": reg[name]})


@app.get("/api/tree/<name>")
def api_tree(name):
    try:
        root = project_root(name)
    except KeyError:
        return jsonify({"error": "unknown project"}), 404
    return jsonify(tree(root, root))


@app.get("/api/file/<name>")
def api_read(name):
    rel = request.args.get("path", "")
    try:
        p = safe_path(name, rel)
    except (KeyError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400
    if not p.is_file():
        return jsonify({"error": "not found"}), 404
    return jsonify({"path": rel, "content": p.read_text(encoding="utf-8", errors="replace")})


@app.post("/api/file/<name>")
def api_write(name):
    d = request.get_json(force=True)
    try:
        p = safe_path(name, d.get("path", ""))
    except (KeyError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(d.get("content", ""), encoding="utf-8")
    return jsonify({"ok": True, "bytes": p.stat().st_size, "saved": time.strftime("%H:%M:%S")})


@app.post("/api/compile/<name>")
def api_compile(name):
    """Run tectonic on the given main file; return log + whether a PDF was produced."""
    d = request.get_json(force=True)
    rel = d.get("main", "main.tex")
    try:
        main = safe_path(name, rel)
    except (KeyError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400
    if not main.is_file():
        return jsonify({"error": f"main not found: {rel}"}), 404
    t0 = time.time()
    try:
        proc = subprocess.run([TECTONIC, main.name], cwd=str(main.parent),
                              capture_output=True, text=True, timeout=MAX_COMPILE_S)
        log = (proc.stdout or "") + (proc.stderr or "")
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        log, rc = f"TIMEOUT after {MAX_COMPILE_S}s", 124
    pdf = main.with_suffix(".pdf")
    return jsonify({"rc": rc, "log": log[-20000:], "seconds": round(time.time() - t0, 1),
                    "pdf": str(pdf.relative_to(project_root(name))) if pdf.is_file() else None,
                    "pdf_mtime": int(pdf.stat().st_mtime) if pdf.is_file() else 0})


@app.get("/api/pdf/<name>")
def api_pdf(name):
    rel = request.args.get("path", "main.pdf")
    try:
        p = safe_path(name, rel)
    except (KeyError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400
    if not p.is_file():
        return jsonify({"error": "no pdf yet"}), 404
    return send_file(p, mimetype="application/pdf", conditional=True)


if __name__ == "__main__":
    PROJECTS_ROOT.mkdir(exist_ok=True)
    app.run(host="0.0.0.0", port=7000, threaded=True)
