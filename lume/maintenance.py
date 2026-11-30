"""Memory maintenance by a background agent.

The agent runs without interaction, with only read access to the project and the Lume commands,
and reorganizes the memory following the rules in PROTOCOL.md. Before each run Lume copies topics/
and tasks/ to runtime/backups/, and `maintain --restore` undoes the last reorganization.

Automatic triggering (at session start, when the audit asks for reorganization) stays off until
`maintain --enable-auto`. There is a minimum interval between automatic runs, and the maintenance
session itself never starts another one.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from .storage import LumeError, json_text

STATE = "runtime/maintenance.json"
BACKUPS = "runtime/backups"
KEEP_BACKUPS = 5
ENV_FLAG = "LUME_MAINTENANCE"           # marks the maintenance agent session
ENV_COMMAND = "LUME_AGENT_COMMAND"      # JSON with the agent command (tests and clients outside the PATH)
STALE_HOURS = 3                          # a run with no recorded end for longer is considered dead
# client: "session" uses the same client as the session that triggered it (claude, codex or antigravity);
# on a manual run, the first available. model: None uses the client default (MODELS).
DEFAULTS = {"auto": False, "client": "session", "model": None, "cooldown_hours": 24}
MODELS = {"claude": "opus", "codex": None, "antigravity": None}   # uses the model configured in the client

PROMPT = """You are the Lume memory maintenance agent for this project. Work without interaction and
without talking to the user. Reorganize the memory in memory/ following the "Management rules"
section of {protocol}. Read that file first.

Use only the command `{lume} ...` (for example `{lume} audit`) and reading the project files, which
are in {project}. Do not edit any other file. A copy of the memory was saved in {backup}; the user can
restore it. {language}

Steps:
1. Run `audit` and `resume --full` to see the state and the warnings.
2. For each topic in revalidation, read the evidence and update the topic with `note` (the hash is
   renewed), or mark it as superseded or resolved. Replace evidence from files that only grow with
   `--append-only`, and evidence from general logs with each case's result file.
3. Merge topics that answer the same question into a summary topic and mark the details as
   superseded, citing in the summary what was incorporated. Preserve the user's decisions,
   constraints, corrections and preferences: never delete them or summarize them to the point of
   losing content.
   Check the opening sentence of each current topic: it must state the conclusion (what one needs to
   know or do), not the context. `audit` only checks its length. Rewrite with `note` the openings that
   start with the date, the origin or the measurements, moving those details after the conclusion.
4. If the active task's goal no longer describes the current work, close the phase and open another
   with `start --close-current`, linking the topics that remain relevant. Link loose current topics to
   the task, or mark them as resolved or superseded.
5. When in doubt about a fact, keep the record and add the doubt to the text. Do not invent data.
6. Finish with `audit` and write, as the last message, a short report of what changed and what is
   still pending.

Reasons for this maintenance: {reasons}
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
        raise LumeError("No memory backup.")
    chosen = stamp or available[-1]
    if chosen not in available:
        raise LumeError(f"Backup does not exist: {chosen}. Available: {', '.join(available)}")
    if running(storage):
        raise LumeError("A maintenance is in progress. Wait for it to finish before restoring.")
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
            raise LumeError(f"Invalid maintenance client: {wanted}")
        return wanted
    for client in ("claude", "codex", "antigravity"):
        if os.environ.get(ENV_COMMAND) or find_client(client):
            return client
    raise LumeError("No client found (claude, codex or agy) on the PATH or in the standard locations.")


def lume_command(storage, client):
    """How the agent calls Lume. Codex and Antigravity get the explicit Python and project paths."""
    if client == "claude":
        return "python -B Lume/lume.py"
    script = storage.project / "Lume" / "lume.py"
    return f'"{sys.executable}" -B "{script}" --project "{storage.project}"'


