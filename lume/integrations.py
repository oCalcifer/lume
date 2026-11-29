import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tomllib

from .runtime import CODEX_COMPACT_PROMPT, EVENTS, journal
from .storage import LumeError, atomic_write, json_text


CLIENTS = ("codex", "claude")
CODEX_PROJECT_RECORD = "runtime/codex-project.json"
# Bloco que o Lume mantém no topo de .codex/config.toml (chaves da raiz precisam vir antes das tabelas).
CODEX_BLOCK_BEGIN = "# >>> Lume: texto do resumo da compactação (gerado por install)"
CODEX_BLOCK_END = "# <<< Lume"
CODEX_PROMPT_KEYS = ("compact_prompt", "experimental_compact_prompt_file")
# Executáveis que as extensões do VS Code trazem quando a CLI não está no PATH.
BUNDLED = {
    "claude": ("anthropic.claude-code-*", "resources/native-binary/claude*"),
    "codex": ("openai.chatgpt-*", "bin/*/codex*"),
}


def find_client(client):
    """Caminho do executável do cliente: PATH primeiro, depois a extensão do VS Code mais recente."""
    found = shutil.which(client)
    if found is not None:
        return found
    pattern, inside = BUNDLED[client]
    names = {client, client + ".exe"}
    for root in (Path.home() / ".vscode" / "extensions", Path.home() / ".vscode-insiders" / "extensions"):
        if not root.is_dir():
            continue
        for extension in sorted(root.glob(pattern), reverse=True):
            for candidate in sorted(extension.glob(inside)):
                if candidate.name in names and candidate.is_file():
                    return str(candidate)
    return None


def cli_args(storage, client):
    script = storage.project / "Lume" / "lume.py"
    if not script.is_file():
        raise LumeError("Coloque Lume/ na raiz do projeto antes de gerar a integração.")
    return [sys.executable, "-B", str(script), "--project", str(storage.project), "hook", client]


def codex_command(arguments):
    if os.name != "nt":
        return shlex.join(arguments)
    # EncodedCommand preserves spaces and metacharacters under PowerShell and cmd.
    literals = " ".join("'" + value.replace("'", "''") + "'" for value in arguments)
    script = "[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); & " + literals + "; exit $LASTEXITCODE"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + encoded


def claude_command(arguments):
    if os.name != "nt":
        return shlex.join(arguments)
    # No Windows o Claude Code roda o hook pelo Git Bash ou pelo cmd: aspas duplas e barras normais
    # funcionam nos dois.
    return " ".join('"' + value.replace("\\", "/") + '"' if " " in value or "\\" in value or "/" in value
                    else value for value in arguments)


def hook_config(storage, client):
    arguments = cli_args(storage, client)
    if client == "claude":
        handler = {"type": "command", "command": claude_command(arguments), "timeout": 15}
    else:
        handler = {"type": "command", "command": codex_command(arguments), "timeout": 15}
    return {
        event: [{
            **({"matcher": "Bash" if client == "claude" else "^Bash$"} if event == "PostToolUse" else {}),
            "hooks": [handler],
        }]
        for event in EVENTS
    }


def codex_project_path(storage, filename="hooks.json"):
    return project_path(storage, ".codex", filename)


def claude_project_path(storage):
    return project_path(storage, ".claude", "settings.local.json")


def project_path(storage, folder_name, filename):
    folder = storage.project / folder_name
    target = folder / filename
    for path, expected in ((folder, stat.S_ISDIR), (target, stat.S_ISREG)):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        if reparse or not expected(info.st_mode) or (path == target and info.st_nlink > 1):
            raise LumeError(f"Caminho inseguro na configuração do cliente no projeto: {path}")
    return target


def read_codex_project(target):
    try:
        config = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(config, dict) or not isinstance(config.get("hooks", {}), dict):
        raise LumeError(f"Configuração inválida em {target}")
    return config


