"""TexForge — self-hosted LaTeX editor (Overleaf-style) backed by tectonic.

Design notes:
  * No Docker, no CDN: CodeMirror/PDF.js assets are served from static/, tectonic is the
    compiler that already builds our papers, so what you see here is what the papers get.
  * Projects are plain directories under PROJECTS_ROOT plus any directory registered in
    projects.json (so ~/Speech/docs/paper_* trees can be edited in place, no copying).
  * Every path from the client is resolved and checked to stay inside its project root —
    the editor must never read or write outside a registered project.

Security model (the server may bind 0.0.0.0, so both layers matter):
  * Token gate: every /api/* call must carry the shared secret (X-Auth header or ?token=).
    The token comes from $TEXFORGE_TOKEN, else it is auto-generated once into
    ~/.texforge_token (mode 0600) and printed at startup.
  * Registration allowlist: a directory can be registered as a project only if it lives
    inside one of TEXFORGE_ROOTS (default: the local projects/ dir and ~/Speech). This stops
    a caller from registering ~ or / and reading secrets through the file API.

Env:
  TEXFORGE_TOKEN   shared secret (default: auto-generated, persisted to ~/.texforge_token)
  TEXFORGE_HOST    bind address (default 0.0.0.0)
  TEXFORGE_PORT    bind port    (default 7000)
  TEXFORGE_ROOTS   ':'-separated dirs allowed to be registered (default: projects/ + ~/Speech)

Run:  ~/TexForge/.venv/bin/python app.py
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import threading
import re
import time
from pathlib import Path

from flask import Flask, jsonify, request, send_file, send_from_directory

HERE = Path(__file__).resolve().parent
PROJECTS_ROOT = HERE / "projects"
REGISTRY = HERE / "projects.json"


def _resolve_tectonic() -> str:
    """Prefer ~/.local/bin/tectonic, else whatever is on PATH."""
    cand = Path(os.path.expanduser("~/.local/bin/tectonic"))
    if cand.exists():
        return str(cand)
    from shutil import which
    return which("tectonic") or str(cand)


TECTONIC = _resolve_tectonic()
TEXT_EXT = {".tex", ".bib", ".cls", ".sty", ".txt", ".md", ".bbl", ".json", ".yaml", ".yml"}
READONLY_EXT = {".log", ".aux", ".blg", ".out", ".toc", ".fls", ".synctex"}
PDF_EXT = {".pdf"}
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
MAX_COMPILE_S = 180
MAX_COMPILES = 2                       # cap concurrent tectonic runs (DoS guard)
_compile_slots = threading.Semaphore(MAX_COMPILES)


# --------------------------------------------------------------------------- auth
def _load_token() -> str:
    tok = os.environ.get("TEXFORGE_TOKEN", "").strip()
    if tok:
        return tok
    tf = Path(os.path.expanduser("~/.texforge_token"))
    if tf.exists():
        return tf.read_text().strip()
    tok = secrets.token_urlsafe(24)
    tf.write_text(tok)
    os.chmod(tf, 0o600)
    return tok


TOKEN = _load_token()


def _client_token() -> str:
    return (request.headers.get("X-Auth")
            or request.args.get("token")
            or (request.get_json(silent=True) or {}).get("_token", "")
            or "")


# --------------------------------------------------------------------------- roots
def _allowed_roots() -> list[Path]:
    env = os.environ.get("TEXFORGE_ROOTS", "").strip()
    if env:
        roots = [Path(os.path.expanduser(x)).resolve() for x in env.split(":") if x]
    else:
        roots = [PROJECTS_ROOT.resolve(), Path(os.path.expanduser("~/Speech")).resolve()]
    return roots


def _inside_allowed(p: Path) -> bool:
    p = p.resolve()
    for r in _allowed_roots():
        if p == r or r in p.parents:
            return True
    return False


app = Flask(__name__, static_folder="static")


@app.before_request
def _gate():
    """Require the token on every API route; static assets and the shell page stay open."""
    path = request.path
    if path.startswith("/api/"):
        if not hmac.compare_digest(_client_token(), TOKEN):
            return jsonify({"error": "unauthorized"}), 401
    return None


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
            ext = p.suffix.lower()
            kind = ("tex" if ext in TEXT_EXT else "pdf" if ext in PDF_EXT
                    else "log" if ext in READONLY_EXT else "bin")
            out.append({"name": p.name, "path": rel, "dir": False,
                        "editable": ext in TEXT_EXT, "kind": kind})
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
    if not name or "/" in name or name in {".", ".."}:
        return jsonify({"error": "invalid name"}), 400
    reg = json.loads(REGISTRY.read_text()) if REGISTRY.exists() else {}
    path = (d.get("path") or "").strip()
    if path:                                          # register existing tree
        p = Path(os.path.expanduser(path)).resolve()
        if not p.is_dir():
            return jsonify({"error": f"not a directory: {p}"}), 400
        if not _inside_allowed(p):
            allowed = ", ".join(str(r) for r in _allowed_roots())
            return jsonify({"error": f"path not inside an allowed root ({allowed})"}), 403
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
    ext = p.suffix.lower()
    if ext not in TEXT_EXT and ext not in READONLY_EXT:
        return jsonify({"error": f"binary file: {rel}"}), 415
    return jsonify({"path": rel, "readonly": ext in READONLY_EXT,
                    "content": p.read_text(encoding="utf-8", errors="replace")})


@app.post("/api/file/<name>")
def api_write(name):
    d = request.get_json(force=True)
    try:
        p = safe_path(name, d.get("path", ""))
    except (KeyError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400
    if p.suffix.lower() not in TEXT_EXT:
        return jsonify({"error": f"read-only file type: {p.suffix}"}), 403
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
    with _compile_slots:
        try:
            proc = subprocess.run([TECTONIC, main.name], cwd=str(main.parent),
                                  capture_output=True, text=True, timeout=MAX_COMPILE_S)
            log = (proc.stdout or "") + (proc.stderr or "")
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            log, rc = f"TIMEOUT after {MAX_COMPILE_S}s", 124
        except FileNotFoundError:
            log, rc = (f"tectonic not found at {TECTONIC}. Install it or set it on PATH.", 127)
    pdf = main.with_suffix(".pdf")
    return jsonify({"rc": rc, "log": log[-20000:], "seconds": round(time.time() - t0, 1),
                    "pdf": str(pdf.relative_to(project_root(name))) if pdf.is_file() else None,
                    "pdf_mtime": int(pdf.stat().st_mtime) if pdf.is_file() else 0})


@app.get("/api/freshness/<name>")
def api_freshness(name):
    """PDF'in kaynaktan GERI kalip kalmadigini soyler.

    Kullanici 'ekranda gordugum PDF guncel mi?' diye emin olamiyordu. Bu uc yani
    karsilastirir: en son degisen kaynak dosya, PDF'in mtime'i ve gecen sure.
    stale=True ise PDF'ten SONRA duzenlenmis bir .tex var demektir.
    """
    rel = request.args.get("path", "main.pdf")
    try:
        pdf = safe_path(name, rel)
        root = project_root(name)
    except (KeyError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400
    newest, newest_t = None, 0.0
    for f in root.rglob("*"):
        if f.suffix.lower() in TEXT_EXT and f.is_file() and not any(
                d in f.parts for d in SKIP_DIRS):
            m = f.stat().st_mtime
            if m > newest_t:
                newest, newest_t = f, m
    if not pdf.is_file():
        return jsonify({"pdf": None, "stale": True,
                        "newest_source": str(newest.relative_to(root)) if newest else None})
    pdf_t = pdf.stat().st_mtime
    # Dahili surum damgasi (version.tex) varsa numarasini da don: kullanici indirdigi
    # PDF'in kapaginda ayni numarayi gorup dogru dosyayi aldigindan emin olabilsin.
    version = None
    for vf in root.rglob("version.tex"):
        if any(d in vf.parts for d in SKIP_DIRS):
            continue
        m = re.search(r"\\newcommand\{\\paperversion\}\{([^}]*)\}", vf.read_text(
            encoding="utf-8", errors="replace"))
        if m:
            version = m.group(1)
            break
    return jsonify({
        "pdf": rel,
        "version": version,
        "pdf_mtime": int(pdf_t),
        "pdf_age_s": int(time.time() - pdf_t),
        "newest_source": str(newest.relative_to(root)) if newest else None,
        "source_mtime": int(newest_t),
        "stale": newest_t > pdf_t + 1,
        "lag_s": int(newest_t - pdf_t),
    })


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
    host = os.environ.get("TEXFORGE_HOST", "0.0.0.0")
    port = int(os.environ.get("TEXFORGE_PORT", "7000"))
    print(f"TexForge on http://{host}:{port}")
    print(f"  auth token: {TOKEN}")
    print(f"  allowed registration roots: {', '.join(str(r) for r in _allowed_roots())}")
    try:
        from waitress import serve                    # production WSGI if available
        print("  server: waitress")
        serve(app, host=host, port=port, threads=8)
    except ImportError:
        print("  server: flask dev (pip install waitress for production)")
        app.run(host=host, port=port, threaded=True)
