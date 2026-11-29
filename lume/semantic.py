"""Meaning search (embeddings), optional and shared by the machine.

The package and the model live once in LUME_HOME (default ~/.lume), in a separate Python
environment; no project carries this dependency. The server (embed_server.py) keeps the model in
memory and is used by all projects. This module uses only the standard library: it talks to the
server over local HTTP, starts it when needed and keeps each project's vectors in a cache in
memory/runtime/, indexed by each record's revision. Without the installation, or while the server
loads, everything goes through word search.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

from .embed_server import MODEL_NAME
from .storage import LumeError, json_text

PACKAGE = "fastembed"
# Meaning search model: EmbeddingGemma 1 (Google, Gemma Terms of Use), full precision.
# On 50 questions about memories in Portuguese: right record in the top 3 for 45, 16 ms per question
# and 0.93 GB of RAM on the CPU.
MODEL = {
    "name": "embeddinggemma",
    "query_prefix": "task: search result | query: ",
    "document_prefix": "title: none | text: ",
    "size": "about 1.4 GB in total (package and model)",
    "description": "Google EmbeddingGemma, multilingual; about 16 ms per question",
    # EmbeddingGemma scale on the test memories: relevant 0.34–0.46; unrelated below 0.15.
    "thresholds": {"alone": 0.40, "strong": 0.42, "support": 0.30},
}
CACHE = "runtime/embeddings.json"
SERVER_SCRIPT = Path(__file__).with_name("embed_server.py")
STARTING_GRACE = 180       # seconds during which a pending start blocks another
BATCH = 4                  # small batches: queries get through between indexing batches
CHOICE = "choice.json"     # machine decision: none or embeddinggemma (never asks again)


def choice():
    try:
        value = json.loads((home() / CHOICE).read_text(encoding="utf-8")).get("choice")
    except (OSError, ValueError):
        return None
    return value if value in ("none", MODEL["name"]) else None


def remember_choice(value):
    home().mkdir(parents=True, exist_ok=True)
    (home() / CHOICE).write_text(json_text({"choice": value, "at": datetime.now(timezone.utc).isoformat()}),
                                 encoding="utf-8")


def thresholds():
    return dict(MODEL["thresholds"])


def home():
    return Path(os.environ.get("LUME_HOME") or Path.home() / ".lume")


def info():
    path = home() / "installed.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("model") == MODEL_NAME else None


def installed():
    data = info()
    try:
        return bool(data) and Path(data.get("python", "")).is_file()
    except OSError:
        return False


def venv_python():
    folder = home() / "venv"
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(command, **options):
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             **options)
    if process.returncode != 0:
        raise LumeError(f"Failure in {' '.join(map(str, command[:4]))}: {process.stderr.strip()[-800:]}")
    return process.stdout


def folder_size(path):
    try:
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0
    except OSError:
        return 0


def install():
    """Creates the separate environment, installs the package and downloads the model, once per machine.

    If there was another model (from an earlier Lume version), it is replaced and deleted from disk.
    """
    current = info()
    if current and Path(current.get("python", "")).is_file():
        if (current.get("query_prefix") != MODEL["query_prefix"]
                or current.get("document_prefix", "") != MODEL["document_prefix"]):
            stop()  # the prefixes changed: the server reloads with them
            current.update(query_prefix=MODEL["query_prefix"], document_prefix=MODEL["document_prefix"])
            (home() / "installed.json").write_text(json_text(current), encoding="utf-8")
        remember_choice(MODEL["name"])
        return {"installed": True, "already": True, **status()}
    root = home()
    root.mkdir(parents=True, exist_ok=True)
    stop()
    python = venv_python()
    if not python.is_file():
        run([sys.executable, "-m", "venv", str(root / "venv")])
    run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--quiet", "--upgrade", PACKAGE])
    env = {**os.environ, "LUME_HOME": str(root)}
    probe = json.loads(run([str(python), str(SERVER_SCRIPT), "--download"], env=env).strip().splitlines()[-1])
    # Model switch: only after the new one is downloaded do the others leave the disk.
    keep = probe.get("folder")
    if keep and (root / "models" / keep).is_dir():  # without knowing the new folder, delete nothing
        for folder in (root / "models").glob("models--*"):
            if folder.name != keep:
                shutil.rmtree(folder)
    version = run([str(python), "-c", f"import importlib.metadata as m; print(m.version('{PACKAGE}'))"]).strip()
    data = {"python": str(python), "model": probe["model"], "dimensions": probe["dimensions"],
            "query_prefix": MODEL["query_prefix"], "document_prefix": MODEL["document_prefix"],
            "package": f"{PACKAGE} {version}",
            "installed_at": datetime.now(timezone.utc).isoformat(), "idle_minutes": 30}
    (root / "installed.json").write_text(json_text(data), encoding="utf-8")
    remember_choice(MODEL["name"])
    return {"installed": True, "already": False, **status()}


def uninstall():
    """Removes the package and model from the machine and remembers that meaning search is not wanted."""
    stop()
    root = home()
    for name in ("venv", "models", "installed.json", "server.json", "server.starting"):
        target = root / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    remember_choice("none")
    return {"installed": False, "choice": "none"}


def server_state():
    try:
        return json.loads((home() / "server.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def request(state, path, payload=None, timeout=2.0):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{state['port']}{path}", data=data,
                                 headers={"X-Lume-Token": state["token"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def alive(timeout=0.3, *, any_model=False):
    state = server_state()
    if not state or (not any_model and state.get("model") != MODEL_NAME):
        return None
    try:
        health = request(state, "/health", timeout=timeout)
        return state if any_model or health.get("model") == MODEL_NAME else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def start():
    """Starts the server in the background, if installed and not started yet. Does not wait for it to load."""
    if not installed() or alive():
        return False
    try:
        marker = home() / "server.starting"
        if marker.exists() and time.time() - marker.stat().st_mtime < STARTING_GRACE:
            return False
        marker.write_text(str(time.time()), encoding="utf-8")
        # The server runs in the shared folder (holding no open project) and without a window.
        subprocess.Popen([hidden_python(info()["python"]), str(SERVER_SCRIPT), "--serve"], cwd=home(),
                         **background_flags(),
                         env={**os.environ, "LUME_HOME": str(home())}, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except OSError:
        return False


def hidden_python(python):
    """On Windows, the pythonw.exe next to it runs without opening a console window."""
    if os.name == "nt":
        windowless = Path(python).with_name("pythonw.exe")
        if windowless.is_file():
            return str(windowless)
    return str(python)


def background_flags():
    """Detached, invisible process: on Windows, no console; elsewhere, a new session."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def stop():
    state = alive(any_model=True)
    if state:
        try:
            request(state, "/shutdown", {}, timeout=2.0)
        except (OSError, ValueError, urllib.error.URLError):
            pass
        limit = time.monotonic() + 5.0
        while (home() / "server.json").exists() and time.monotonic() < limit:
            time.sleep(0.1)
        time.sleep(0.3)  # the process ends right after deleting server.json
    return {"stopped": bool(state)}