def install_codex_project(storage, hooks):
    target = codex_project_path(storage)
    original = read_codex_project(target)
    config = deepcopy(original)
    groups_by_event = config.setdefault("hooks", {})
    previous = storage.read_json(CODEX_PROJECT_RECORD, {})
    if not isinstance(previous, dict):
        raise LumeError("Registro dos hooks do projeto inválido em memory/runtime/.")
    owned = {}
    for event, (group,) in hooks.items():
        groups = groups_by_event.setdefault(event, [])
        if not isinstance(groups, list):
            raise LumeError(f"Lista de hooks inválida para {event} em {target}")
        old = previous.get(event)
        if old in groups and old != group:
            groups.remove(old)
        if group not in groups:
            groups.append(group)
            owned[event] = group
        elif old == group:
            owned[event] = group
    if config != original:
        def check_target():
            if read_codex_project(codex_project_path(storage)) != original:
                raise LumeError(f"Os hooks do projeto mudaram durante a instalação: {target}")

        target.parent.mkdir(exist_ok=True)
        atomic_write(target, json_text(config), check_target)
    if owned != previous:
        storage.write(CODEX_PROJECT_RECORD, json_text(owned))


def lume_group(group):
    """Grupo de hooks que chama o Lume (inclusive versões antigas, de outro Python ou caminho)."""
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return isinstance(hooks, list) and bool(hooks) and all(
        isinstance(h, dict) and "lume.py" in str(h.get("command", "")) and "hook claude" in str(h.get("command", ""))
        for h in hooks)


def install_claude_project(storage, hooks):
    target = claude_project_path(storage)
    original = read_codex_project(target)
    config = deepcopy(original)
    groups_by_event = config.setdefault("hooks", {})
    for event, groups in hooks.items():
        current = groups_by_event.setdefault(event, [])
        if not isinstance(current, list):
            raise LumeError(f"Lista de hooks inválida para {event} em {target}")
        current[:] = [group for group in current if not lume_group(group)] + groups
    if config == original:
        return

    def check_target():
        if read_codex_project(claude_project_path(storage)) != original:
            raise LumeError(f"A configuração do projeto mudou durante a instalação: {target}")

    target.parent.mkdir(exist_ok=True)
    atomic_write(target, json_text(config), check_target)


def claude_project_registered(storage, hooks):
    try:
        configured = read_codex_project(claude_project_path(storage)).get("hooks", {})
    except (LumeError, OSError, ValueError):
        return False
    return all(isinstance(configured.get(event), list)
               and [g for g in configured[event] if lume_group(g)] == groups
               for event, groups in hooks.items())


def compact_block():
    # JSON gera uma string básica válida em TOML, com as quebras de linha escapadas.
    line = "compact_prompt = " + json.dumps(CODEX_COMPACT_PROMPT, ensure_ascii=False)
    return f"{CODEX_BLOCK_BEGIN}\n{line}\n{CODEX_BLOCK_END}\n"


def without_block(text):
    start = text.find("# >>> Lume")
    if start < 0:
        return text
    end = text.find(CODEX_BLOCK_END, start)
    if end < 0:
        raise LumeError("Bloco do Lume incompleto em .codex/config.toml; remova-o e reinstale.")
    end += len(CODEX_BLOCK_END)
    return text[:start] + text[end:].lstrip("\r\n")


def read_toml(target):
    try:
        text = target.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return "", {}
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise LumeError(f"Configuração inválida em {target}: {exc}") from exc


def codex_compact_state(storage):
    """lume: o projeto usa o texto do Lume; other: o usuário definiu o próprio; absent: nenhum."""
    try:
        _, config = read_toml(codex_project_path(storage, "config.toml"))
    except (LumeError, OSError):
        return "absent"
    if config.get("compact_prompt") == CODEX_COMPACT_PROMPT:
        return "lume"
    return "other" if any(key in config for key in CODEX_PROMPT_KEYS) else "absent"


def install_codex_compact(storage):
    target = codex_project_path(storage, "config.toml")
    original, _ = read_toml(target)
    rest = without_block(original)
    if any(key in tomllib.loads(rest) for key in CODEX_PROMPT_KEYS):
        return  # texto de resumo próprio do usuário: o Lume não sobrescreve
    content = compact_block() + ("\n" + rest.lstrip("\r\n") if rest.strip() else "")
    if content == original:
        return

    def check_target():
        if read_toml(codex_project_path(storage, "config.toml"))[0] != original:
            raise LumeError(f"A configuração do projeto mudou durante a instalação: {target}")

    target.parent.mkdir(exist_ok=True)
    atomic_write(target, content, check_target)


def user_compact_prompt():
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        _, config = read_toml(home / "config.toml")
    except (LumeError, OSError):
        return False
    return any(key in config for key in CODEX_PROMPT_KEYS)


