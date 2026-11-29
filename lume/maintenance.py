"""Manutenção da memória por um agente em segundo plano.

O agente roda sem interação, só com leitura do projeto e com os comandos do Lume, e reorganiza
a memória seguindo as regras do PROTOCOL.md. Antes de cada execução o Lume copia topics/ e
tasks/ para runtime/backups/, e `maintain --restore` desfaz a última reorganização.

O disparo automático (no início de sessão, quando a auditoria pede reorganização) fica
desligado até `maintain --enable-auto`. Há um intervalo mínimo entre execuções automáticas e a
própria sessão de manutenção nunca dispara outra.
"""

from datetime import datetime, timedelta, timezone
import json
import os
import shutil
import subprocess
import sys

from .storage import LumeError, json_text

STATE = "runtime/maintenance.json"
BACKUPS = "runtime/backups"
KEEP_BACKUPS = 5
ENV_FLAG = "LUME_MAINTENANCE"           # marca a sessão do agente de manutenção
ENV_COMMAND = "LUME_AGENT_COMMAND"      # JSON com o comando do agente (testes e clientes fora do PATH)
STALE_HOURS = 3                          # execução sem fim registrado há mais tempo é considerada morta
# client: "session" usa o mesmo cliente da sessão que disparou (claude ou codex); na execução manual,
# o primeiro disponível. model: None usa o padrão do cliente (MODELS).
DEFAULTS = {"auto": False, "client": "session", "model": None, "cooldown_hours": 24}
MODELS = {"claude": "opus", "codex": None}   # codex: o modelo configurado pelo usuário no Codex

PROMPT = """Você é o agente de manutenção da memória do Lume deste projeto. Trabalhe sem interação e
sem conversar com o usuário. Reorganize a memória em memory/ seguindo a seção "Regras de gestão" de
{protocol}. Leia esse arquivo primeiro.

Use somente o comando `{lume} ...` (por exemplo `{lume} audit`) e a leitura de arquivos do projeto,
que fica em {project}. Não edite nenhum outro arquivo. Uma cópia da memória foi salva em {backup}; o
usuário pode restaurá-la.

Passos:
1. Rode `audit` e `resume --full` para ver o estado e os avisos.
2. Para cada assunto em revalidação, leia a evidência e atualize o assunto com `note` (o hash é
   renovado), ou marque-o como superseded ou resolved. Troque evidências de arquivos que só crescem
   por `--append-only` e evidências de registros gerais pelo arquivo de resultado de cada caso.
3. Junte assuntos que respondem à mesma pergunta num assunto-resumo e marque os detalhes como
   superseded, citando no resumo o que foi incorporado. Preserve decisões, restrições, correções e
   preferências do usuário: nunca as apague nem as resuma a ponto de perder o conteúdo.
4. Se o objetivo da tarefa ativa não descreve mais o trabalho atual, encerre a fase e abra outra com
   `start --close-current`, ligando os assuntos que continuam relevantes. Ligue à tarefa os assuntos
   vigentes que ficaram soltos, ou marque-os como resolved ou superseded.
5. Na dúvida sobre um fato, mantenha o registro e acrescente a dúvida no texto. Não invente dados.
6. Termine com `audit` e escreva, como última mensagem, um relatório curto do que mudou e do que
   ficou pendente.

Motivos desta manutenção: {reasons}
"""


def settings(storage):
    config = storage.read_json("config.json", {}) or {}
    return {**DEFAULTS, **(config.get("maintenance") or {})}


def set_auto(storage, enabled):
    with storage.lock():
        config = storage.read_json("config.json", {})
        config["maintenance"] = {**(config.get("maintenance") or {}), "auto": enabled}
        storage.write("config.json", json_text(config))
    return settings(storage)


def now():
    return datetime.now(timezone.utc)


def state(storage):
    return storage.read_json(STATE, {}) or {}


def running(storage):
    current = state(storage)
    if not current.get("started") or current.get("finished"):
        return False
    return now() - datetime.fromisoformat(current["started"]) < timedelta(hours=STALE_HOURS)


def backup(storage, stamp):
    target = storage.path(BACKUPS, stamp)
    target.mkdir(parents=True)
    for section in ("topics", "tasks"):
        source = storage.path(section)
        if source.is_dir():
            shutil.copytree(source, target / section)
    root = storage.path(BACKUPS)
    for old in sorted(p for p in root.iterdir() if p.is_dir())[:-KEEP_BACKUPS]:
        shutil.rmtree(old)
    return target


def restore(storage, stamp=None):
    root = storage.path(BACKUPS)
    available = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    if not available:
        raise LumeError("Nenhuma cópia de segurança da memória.")
    chosen = stamp or available[-1]
    if chosen not in available:
        raise LumeError(f"Cópia inexistente: {chosen}. Disponíveis: {', '.join(available)}")
    if running(storage):
        raise LumeError("Há uma manutenção em andamento. Espere terminar antes de restaurar.")
    source = storage.path(BACKUPS, chosen)
    with storage.lock():
        for section in ("topics", "tasks"):
            target = storage.path(section)
            if target.exists():
                shutil.rmtree(target)
            if (source / section).is_dir():
                shutil.copytree(source / section, target)
            else:
                target.mkdir()
    return {"restored": chosen}