def wait_ready(seconds=60.0):
    if not installed():
        return False
    start()
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if alive(timeout=1.0):
            return True
        time.sleep(0.25)
    return False


def embed(texts, timeout=2.0, kind="passage"):
    """Normalized vectors, or None if the server is not ready (and starts it for next time).

    `kind="query"` marks a question: the server adds the prefix the model expects.
    """
    state = alive()
    if state is None:
        start()
        return None
    try:
        return request(state, "/embed", {"texts": texts, "kind": kind}, timeout=timeout)["vectors"]
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return None


def topic_text(item):
    return " ".join([item["title"], *item.get("aliases", []), item["body"]])[:2000]


def refresh_cache(storage, topics, limit=64, timeout=2.0):
    """Computes missing or changed vectors. Returns the cache, or None without a server."""
    data = info()
    if not data:
        return None
    cache = storage.read_json(CACHE, None) or {}
    if cache.get("model") != data["model"]:
        cache = {"model": data["model"], "items": {}}
    items = cache["items"]
    wanted = {a: t for a, t in topics.items() if t["state"] not in {"superseded", "resolved"}}
    stale = [a for a, t in wanted.items() if items.get(a, {}).get("revision") != t["revision"]]
    changed = False
    for start_at in range(0, min(len(stale), limit), BATCH):
        chunk = stale[start_at:start_at + BATCH]
        vectors = embed([topic_text(wanted[a]) for a in chunk], timeout=timeout * 3)
        if vectors is None:
            break
        for address, vector in zip(chunk, vectors):
            items[address] = {"revision": wanted[address]["revision"], "vector": vector}
        changed = True
    for address in [a for a in items if a not in wanted]:
        del items[address]
        changed = True
    if changed:
        storage.write(CACHE, json.dumps(cache, separators=(",", ":")) + "\n")
    return cache


def stale_count(storage, topics):
    data = info()
    cache = storage.read_json(CACHE, None) or {}
    if not data or cache.get("model") != data["model"]:
        return sum(1 for t in topics.values() if t["state"] not in {"superseded", "resolved"})
    items = cache.get("items", {})
    return sum(1 for a, t in topics.items()
               if t["state"] not in {"superseded", "resolved"} and items.get(a, {}).get("revision") != t["revision"])


def reindex_in_background(storage):
    """Updates the vectors of new or changed records in an invisible process, without delaying the request."""
    marker = storage.path("runtime", "reindex.running")
    if marker.exists() and time.time() - marker.stat().st_mtime < 900:
        return False
    marker.write_text(str(time.time()), encoding="utf-8")
    script = storage.project / "Lume" / "lume.py"
    subprocess.Popen([hidden_python(sys.executable), "-B", str(script), "--project", str(storage.project),
                      "semantic", "reindex"], cwd=storage.project,
                     env={**os.environ, "LUME_HOME": str(home())}, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **background_flags())
    return True


def similarities(storage, topics, query, timeout=2.0):
    """{address: cosine} of current topics with an up-to-date vector, or None without a server.

    Never computes record vectors here: missing ones are updated in the background and, until then,
    only show up through word search.
    """
    query_vector = embed([query[:2000]], timeout=timeout, kind="query")
    if query_vector is None:
        return None
    if stale_count(storage, topics):
        reindex_in_background(storage)
    cache = storage.read_json(CACHE, None) or {"items": {}}
    if cache.get("model") != (info() or {}).get("model"):
        cache = {"items": {}}
    vector = query_vector[0]
    result = {}
    for address, entry in cache["items"].items():
        topic = topics.get(address)
        if topic is None or topic["revision"] != entry["revision"]:
            continue
        result[address] = sum(a * b for a, b in zip(vector, entry["vector"]))
    return result


def status():
    data = info()
    state = alive()
    root = home()
    return {
        "home": str(root),
        "installed": installed(),
        "choice": choice(),
        "model": data and data.get("model"),
        "package": data and data.get("package"),
        "server_running": bool(state),
        "disk_mb": round(folder_size(root) / 1e6, 1),
    }