def codex_project_registered(storage, hooks):
    try:
        configured = read_codex_project(codex_project_path(storage)).get("hooks", {})
        return all(isinstance(configured.get(event), list) and group in configured[event]
                   for event, (group,) in hooks.items())
    except (LumeError, OSError, ValueError):
        return False


def install(storage, project=True):
    """Prepara memory/ e, por padrão, registra os hooks onde cada cliente os lê sozinho ao abrir o
    projeto: .claude/settings.local.json (Claude Code) e .codex/ (Codex). Com project=False, grava só
    em memory/ e os hooks valem apenas pelo lançador (run)."""
    configurations = {client: hook_config(storage, client) for client in CLIENTS}
    with storage.lock():
        if storage.path("config.json").exists():
            storage.require_initialized()
        for directory in ("topics", "tasks", "runtime"):
            storage.path(directory).mkdir(exist_ok=True)
        ignored = {
            ".gitignore": "/runtime/\n/.lume.lock\n**/.lume-*\n",
            "runtime/.gitignore": "*\n!.gitignore\n",
        }
        for filename, content in ignored.items():
            if not storage.path(filename).exists():
                storage.write(filename, content)
        for client, hooks in configurations.items():
            storage.write(f"runtime/{client}.json", json_text({"hooks": hooks}))
        if not storage.path("config.json").exists():
            storage.write("config.json", json_text({"schema": 1}))
        if project:
            install_claude_project(storage, configurations["claude"])
            install_codex_project(storage, configurations["codex"])
            install_codex_compact(storage)
    return status(storage)


def status(storage):
    data = journal(storage)
    clients = {
        client: {
            "available": find_client(client) is not None,
            "executable": find_client(client),
            "configuration_generated": storage.path(f"runtime/{client}.json").is_file(),
            "last_hook_observed": data["clients"].get(client),
        }
        for client in CLIENTS
    }
    clients["claude"]["project_hooks_registered"] = claude_project_registered(storage, hook_config(storage, "claude"))
    clients["codex"]["project_hooks_registered"] = codex_project_registered(storage, hook_config(storage, "codex"))
    clients["codex"]["project_compact_prompt"] = codex_compact_state(storage)
    return clients


def toml_group(groups):
    group = groups[0]
    handler = group["hooks"][0]
    fields = [
        'type="command"',
        "command=" + json.dumps(handler["command"], ensure_ascii=False),
        f'timeout={handler["timeout"]}',
    ]
    matcher = ("matcher=" + json.dumps(group["matcher"]) + ",") if "matcher" in group else ""
    return "[{" + matcher + "hooks=[{" + ",".join(fields) + "}]}]"


def launch_arguments(storage, client):
    configuration = storage.read_json(f"runtime/{client}.json")
    if configuration is None:
        raise LumeError("Configuração ausente. Execute install novamente.")
    if configuration != {"hooks": hook_config(storage, client)}:
        raise LumeError("Configuração de hooks divergente. Execute install para regenerá-la.")
    if client == "claude":
        # Com os hooks no projeto, passá-los de novo por --settings faria cada um rodar duas vezes.
        if claude_project_registered(storage, configuration["hooks"]):
            return []
        return ["--settings", str(storage.path("runtime/claude.json"))]
    arguments = ["--no-daemon"]
    if not codex_project_registered(storage, configuration["hooks"]):
        for event, groups in configuration["hooks"].items():
            arguments.extend(["-c", f"hooks.{event}={toml_group(groups)}"])
    # Texto do resumo da compactação: só quando nem o projeto nem o usuário definiram um.
    if codex_compact_state(storage) == "absent" and not user_compact_prompt():
        arguments.extend(["-c", "compact_prompt=" + json.dumps(CODEX_COMPACT_PROMPT, ensure_ascii=False)])
    return arguments


def launch(storage, client, extra):
    executable = find_client(client)
    if executable is None:
        raise LumeError(f"Executável {client} não encontrado no PATH nem nas extensões do VS Code.")
    if any(arg.startswith("-") for arg in extra[:1]):
        raise LumeError("O argumento opcional deve ser um prompt inicial.")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    return subprocess.call(
        [str(Path(executable).resolve()), *launch_arguments(storage, client), *extra],
        cwd=storage.project,
        env=env,
    )