def choose_client(storage, session_client=None, explicit=None):
    from .integrations import CLIENTS, find_client

    wanted = explicit or settings(storage)["client"]
    if wanted == "session":
        wanted = session_client
    if wanted is not None:
        if wanted not in CLIENTS:
            raise LumeError(f"Cliente de manutenção inválido: {wanted}")
        return wanted
    for client in ("claude", "codex"):
        if os.environ.get(ENV_COMMAND) or find_client(client):
            return client
    raise LumeError("Nenhum cliente encontrado (claude ou codex) no PATH nem nas extensões do VS Code.")


def lume_command(storage, client):
    """Como o agente chama o Lume. O Codex trabalha dentro de memory/, então o caminho é absoluto."""
    if client == "claude":
        return "python -B Lume/lume.py"
    script = storage.project / "Lume" / "lume.py"
    return f'"{sys.executable}" -B "{script}" --project "{storage.project}"'


def agent_command(storage, client, prompt):
    custom = os.environ.get(ENV_COMMAND)
    if custom:
        command = json.loads(custom)
        if not isinstance(command, list) or not all(isinstance(part, str) for part in command):
            raise LumeError(f"{ENV_COMMAND} deve ser uma lista JSON de textos.")
        return [*command, prompt]
    from .integrations import find_client

    executable = find_client(client)
    if executable is None:
        raise LumeError(f"Executável {client} não encontrado no PATH nem nas extensões do VS Code. "
                        f"Instale a CLI ou defina {ENV_COMMAND}.")
    model = settings(storage)["model"] or MODELS[client]
    if client == "claude":
        # Só leitura do projeto e comandos do Lume; o resto é negado sem perguntar.
        return [
            executable, "-p", prompt, "--model", model, "--permission-mode", "dontAsk",
            "--allowedTools", "Bash(python -B Lume/lume.py:*)", "Read", "Grep", "Glob",
            "--disallowedTools", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch",
        ]
    # Codex: a área gravável do sandbox é só memory/; o projeto continua legível.
    command = [executable, "exec", "--sandbox", "workspace-write", "-C", str(storage.root),
               "--skip-git-repo-check", "--ephemeral", "--color", "never"]
    if model:
        command += ["-m", model]
    return [*command, prompt]


def launch(storage, reasons, trigger, wait=False, client=None, session_client=None):
    """Salva a cópia de segurança e inicia o agente. Retorna o estado registrado."""
    from .manage import audit

    if os.environ.get(ENV_FLAG):
        raise LumeError("A sessão de manutenção não pode iniciar outra manutenção.")
    if running(storage):
        return {"started": False, "reason": "Manutenção já em andamento.", **state(storage)}
    client = choose_client(storage, session_client, client)
    stamp = now().strftime("%Y%m%dT%H%M%SZ")
    saved = backup(storage, stamp)
    prompt = PROMPT.format(backup=saved.as_posix(), reasons="; ".join(reasons) or "pedido explícito",
                           lume=lume_command(storage, client), project=storage.project.as_posix(),
                           protocol=(storage.project / "Lume" / "PROTOCOL.md").as_posix())
    command = agent_command(storage, client, prompt)
    log = storage.path("runtime", f"maintenance-{stamp}.log")
    record = {"started": now().isoformat(), "finished": None, "trigger": trigger, "client": client,
              "backup": stamp,
              "log": log.relative_to(storage.project).as_posix(), "reasons": reasons,
              "before": audit(storage)["advice"]}
    storage.write(STATE, json_text(record))
    worker = [sys.executable, "-B", str(storage.project / "Lume" / "lume.py"),
              "--project", str(storage.project), "maintain", "--worker"]
    if wait or os.environ.get("LUME_MAINTENANCE_SYNC"):
        work(storage, command)
        return state(storage)
    from .semantic import background_flags, hidden_python

    worker[0] = hidden_python(worker[0])
    env = {**os.environ, "LUME_WORKER_COMMAND": json.dumps(command), "PYTHONUTF8": "1"}
    # Sem janela: o agente de manutenção roda inteiramente em segundo plano.
    subprocess.Popen(worker, cwd=storage.project, env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **background_flags())
    return record


def work(storage, command=None):
    """Executa o agente em primeiro plano e registra o fim. Chamado pelo processo destacado."""
    from .manage import audit

    if command is None:
        command = json.loads(os.environ["LUME_WORKER_COMMAND"])
    record = state(storage)
    log = storage.project / record["log"]
    env = {**os.environ, ENV_FLAG: "1", "PYTHONUTF8": "1"}
    env.pop("LUME_WORKER_COMMAND", None)
    try:
        with log.open("w", encoding="utf-8") as stream:
            hide = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            code = subprocess.call(command, cwd=storage.project, env=env, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT, **hide)
    except OSError as exc:
        code = -1
        log.write_text(f"Falha ao iniciar o agente: {exc}\n", encoding="utf-8")
    record.update(finished=now().isoformat(), exit_code=code, after=audit(storage)["advice"])
    storage.write(STATE, json_text(record))
    return record


def maybe_auto(storage, session_client=None):
    """Dispara a manutenção automática se ligada, necessária e fora do intervalo mínimo."""
    from .manage import audit

    if os.environ.get(ENV_FLAG):
        return None
    config = settings(storage)
    if not config["auto"] or running(storage):
        return None
    last = state(storage).get("finished")
    if last and now() - datetime.fromisoformat(last) < timedelta(hours=config["cooldown_hours"]):
        return None
    report = audit(storage)
    if not report["reorganize"]:
        return None
    try:
        return launch(storage, report["reasons"], "auto", session_client=session_client)
    except LumeError as exc:
        return {"started": False, "reason": str(exc)}
