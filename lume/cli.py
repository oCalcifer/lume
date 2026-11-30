import argparse
import json
from pathlib import Path
import sys

from . import bootstrap, integrations, maintenance, manage, migration, retrieval, semantic
from .records import KINDS, STATES, aliases, key, repository, save, validate_references, view_topic
from .runtime import briefing, journal, review, run_hook
from .storage import LumeError, Storage, json_text


def parser():
    result = argparse.ArgumentParser(description="Lume, local memory for projects")
    result.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    commands = result.add_subparsers(dest="command", required=True)
    install = commands.add_parser("install")
    install.add_argument("--session-only", action="store_true",
                         help="writes only in memory/; hooks work only through the launcher (run), without "
                              "registering them in the project's .claude/, .codex/ and .agents/")
    install.add_argument("--clients", nargs="+", metavar="CLIENT",
                         help="clients to enable in this project: claude (Claude Code), codex (ChatGPT / Codex), "
                              "antigravity (Gemini in Antigravity) or all")
    install.add_argument("--language", metavar="LANGUAGE",
                         help="language the agent uses with the user and in memory records in this project, "
                              "the one the installation was requested in (e.g. English, Português (Brasil))")
    install.add_argument("--semantic", choices=("ask", "none", "embeddinggemma"), default="ask",
                         help="meaning search: ask once per machine (default), do not use, or "
                              "install EmbeddingGemma")
    install.add_argument("--import-from", type=Path, metavar="SOURCE",
                         help="archives a legacy memory file or folder from outside memory/")
    legacy = commands.add_parser("migration", help="checks and applies the migration of legacy memories")
    legacy_actions = legacy.add_subparsers(dest="action", required=True)
    legacy_actions.add_parser("status")
    apply_migration = legacy_actions.add_parser("apply")
    apply_migration.add_argument("id")
    apply_migration.add_argument("--file", type=Path, help="migration plan in JSON")
    meaning = commands.add_parser("semantic", help="meaning search, shared by the machine")
    meaning.add_argument("action", choices=("status", "install", "start", "stop", "reindex", "uninstall"))
    for name in ("status", "validate"):
        commands.add_parser(name)
    commands.add_parser("check-hooks", help="checks the trust of the Lume hooks in Codex")
    seed = commands.add_parser("bootstrap")
    seed.add_argument("action", choices=("status", "begin", "finish"))
    start = commands.add_parser("run")
    start.add_argument("client", choices=integrations.CLIENTS)
    start.add_argument("prompt", nargs="?")
    hook = commands.add_parser("hook")
    hook.add_argument("client", choices=integrations.CLIENTS)
    commands.add_parser("guard", help="PreToolUse hook for maintenance through Antigravity (internal use)")
    put = commands.add_parser("put")
    put.add_argument("section", choices=("topics", "tasks"))
    put.add_argument("--distinct", action="store_true")
    put.add_argument("--file", type=Path, help="reads the JSON from this file (UTF-8) instead of standard input")
    note = commands.add_parser("note", help="creates or updates a topic without building the JSON")
    note.add_argument("id")
    note.add_argument("--title")
    note.add_argument("--kind", choices=sorted(KINDS))
    note.add_argument("--body")
    note.add_argument("--state", choices=sorted(STATES))
    note.add_argument("--file", dest="files", action="append", default=[], metavar="PATH",
                      help="evidence that does not change after being recorded (repeatable)")
    note.add_argument("--append-only", action="append", default=[], metavar="PATH",
                      help="evidence that only grows, such as a changelog (repeatable)")
    note.add_argument("--source", action="append", default=[], help="external source without a file (repeatable)")
    note.add_argument("--distinct", action="store_true")
    note.add_argument("--task-topic", action="store_true", help="links the topic to the active task")
    note.add_argument("--superseded-by", metavar="ADDRESS", help="closes this topic pointing to its replacement")
    note.add_argument("--supersedes", action="append", default=[], metavar="ADDRESS",
                      help="closes the given topic pointing to this one (repeatable)")
    prog = commands.add_parser("progress", help="updates the milestone, next step and topics of the active task")
    prog.add_argument("--milestone")
    prog.add_argument("--next", dest="next_step")
    prog.add_argument("--topic", action="append", default=[], help="topic to link (repeatable)")
    prog.add_argument("--drop", action="append", default=[], help="topic to unlink (repeatable)")
    prog.add_argument("--attempt")
    prog.add_argument("--done", action="store_true", help="closes the task")
    prog.add_argument("--task")
    begin = commands.add_parser("start", help="opens and activates the task for a new phase")
    begin.add_argument("id")
    begin.add_argument("--title", required=True)
    begin.add_argument("--body", required=True)
    begin.add_argument("--next", dest="next_step", required=True)
    begin.add_argument("--topic", action="append", default=[])
    begin.add_argument("--close-current", action="store_true", help="closes the active task first")
    commands.add_parser("audit", help="points out what needs consolidation")
    keep = commands.add_parser("maintain", help="memory reorganization by a background agent")
    mode = keep.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true", help="saves a backup and starts the agent now")
    mode.add_argument("--status", action="store_true", help="state of the last maintenance")
    mode.add_argument("--restore", nargs="?", const="", metavar="BACKUP",
                      help="restores the latest backup (or the given one) of topics/ and tasks/")
    mode.add_argument("--enable-auto", action="store_true", help="turns on automatic triggering in this project")
    mode.add_argument("--disable-auto", action="store_true")
    mode.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    keep.add_argument("--wait", action="store_true", help="with --run, waits for the agent to finish")
    keep.add_argument("--client", choices=integrations.CLIENTS,
                      help="with --run, the agent client (default: configuration or the first available)")
    get = commands.add_parser("get")
    get.add_argument("section", choices=("topics", "tasks"))
    get.add_argument("id")
    search = commands.add_parser("search", help="relevance-ranked search, accent-insensitive")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--all", action="store_true", help="includes superseded and resolved topics")
    hist = commands.add_parser("history", help="previous versions and replacement chain of a topic")
    hist.add_argument("id")
    hist.add_argument("--at", help="ISO date: shows the version valid at that moment")
    resume = commands.add_parser("resume")
    resume.add_argument("--task")
    resume.add_argument("--full", action="store_true", help="includes the full text of the topics")
    active = commands.add_parser("activate")
    active.add_argument("task")
    pending = commands.add_parser("pending")
    pending.add_argument("--limit", type=int, default=10, choices=range(1, 81), metavar="1..80")
    ack = commands.add_parser("review")
    ack.add_argument("ids", nargs="*")
    ack.add_argument("--all", action="store_true", help="marks all pending events, after handling them")
    return result


