import argparse
import json
from pathlib import Path
import sys

from . import bootstrap, integrations, maintenance, manage, migration, retrieval, semantic
from .records import KINDS, STATES, aliases, key, repository, save, validate_references, view_topic
from .runtime import briefing, journal, review, run_hook
from .storage import LumeError, Storage, json_text


def parser():
    result = argparse.ArgumentParser(description="Lume, memória local para projetos")
    result.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    commands = result.add_subparsers(dest="command", required=True)
    install = commands.add_parser("install")
    install.add_argument("--session-only", action="store_true",
                         help="grava só em memory/; os hooks valem apenas pelo lançador (run), sem registro "
                              "em .claude/, .codex/ e .agents/ do projeto")
    install.add_argument("--clients", nargs="+", metavar="CLIENTE",
                         help="clientes a ativar neste projeto: claude (Claude Code), codex (ChatGPT / Codex), "
                              "antigravity (Gemini no Antigravity) ou all (todos)")
    install.add_argument("--semantic", choices=("ask", "none", "embeddinggemma"), default="ask",
                         help="busca por sentido: perguntar uma vez por máquina (padrão), não usar, ou "
                              "instalar o EmbeddingGemma")
    install.add_argument("--import-from", type=Path, metavar="ORIGEM",
                         help="arquiva um arquivo ou uma pasta de memória legada de fora de memory/")
    legacy = commands.add_parser("migration", help="confere e aplica a migração de memórias legadas")
    legacy_actions = legacy.add_subparsers(dest="action", required=True)
    legacy_actions.add_parser("status")
    apply_migration = legacy_actions.add_parser("apply")
    apply_migration.add_argument("id")
    apply_migration.add_argument("--file", type=Path, help="plano de migração em JSON")
    meaning = commands.add_parser("semantic", help="busca por sentido, compartilhada pela máquina")
    meaning.add_argument("action", choices=("status", "install", "start", "stop", "reindex", "uninstall"))
    for name in ("status", "validate"):
        commands.add_parser(name)
    commands.add_parser("check-hooks", help="consulta a confiança dos hooks do Lume no Codex")
    seed = commands.add_parser("bootstrap")
    seed.add_argument("action", choices=("status", "begin", "finish"))
    start = commands.add_parser("run")
    start.add_argument("client", choices=integrations.CLIENTS)
    start.add_argument("prompt", nargs="?")
    hook = commands.add_parser("hook")
    hook.add_argument("client", choices=integrations.CLIENTS)
    commands.add_parser("guard", help="hook PreToolUse da manutenção pelo Antigravity (uso interno)")
    put = commands.add_parser("put")
    put.add_argument("section", choices=("topics", "tasks"))
    put.add_argument("--distinct", action="store_true")
    put.add_argument("--file", type=Path, help="lê o JSON deste arquivo (UTF-8) em vez da entrada padrão")
    note = commands.add_parser("note", help="cria ou atualiza um assunto sem montar o JSON")
    note.add_argument("id")
    note.add_argument("--title")
    note.add_argument("--kind", choices=sorted(KINDS))
    note.add_argument("--body")
    note.add_argument("--state", choices=sorted(STATES))
    note.add_argument("--file", dest="files", action="append", default=[], metavar="CAMINHO",
                      help="evidência que não muda depois de gravada (repetível)")
    note.add_argument("--append-only", action="append", default=[], metavar="CAMINHO",
                      help="evidência que só cresce, como um registro de versões (repetível)")
    note.add_argument("--source", action="append", default=[], help="fonte externa sem arquivo (repetível)")
    note.add_argument("--distinct", action="store_true")
    note.add_argument("--task-topic", action="store_true", help="liga o assunto à tarefa ativa")
    note.add_argument("--superseded-by", metavar="ENDEREÇO", help="encerra este assunto apontando o substituto")
    note.add_argument("--supersedes", action="append", default=[], metavar="ENDEREÇO",
                      help="encerra o assunto indicado apontando para este (repetível)")
    prog = commands.add_parser("progress", help="atualiza marco, próximo passo e assuntos da tarefa ativa")
    prog.add_argument("--milestone")
    prog.add_argument("--next", dest="next_step")
    prog.add_argument("--topic", action="append", default=[], help="assunto a ligar (repetível)")
    prog.add_argument("--drop", action="append", default=[], help="assunto a desligar (repetível)")
    prog.add_argument("--attempt")
    prog.add_argument("--done", action="store_true", help="encerra a tarefa")
    prog.add_argument("--task")
    begin = commands.add_parser("start", help="abre e ativa a tarefa de uma nova fase")
    begin.add_argument("id")
    begin.add_argument("--title", required=True)
    begin.add_argument("--body", required=True)
    begin.add_argument("--next", dest="next_step", required=True)
    begin.add_argument("--topic", action="append", default=[])
    begin.add_argument("--close-current", action="store_true", help="encerra a tarefa ativa antes")
    commands.add_parser("audit", help="aponta o que precisa de consolidação")
    keep = commands.add_parser("maintain", help="reorganização da memória por um agente em segundo plano")
    mode = keep.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true", help="salva uma cópia e inicia o agente agora")
    mode.add_argument("--status", action="store_true", help="estado da última manutenção")
    mode.add_argument("--restore", nargs="?", const="", metavar="CÓPIA",
                      help="restaura a última cópia (ou a indicada) de topics/ e tasks/")
    mode.add_argument("--enable-auto", action="store_true", help="liga o disparo automático neste projeto")
    mode.add_argument("--disable-auto", action="store_true")
    mode.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    keep.add_argument("--wait", action="store_true", help="com --run, espera o agente terminar")
    keep.add_argument("--client", choices=integrations.CLIENTS,
                      help="com --run, cliente do agente (padrão: configuração ou o primeiro disponível)")
    get = commands.add_parser("get")
    get.add_argument("section", choices=("topics", "tasks"))
    get.add_argument("id")
    search = commands.add_parser("search", help="busca ordenada por relevância, sem acentos")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--all", action="store_true", help="inclui assuntos superseded e resolved")
    hist = commands.add_parser("history", help="versões anteriores e cadeia de substituição de um assunto")
    hist.add_argument("id")
    hist.add_argument("--at", help="data ISO: mostra a versão que valia nesse momento")
    resume = commands.add_parser("resume")
    resume.add_argument("--task")
    resume.add_argument("--full", action="store_true", help="inclui o texto completo dos assuntos")
    active = commands.add_parser("activate")
    active.add_argument("task")
    pending = commands.add_parser("pending")
    pending.add_argument("--limit", type=int, default=10, choices=range(1, 81), metavar="1..80")
    ack = commands.add_parser("review")
    ack.add_argument("ids", nargs="*")
    ack.add_argument("--all", action="store_true", help="marca todos os pendentes, depois de tratá-los")
    return result