def agent_command(storage, client, prompt):
    custom = os.environ.get(ENV_COMMAND)
    if custom:
        command = json.loads(custom)
        if not isinstance(command, list) or not all(isinstance(part, str) for part in command):
            raise LumeError(f"{ENV_COMMAND} must be a JSON list of strings.")
        return [*command, prompt]
    from .integrations import find_client

    executable = find_client(client)
    if executable is None:
        if client == "antigravity":
            raise LumeError(
                "Antigravity CLI (agy) not found for background maintenance. "
                "Install the agy CLI or run maintain --run --client claude (or --client codex)."
            )
        raise LumeError(f"Executable {client} not found on the PATH or in the VS Code extensions. "
                        f"Install the CLI or set {ENV_COMMAND}.")
    model = settings(storage)["model"] or MODELS[client]
    if client == "claude":
        # Read-only project access and Lume commands; everything else is denied without asking.
        return [
            executable, "-p", prompt, "--model", model, "--permission-mode", "dontAsk",
            "--allowedTools", "Bash(python -B Lume/lume.py:*)", "Read", "Grep", "Glob",
            "--disallowedTools", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch",
        ]
    if client == "antigravity":
        # Runs with memory/ as the workspace (cwd in work) and in accept-edits: only edits inside memory/
        # are approved on their own, and anything that needs approval is denied in -p mode. The guard
        # hook (GUARD_HOOKS) allows reading the project and the Lume commands and blocks the rest.
        command = [executable, "--mode=accept-edits", "--sandbox"]
        if model:
            command += ["--model", model]
        return [*command, "-p", prompt]
    # Codex: the only writable area of the sandbox is memory/; the project stays readable.
    command = [executable, "exec", "--sandbox", "workspace-write", "-C", str(storage.root),
               "--skip-git-repo-check", "--ephemeral", "--color", "never"]
    if model:
        command += ["-m", model]
    return [*command, prompt]


def launch(storage, reasons, trigger, wait=False, client=None, session_client=None):
    """Saves the backup and starts the agent. Returns the recorded state."""
    from .manage import audit

    if os.environ.get(ENV_FLAG):
        raise LumeError("The maintenance session cannot start another maintenance.")
    if running(storage):
        return {"started": False, "reason": "Maintenance already in progress.", **state(storage)}
    client = choose_client(storage, session_client, client)
    stamp = now().strftime("%Y%m%dT%H%M%SZ")
    saved = backup(storage, stamp)
    from .integrations import configured_language

    spoken = configured_language(storage)
    language = (f"Write the memory records in {spoken}." if spoken
                else "Write the memory records in the language the existing records use.")
    prompt = PROMPT.format(backup=saved.as_posix(), reasons="; ".join(reasons) or "explicit request",
                           language=language,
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
    # No window: the maintenance agent runs entirely in the background.
    subprocess.Popen(worker, cwd=storage.project, env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **background_flags())
    return record


def work(storage, command=None):
    """Runs the agent in the foreground and records the end. Called by the detached process."""
    from .manage import audit

    if command is None:
        command = json.loads(os.environ["LUME_WORKER_COMMAND"])
    record = state(storage)
    log = storage.project / record["log"]
    env = {**os.environ, ENV_FLAG: "1", "PYTHONUTF8": "1"}
    env.pop("LUME_WORKER_COMMAND", None)
    guarded = record.get("client") == "antigravity"
    try:
        if guarded:
            install_guard(storage)
        with log.open("w", encoding="utf-8") as stream:
            hide = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            # Antigravity: the workspace is memory/, the only folder it writes to without asking.
            code = subprocess.call(command, cwd=storage.root if guarded else storage.project, env=env,
                                   stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, **hide)
    except OSError as exc:
        code = -1
        log.write_text(f"Falha ao iniciar o agente: {exc}\n", encoding="utf-8")
    finally:
        if guarded:
            remove_guard(storage)
    record.update(finished=now().isoformat(), exit_code=code, after=audit(storage)["advice"])
    storage.write(STATE, json_text(record))
    return record


def maybe_auto(storage, session_client=None):
    """Starts automatic maintenance if it is on, needed and outside the minimum interval."""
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


# Guard for maintenance through Antigravity. agy has no per-run tool list like Claude (--allowedTools)
# nor a sandbox writable only in memory/ like Codex (-C), so Lume writes, only during the run, a
# PreToolUse hook in memory/.agents/hooks.json (memory/ is the agent's workspace). It allows reading the
# project and the Lume commands that only touch the memory, and blocks the rest: direct file edits,
# web, browser, subagents and other commands.
GUARD_HOOKS = (".agents", "hooks.json")
READ_TOOLS = {"view_file", "list_dir", "grep_search", "find_by_name"}
LUME_SUBCOMMANDS = {"get", "search", "history", "resume", "audit", "note", "progress", "start", "put",
                    "review", "pending", "validate", "status"}
PYTHON_NAMES = {"python", "python.exe", "python3", "python3.exe", "py", "py.exe"}
SHELL_OPERATORS = ("&", "|", ";", "<", ">", "`", "$(", "\n", "\r")


def guard_path(storage):
    return storage.root.joinpath(*GUARD_HOOKS)


def install_guard(storage):
    from .integrations import codex_command

    command = codex_command([sys.executable, "-B", str(storage.project / "Lume" / "lume.py"),
                             "--project", str(storage.project), "guard"])
    hooks = {"lume-guard": {"enabled": True, "PreToolUse": [
        {"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": 15}]}]}}
    target = guard_path(storage)
    target.parent.mkdir(exist_ok=True)
    target.write_text(json_text(hooks), encoding="utf-8")