def input_object(path=None):
    if path is not None:
        raw = path.read_bytes()
        if len(raw) > 2_000_000:
            raise LumeError("JSON input exceeds 2 MB.")
    else:
        raw = sys.stdin.buffer.read(2_000_001)
    if len(raw) > 2_000_000:
        raise LumeError("JSON input exceeds 2 MB.")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise LumeError("The input must be a JSON object.")
    return data


def semantic_on_install(choice):
    """Meaning search at Lume installation, decided only once per machine.

    Already installed: use it. Already declined on this machine: never ask again. Otherwise ask (in
    the terminal) or return the question for the agent to ask the user.
    """
    if semantic.installed():
        semantic.start()
        return {"enabled": True, "already_installed": True, **semantic.status()}
    if choice == "ask" and semantic.choice() == "none":
        return {"enabled": False, "installed": False, "choice": "none",
                "note": "Declined before on this machine; word search active. To install: semantic install."}
    model = semantic.MODEL
    question = (f"Meaning search (embeddings) is not installed on this machine. It is optional, free and local, "
                f"and lives in {semantic.home()} only once for all projects. Options: "
                f"none (do not use, word search only) or embeddinggemma ({model['description']}; "
                f"{model['size']}). Which one to install?")
    if choice == "ask" and sys.stdin is not None and sys.stdin.isatty():
        try:
            answer = input(question + " [none/embeddinggemma] ").strip().casefold()
            choice = "embeddinggemma" if answer in {"embeddinggemma", "gemma", "sim", "s", "yes", "y"} else "none"
        except (EOFError, OSError):
            pass  # terminal with nobody to answer: the question goes back to the agent to ask the user
    if choice == "embeddinggemma":
        return {"enabled": True, **semantic.install()}
    if choice == "none":
        semantic.remember_choice("none")
        return {"enabled": False, "installed": False, "choice": "none",
                "note": "Word search active. The decision applies to the next projects on this machine."}
    return {"enabled": False, "installed": False, "ask_user": question, "options": ["none", "embeddinggemma"],
            "then": "Run install --semantic with the answer (none or embeddinggemma)."}


