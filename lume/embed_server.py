"""Servidor local de embeddings do Lume, compartilhado por todos os projetos da máquina.

Roda com o Python do ambiente separado em LUME_HOME (padrão ~/.lume), onde o pacote fastembed e o
modelo foram instalados uma única vez. Mantém o modelo carregado na memória e atende só em
127.0.0.1, com um token aleatório gravado em LUME_HOME/server.json. Encerra sozinho após o tempo
ocioso. Este arquivo não importa o restante do Lume: só a biblioteca padrão e o fastembed.

Uso interno:
    python embed_server.py --serve       inicia o servidor
    python embed_server.py --download    baixa o modelo e informa a dimensão (instalação)
"""

import argparse
import hashlib
import http.server
import json
import math
import os
from pathlib import Path
import secrets
import sys
import threading
import time


def home():
    return Path(os.environ.get("LUME_HOME") or Path.home() / ".lume")


def settings():
    path = home() / "installed.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    # Na instalação o installed.json ainda não existe: o modelo vem de LUME_EMBED_MODEL.
    model = os.environ.get("LUME_EMBED_MODEL") or data.get("model")
    if not model:
        raise RuntimeError("busca por sentido não instalada (falta installed.json)")
    return {"model": model, "idle_minutes": data.get("idle_minutes", 30),
            "query_prefix": data.get("query_prefix", ""), "document_prefix": data.get("document_prefix", "")}


class FakeModel:
    """Embeddings determinísticos por palavras, para testes sem o fastembed."""

    name = "fake-hash-64"

    def embed(self, texts):
        for text in texts:
            vector = [0.0] * 64
            for word in text.casefold().split():
                vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 64] += 1.0
            yield vector


def load_model(name):
    if os.environ.get("LUME_FAKE_EMBEDDINGS"):
        return FakeModel()
    from fastembed import TextEmbedding  # disponível só no ambiente separado

    return TextEmbedding(model_name=name, cache_dir=str(home() / "models"))


def unit(vector):
    values = [float(v) for v in vector]
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [round(v / norm, 6) for v in values]


def serve():
    config = settings()
    model = load_model(config["model"])
    token = secrets.token_hex(16)
    state = {"last": time.monotonic(), "lock": threading.Lock()}
    state_file = home() / "server.json"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):  # silencioso
            pass

        def reply(self, code, data):
            body = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            return secrets.compare_digest(self.headers.get("X-Lume-Token", ""), token)

        def do_GET(self):
            if not self.authorized():
                return self.reply(403, {"error": "token"})
            state["last"] = time.monotonic()
            self.reply(200, {"model": config["model"], "pid": os.getpid()})

        def do_POST(self):
            if not self.authorized():
                return self.reply(403, {"error": "token"})
            state["last"] = time.monotonic()
            if self.path == "/shutdown":
                self.reply(200, {"stopping": True})
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length > 4_000_000:
                return self.reply(413, {"error": "grande demais"})
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            texts = payload.get("texts", [])
            if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts) or len(texts) > 256:
                return self.reply(400, {"error": "texts"})
            texts = [t[:4000] for t in texts]
            # Cada modelo espera um formato próprio para a pergunta e para o texto guardado.
            prefix = config["query_prefix"] if payload.get("kind") == "query" else config["document_prefix"]
            if prefix:
                texts = [prefix + t for t in texts]
            with state["lock"]:
                vectors = [unit(v) for v in model.embed(texts)]
            self.reply(200, {"model": config["model"], "vectors": vectors})

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    temporary = state_file.with_suffix(".tmp")
    temporary.write_text(json.dumps({"port": server.server_address[1], "token": token, "pid": os.getpid(),
                                     "model": config["model"]}), encoding="utf-8")
    os.replace(temporary, state_file)
    (home() / "server.starting").unlink(missing_ok=True)

    def watchdog():
        idle = float(os.environ.get("LUME_EMBED_IDLE_SECONDS") or config["idle_minutes"] * 60)
        while True:
            time.sleep(min(30.0, max(0.2, idle / 4)))
            if time.monotonic() - state["last"] > idle:
                server.shutdown()
                return

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever()
    finally:
        try:
            current = json.loads(state_file.read_text(encoding="utf-8"))
            if current.get("pid") == os.getpid():
                state_file.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


def download():
    config = settings()
    model = load_model(config["model"])
    vector = next(iter(model.embed(["teste de instalação"])))
    folder = None
    if not os.environ.get("LUME_FAKE_EMBEDDINGS"):
        from fastembed import TextEmbedding

        found = [m for m in TextEmbedding.list_supported_models() if m["model"] == config["model"]]
        source = found[0].get("sources", {}).get("hf") if found else None
        folder = "models--" + source.replace("/", "--") if source else None
    print(json.dumps({"model": config["model"], "dimensions": len(list(vector)), "folder": folder}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--serve", action="store_true")
    group.add_argument("--download", action="store_true")
    args = parser.parse_args()
    home().mkdir(parents=True, exist_ok=True)
    try:
        serve() if args.serve else download()
    except Exception as exc:  # o cliente cai para a busca por palavra
        (home() / "server.starting").unlink(missing_ok=True)
        message = f"Falha no servidor de embeddings: {exc}\n"
        if sys.stderr is not None:  # pythonw.exe não tem console
            sys.stderr.write(message)
        (home() / "server.log").write_text(message, encoding="utf-8")
        sys.exit(1)