def remove_guard(storage):
    target = guard_path(storage)
    target.unlink(missing_ok=True)
    try:
        target.parent.rmdir()
    except OSError:
        pass


def inside(path, folder):
    try:
        return path.resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return False


def as_path(storage, raw):
    path = Path(raw)
    return path if path.is_absolute() else storage.root / path


def lume_call(storage, line, cwd=None):
    """Accepts only `python [-B] <this project's Lume/lume.py> [--project P] SUBCOMMAND ...`, without chaining."""
    if not isinstance(line, str) or any(mark in line for mark in SHELL_OPERATORS):
        return False
    try:
        tokens = [token.strip("\"'") for token in shlex.split(line, posix=False)]
    except ValueError:
        return False
    if not tokens or Path(tokens[0]).name.casefold() not in PYTHON_NAMES:
        return False
    rest = tokens[1:]
    if rest[:1] == ["-B"]:
        rest = rest[1:]
    if not rest:
        return False
    base = as_path(storage, cwd) if isinstance(cwd, str) and cwd else storage.root
    script = Path(rest[0]) if Path(rest[0]).is_absolute() else base / rest[0]
    try:
        if script.resolve() != (storage.project / "Lume" / "lume.py").resolve():
            return False
    except OSError:
        return False
    rest = rest[1:]
    if rest[:1] == ["--project"]:
        if len(rest) < 2 or not inside(as_path(storage, rest[1]), storage.project) \
                or not inside(storage.project, as_path(storage, rest[1])):
            return False
        rest = rest[2:]
    return bool(rest) and rest[0] in LUME_SUBCOMMANDS


def guard(storage, payload):
    """PreToolUse hook decision during maintenance through Antigravity. When in doubt, deny."""
    deny = {"decision": "deny", "reason": "Lume maintenance: only project reads and Lume commands."}
    call = payload.get("toolCall") if isinstance(payload, dict) else None
    if not isinstance(call, dict):
        return deny
    name = call.get("name")
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    if name == "run_command":
        if lume_call(storage, args.get("CommandLine"), args.get("Cwd")):
            return {"decision": "auto_approve"}
        return deny
    if name in READ_TOOLS:
        paths = [value for key, value in args.items()
                 if isinstance(value, str) and value and any(part in key.casefold() for part in ("path", "dir", "file"))]
        if all(inside(as_path(storage, value), storage.project) for value in paths):
            return {"decision": "auto_approve"}
        return deny
    return deny