CLIENT_QUESTION = (
    "Which models/clients do you want Lume to support in this project? "
    "Options (you can include one, several or all): "
    "claude (Claude Code), codex (ChatGPT / Codex), antigravity (Gemini in Antigravity) or all."
)
LANGUAGE_QUESTION = "Which language should the agent use with you and in the memory records of this project?"


def execute(storage, args):
    command = args.command
    if command == "install":
        clients = integrations.install(
            storage, project=not args.session_only, import_from=args.import_from, clients=args.clients,
            language=args.language,
        )
        selected = integrations.configured_clients(storage)
        language = integrations.configured_language(storage)
        interactive = not args.session_only and sys.stdin is not None and sys.stdin.isatty()
        if interactive and (selected is None or language is None):
            try:
                answer = ""
                if selected is None:
                    answer = input(CLIENT_QUESTION + " [claude/codex/antigravity/all] ").strip()
                spoken = None
                if language is None:
                    spoken = input(LANGUAGE_QUESTION + " [English] ").strip() or "English"
                if answer or spoken:
                    clients = integrations.install(storage, project=True, clients=[answer] if answer else None,
                                                   language=spoken)
                    selected = integrations.configured_clients(storage)
                    language = integrations.configured_language(storage)
            except (EOFError, OSError):
                pass  # terminal with nobody to answer: return the questions for the agent
        batches = migration.status(storage)
        semantic_state = semantic_on_install(args.semantic)
        missing = {}
        if not args.session_only and selected is None:
            missing["client_selection"] = {
                "ask_user": CLIENT_QUESTION,
                "options": ["claude", "codex", "antigravity", "all"],
                "labels": integrations.CLIENT_LABELS,
                "then": "Run install --clients with the chosen clients (e.g. claude antigravity, or all).",
            }
        if not args.session_only and language is None:
            missing["language_selection"] = {
                "ask_user": None,
                "then": ("Do not ask: run install --language with the language the user wrote the installation "
                         "request in (e.g. English or Português (Brasil)). From then on, communicate with the user "
                         "and write memory records in that language."),
            }
        if missing:
            return {
                "installed": False,
                "selected_clients": selected,
                "language": language,
                **missing,
                "clients": clients,
                "bootstrap": bootstrap.status(storage),
                "migration": batches,
                "semantic": semantic_state,
            }
        return {
            "installed": True,
            "selected_clients": selected,
            "language": language,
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
                    raise LumeError("Embedding server unavailable. Use semantic install or semantic status.")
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
        # Fail closed: any error reading the request becomes a denial.
        try:
            return maintenance.guard(storage, input_object())
        except (LumeError, OSError, ValueError):
            return {"decision": "deny", "reason": "Lume maintenance: unreadable tool request."}
    if command == "hook":
        return run_hook(storage, args.client, input_object())
    if command == "put":
        return save(storage, args.section, input_object(args.file), args.distinct)
    if command == "note":
        record = manage.note(storage, args.id, args.title, args.kind, args.body, args.files, args.append_only,
                             args.source, args.state, args.distinct, args.superseded_by, args.supersedes)
        if args.task_topic:
            manage.progress(storage, topics=[record["id"]])
        if record["state"] not in {"superseded", "resolved"} and (problems := manage.shape(record)):
            return {**record, "warnings": manage.shape_warnings(record["id"], problems)}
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
            raise LumeError("Give the IDs or use --all.")
        return {"reviewed": review(storage, args.ids, everything=args.all)}

    if command in {"get", "activate"}:
        section = args.section if command == "get" else "tasks"
        records = repository(storage, section)
        address = key(args.id if command == "get" else args.task)
        if section == "topics":
            address = aliases(records).get(address, address)
        if address not in records:
            raise LumeError(f"Record does not exist: {address}")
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
        raise LumeError("Give search terms.")
    ranked = retrieval.rank(storage, args.query, limit=args.limit, include_closed=args.all)
    from .runtime import summary

    matches = [{"section": "topics", **{k: row[k] for k in ("id", "title", "state", "score", "matched",
                                                               "similarity")},
                "summary": summary(row["body"])}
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
        # Some hooks (PreCompact) answer in plain text, not JSON. A hook with nothing to say prints
        # nothing: the client shows the hook output to the user, and a bare {} is only noise there.
        if args.command == "hook" and not result:
            return 0
        print(result if isinstance(result, str) else json_text(result), end="")
        return 0
    except (LumeError, OSError, RuntimeError, ValueError) as exc:
        print(f"Lume: {exc}", file=sys.stderr)
        return 1
