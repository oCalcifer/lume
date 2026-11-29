"""Busca por sentido (embeddings), opcional e compartilhada pela máquina.

O pacote e o modelo ficam uma única vez em LUME_HOME (padrão ~/.lume), num ambiente Python
separado; nenhum projeto carrega essa dependência. O servidor (embed_server.py) mantém o modelo na
memória e é usado por todos os projetos. Este módulo usa só a biblioteca padrão: fala com o
servidor por HTTP local, inicia-o quando necessário e guarda os vetores de cada projeto num cache
em memory/runtime/, indexado pela revisão de cada registro. Sem a instalação, ou enquanto o servidor
carrega, tudo segue pela busca por palavra.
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

from .storage import LumeError, json_text

PACKAGE = "fastembed"
# Perfis oferecidos na instalação. Os limites de similaridade dependem da escala de cada modelo.
PRESETS = {
    "small": {
        "model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "query_prefix": "",
        "size": "uns 450 MB no total (pacote e modelo)",
        "description": "pequeno e rápido, multilíngue; lê só o começo de cada registro",
        "thresholds": {"alone": 0.45, "strong": 0.55, "support": 0.30},
    },
    "large": {
        # EmbeddingGemma 1 (Google, Termos de Uso do Gemma), precisão completa. Em 50 perguntas sobre
        # memórias em português: registro certo no top 3 em 45, 16 ms por pergunta, 0,93 GB de RAM.
        "model": "google/embeddinggemma-300m",
        "query_prefix": "task: search result | query: ",
        "document_prefix": "title: none | text: ",
        "size": "uns 1,4 GB no total (pacote e modelo)",
        "description": "EmbeddingGemma do Google, multilíngue e bem mais preciso; uns 20 ms por pergunta",
        # Escala do EmbeddingGemma nas memórias de teste: relevantes 0,34–0,46; sem relação abaixo de 0,15.
        "thresholds": {"alone": 0.40, "strong": 0.42, "support": 0.30},
    },
}
DEFAULT_SIZE = "large"
CACHE = "runtime/embeddings.json"
SERVER_SCRIPT = Path(__file__).with_name("embed_server.py")
STARTING_GRACE = 180       # segundos em que um início pendente bloqueia outro
BATCH = 4                  # lotes pequenos: as perguntas passam entre um lote e outro de indexação
CHOICE = "choice.json"     # decisão da máquina: none, small ou large (não pergunta de novo)


def choice():
    try:
        return json.loads((home() / CHOICE).read_text(encoding="utf-8")).get("choice")
    except (OSError, ValueError):
        return None


def remember_choice(value):
    home().mkdir(parents=True, exist_ok=True)
    (home() / CHOICE).write_text(json_text({"choice": value, "at": datetime.now(timezone.utc).isoformat()}),
                                 encoding="utf-8")


def thresholds():
    data = info() or {}
    preset = PRESETS.get(data.get("size"), {})
    return {**PRESETS["small"]["thresholds"], **preset.get("thresholds", {})}


def home():
    return Path(os.environ.get("LUME_HOME") or Path.home() / ".lume")


def info():
    path = home() / "installed.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


def installed():
    data = info()
    return bool(data) and Path(data.get("python", "")).is_file()


def venv_python():
    folder = home() / "venv"
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(command, **options):
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             **options)
    if process.returncode != 0:
        raise LumeError(f"Falha em {' '.join(map(str, command[:4]))}: {process.stderr.strip()[-800:]}")
    return process.stdout


def folder_size(path):
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0


def install(size=DEFAULT_SIZE):
    """Cria o ambiente separado, instala o pacote e baixa o modelo do perfil, uma vez por máquina.

    Se outro perfil já estiver instalado, troca: apaga o modelo antigo para não ocupar espaço.
    """
    if size not in PRESETS:
        raise LumeError(f"Perfil inválido: {size}. Use: {', '.join(PRESETS)}")
    preset = PRESETS[size]
    current = info()
    if installed() and current.get("model") == preset["model"]:
        document_prefix = preset.get("document_prefix", "")
        if (current.get("query_prefix") != preset["query_prefix"] or current.get("size") != size
                or current.get("document_prefix", "") != document_prefix):
            stop()  # ajustes do perfil mudaram: o servidor recarrega com eles
            current.update(size=size, query_prefix=preset["query_prefix"], document_prefix=document_prefix)
            (home() / "installed.json").write_text(json_text(current), encoding="utf-8")
        remember_choice(size)
        return {"installed": True, "already": True, **status()}
    root = home()
    root.mkdir(parents=True, exist_ok=True)
    stop()
    python = venv_python()
    if not python.is_file():
        run([sys.executable, "-m", "venv", str(root / "venv")])
    run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--quiet", "--upgrade", PACKAGE])
    env = {**os.environ, "LUME_HOME": str(root), "LUME_EMBED_MODEL": preset["model"]}
    probe = json.loads(run([str(python), str(SERVER_SCRIPT), "--download"], env=env).strip().splitlines()[-1])
    # Troca de perfil: só depois de o novo modelo estar baixado, os outros saem do disco.
    keep = probe.get("folder")
    if keep and (root / "models" / keep).is_dir():  # sem saber qual é a pasta nova, não apaga nada
        for folder in (root / "models").glob("models--*"):
            if folder.name != keep:
                shutil.rmtree(folder)
    version = run([str(python), "-c", f"import importlib.metadata as m; print(m.version('{PACKAGE}'))"]).strip()
    data = {"python": str(python), "size": size, "model": probe["model"], "dimensions": probe["dimensions"],
            "query_prefix": preset["query_prefix"], "document_prefix": preset.get("document_prefix", ""),
            "package": f"{PACKAGE} {version}",
            "installed_at": datetime.now(timezone.utc).isoformat(), "idle_minutes": 30}
    (root / "installed.json").write_text(json_text(data), encoding="utf-8")
    remember_choice(size)
    return {"installed": True, "already": False, **status()}


def uninstall():
    """Remove pacote e modelo da máquina e lembra que a busca por sentido não é desejada."""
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


def alive(timeout=0.3):
    state = server_state()
    if not state:
        return None
    try:
        request(state, "/health", timeout=timeout)
        return state
    except (OSError, ValueError, urllib.error.URLError):
        return None


def start():
    """Inicia o servidor em segundo plano, se instalado e ainda não iniciado. Não espera carregar."""
    if not installed() or alive():
        return False
    marker = home() / "server.starting"
    if marker.exists() and time.time() - marker.stat().st_mtime < STARTING_GRACE:
        return False
    marker.write_text(str(time.time()), encoding="utf-8")
    # O servidor roda na pasta compartilhada (não prende nenhum projeto aberto) e sem janela.
    subprocess.Popen([hidden_python(info()["python"]), str(SERVER_SCRIPT), "--serve"], cwd=home(),
                     **background_flags(),
                     env={**os.environ, "LUME_HOME": str(home())}, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return True


def hidden_python(python):
    """No Windows, o pythonw.exe ao lado roda sem abrir janela de console."""
    if os.name == "nt":
        windowless = Path(python).with_name("pythonw.exe")
        if windowless.is_file():
            return str(windowless)
    return str(python)


def background_flags():
    """Processo destacado e invisível: no Windows, sem console; nos demais, nova sessão."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def stop():
    state = alive()
    if state:
        try:
            request(state, "/shutdown", {}, timeout=2.0)
        except (OSError, ValueError, urllib.error.URLError):
            pass
        limit = time.monotonic() + 5.0
        while (home() / "server.json").exists() and time.monotonic() < limit:
            time.sleep(0.1)
        time.sleep(0.3)  # o processo termina logo depois de apagar o server.json
    return {"stopped": bool(state)}


def wait_ready(seconds=60.0):
    start()
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if alive(timeout=1.0):
            return True
        time.sleep(0.25)
    return False


def embed(texts, timeout=2.0, kind="passage"):
    """Vetores normalizados, ou None se o servidor não está pronto (e o inicia para a próxima vez).

    `kind="query"` marca uma pergunta: o servidor acrescenta o prefixo que o modelo espera.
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
    """Calcula os vetores que faltam ou mudaram. Devolve o cache, ou None sem servidor."""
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
    """Atualiza os vetores dos registros novos ou alterados num processo invisível, sem atrasar o pedido."""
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
    """{endereço: cosseno} dos assuntos vigentes com vetor atualizado, ou None sem servidor.

    Nunca calcula vetores de registros aqui: os que faltam são atualizados em segundo plano e, até
    lá, só aparecem pela busca por palavra.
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
        "size": data and data.get("size"),
        "model": data and data.get("model"),
        "package": data and data.get("package"),
        "server_running": bool(state),
        "disk_mb": round(folder_size(root) / 1e6, 1),
    }