def input_object(path=None):
    if path is not None:
        raw = path.read_bytes()
        if len(raw) > 2_000_000:
            raise LumeError("Entrada JSON supera 2 MB.")
    else:
        raw = sys.stdin.buffer.read(2_000_001)
    if len(raw) > 2_000_000:
        raise LumeError("Entrada JSON supera 2 MB.")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise LumeError("A entrada deve ser um objeto JSON.")
    return data


def semantic_on_install(choice):
    """Busca por sentido na instalação do Lume, decidida uma única vez por máquina.

    Já instalada: usa. Já recusada nesta máquina: não pergunta de novo. Senão pergunta (no
    terminal) ou devolve a pergunta para o agente fazer ao usuário.
    """
    if semantic.installed():
        semantic.start()
        return {"enabled": True, "already_installed": True, **semantic.status()}
    if choice == "ask" and semantic.choice() == "none":
        return {"enabled": False, "installed": False, "choice": "none",
                "note": "Recusada antes nesta máquina; busca por palavra ativa. Para instalar: semantic install."}
    model = semantic.MODEL
    question = (f"A busca por sentido (embeddings) não está instalada nesta máquina. É opcional, gratuita e local, "
                f"e fica em {semantic.home()} uma única vez para todos os projetos. Opções: "
                f"none (não usar, só busca por palavra) ou embeddinggemma ({model['description']}; "
                f"{model['size']}). Qual instalar?")
    if choice == "ask" and sys.stdin is not None and sys.stdin.isatty():
        try:
            answer = input(question + " [none/embeddinggemma] ").strip().casefold()
            choice = "embeddinggemma" if answer in {"embeddinggemma", "gemma", "sim", "s", "yes", "y"} else "none"
        except (EOFError, OSError):
            pass  # terminal sem quem responda: a pergunta volta para o agente fazer ao usuário
    if choice == "embeddinggemma":
        return {"enabled": True, **semantic.install()}
    if choice == "none":
        semantic.remember_choice("none")
        return {"enabled": False, "installed": False, "choice": "none",
                "note": "Busca por palavra ativa. A decisão vale para os próximos projetos desta máquina."}
    return {"enabled": False, "installed": False, "ask_user": question, "options": ["none", "embeddinggemma"],
            "then": "Execute install --semantic com a resposta (none ou embeddinggemma)."}


CLIENT_QUESTION = (
    "Para quais modelos/clientes você quer que o Lume tenha suporte neste projeto? "
    "Opções (pode incluir um, mais de um ou todos): "
    "claude (Claude Code), codex (ChatGPT / Codex), antigravity (Gemini no Antigravity) ou all (todos)."
)


def execute(storage, args):
    command = args.command
    if command == "install":
        clients = integrations.install(
            storage, project=not args.session_only, import_from=args.import_from, clients=args.clients,
        )
        selected = integrations.configured_clients(storage)
        if not args.session_only and selected is None and sys.stdin is not None and sys.stdin.isatty():
            try:
                answer = input(CLIENT_QUESTION + " [claude/codex/antigravity/all] ").strip()
                if answer:
                    clients = integrations.install(storage, project=True, clients=[answer])
                    selected = integrations.configured_clients(storage)
            except (EOFError, OSError):
                pass  # terminal sem quem responda: devolve a pergunta para o agente fazer ao usuário
        batches = migration.status(storage)
        semantic_state = semantic_on_install(args.semantic)
        if not args.session_only and selected is None:
            return {
                "installed": False,
                "selected_clients": None,
                "client_selection": {
                    "ask_user": CLIENT_QUESTION,
                    "options": ["claude", "codex", "antigravity", "all"],
                    "labels": integrations.CLIENT_LABELS,
                    "then": "Execute install --clients com os clientes escolhidos (ex.: claude antigravity ou all).",
                },
                "clients": clients,
                "bootstrap": bootstrap.status(storage),
                "migration": batches,
                "semantic": semantic_state,
            }
        return {
            "installed": True,
            "selected_clients": selected,
            "clients": clients,
            "bootstrap": bootstrap.status(storage),
            "migration": batches,
            "semantic": semantic_state,
            **({"pending": integrations.pending_actions(storage)} if not args.session_only else {}),
        }
    if command == "semantic":
        if args.action == "install":
            return semantic.install()
        if args.action == "uninstall":
            return semantic.uninstall()
        if args.action == "start":
            return {"ready": semantic.wait_ready(), **semantic.status()}
        if args.action == "stop":
            return semantic.stop()
        if args.action == "reindex":
            storage.require_initialized()
            marker = storage.path("runtime", "reindex.running")
            try:
                if not semantic.wait_ready():
                    raise LumeError("Servidor de embeddings indisponível. Use semantic install ou semantic status.")
                cache = semantic.refresh_cache(storage, repository(storage, "topics"), limit=100000, timeout=60.0)
            finally:
                marker.unlink(missing_ok=True)
            return {"indexed": len((cache or {}).get("items", {})), **semantic.status()}
        return semantic.status()
    if command == "check-hooks":
        return integrations.check_codex_hooks(storage)
    storage.require_initialized()
    if command == "migration":
        if args.action == "status":
            return {"migration": migration.status(storage)}
        return migration.apply(storage, args.id, input_object(args.file) if args.file else None)
    if command == "bootstrap":
        if args.action == "status":
            return {"bootstrap": bootstrap.status(storage)}
        return {"bootstrap": bootstrap.transition(storage, args.action)}
    if command == "status":
        return integrations.status(storage)
    if command == "guard":
        # Falha fechada: qualquer erro na leitura do pedido vira negação.
        try:
            return maintenance.guard(storage, input_object())
        except (LumeError, OSError, ValueError):
            return {"decision": "deny", "reason": "Manutenção do Lume: pedido de ferramenta ilegível."}
    if command == "hook":
        return run_hook(storage, args.client, input_object())
    if command == "put":
        return save(storage, args.section, input_object(args.file), args.distinct)
    if command == "note":
        record = manage.note(storage, args.id, args.title, args.kind, args.body, args.files, args.append_only,
                             args.source, args.state, args.distinct, args.superseded_by, args.supersedes)
        if args.task_topic:
            manage.progress(storage, topics=[record["id"]])
        return record
    if command == "progress":
        return manage.progress(storage, args.milestone, args.next_step, args.topic, args.drop, args.attempt,
                               args.done, args.task)
    if command == "start":
        return manage.start(storage, args.id, args.title, args.body, args.next_step, args.topic,
                            args.close_current)
    if command == "audit":
        return manage.audit(storage)
    if command == "history":
        return manage.history(storage, args.id, args.at)
    if command == "maintain":
        if args.run:
            return maintenance.launch(storage, manage.audit(storage)["reasons"], "manual", wait=args.wait,
                                      client=args.client)
        if args.worker:
            return maintenance.work(storage)
        if args.restore is not None:
            return maintenance.restore(storage, args.restore or None)
        if args.enable_auto or args.disable_auto:
            return {"maintenance": maintenance.set_auto(storage, args.enable_auto)}
        return {"settings": maintenance.settings(storage), "running": maintenance.running(storage),
                "last": maintenance.state(storage)}
    if command == "resume":
        return briefing(storage, args.task, full=args.full)
    if command == "pending":
        data = journal(storage)
        events = [entry for entry in data["events"] if not entry["reviewed"]]
        return {"events": events[:args.limit], "total": len(events), "omitted": data["omitted"]}
    if command == "review":
        if not args.ids and not args.all:
            raise LumeError("Informe os IDs ou use --all.")
        return {"reviewed": review(storage, args.ids, everything=args.all)}

    if command in {"get", "activate"}:
        section = args.section if command == "get" else "tasks"
        records = repository(storage, section)
        address = key(args.id if command == "get" else args.task)
        if section == "topics":
            address = aliases(records).get(address, address)
        if address not in records:
            raise LumeError(f"Registro inexistente: {address}")
        if command == "activate":
            with storage.lock():
                storage.write("runtime/active-task.json", json_text(address))
            return {"active": address}
        return view_topic(storage, records[address]) if section == "topics" else records[address]

    topics = repository(storage, "topics")
    tasks = repository(storage, "tasks")
    if command == "validate":
        validate_references(topics, tasks)
        return {"valid": True, "topics": len(topics), "tasks": len(tasks)}
    if not retrieval.terms(args.query):
        raise LumeError("Informe termos para a busca.")
    ranked = retrieval.rank(storage, args.query, limit=args.limit, include_closed=args.all)
    matches = [{"section": "topics", **{k: row[k] for k in ("id", "title", "state", "score", "matched",
                                                               "similarity")}}
               for row in ranked]
    wanted = retrieval.terms(args.query)
    for address, item in tasks.items():
        text = retrieval.fold(" ".join([address, item["title"], item["body"]]))
        hits = [word for word in wanted if word in text]
        if hits and (args.all or item["state"] != "done"):
            matches.append({"section": "tasks", "id": address, "title": item["title"], "state": item["state"],
                            "matched": hits})
    return {"matches": matches, "total": len(matches)}


def main(argv=None):
    args = parser().parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        storage = Storage(args.project)
        if args.command == "run":
            storage.require_initialized()
            return integrations.launch(storage, args.client, [args.prompt] if args.prompt is not None else [])
        result = execute(storage, args)
        # Alguns hooks (PreCompact) respondem em texto puro, não em JSON.
        print(result if isinstance(result, str) else json_text(result), end="")
        return 0
    except (LumeError, OSError, RuntimeError, ValueError) as exc:
        print(f"Lume: {exc}", file=sys.stderr)
        return 1
