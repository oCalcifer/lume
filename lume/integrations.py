import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryFile
from threading import Event, Timer
import tomllib

from . import migration
from .runtime import CODEX_COMPACT_PROMPT, EVENTS, bounded, journal
from .storage import LumeError, atomic_write, json_text


CLIENTS = ("codex", "claude", "antigravity")
CLIENT_LABELS = {
    "claude": "Claude Code",
    "codex": "ChatGPT / Codex",
    "antigravity": "Gemini no Antigravity",
}
CLIENT_ALIASES = {
    "codex": "codex",
    "chatgpt": "codex",
    "openai": "codex",
    "claude": "claude",
    "claude-code": "claude",
    "cloud": "claude",
    "antigravity": "antigravity",
    "gemini": "antigravity",
    "agy": "antigravity",
}
CODEX_PROJECT_RECORD = "runtime/codex-project.json"
# Registro da antiga verificação por pedido de teste, substituída pelo lembrete no AGENTS.md.
OBSOLETE_INSTALL_RECORD = "runtime/project-install.json"
# Bloco que o Lume mantém no topo de .codex/config.toml (chaves da raiz precisam vir antes das tabelas).
CODEX_BLOCK_BEGIN = "# >>> Lume: texto do resumo da compactação (gerado por install)"
CODEX_BLOCK_END = "# <<< Lume"
CODEX_PROMPT_KEYS = ("compact_prompt", "experimental_compact_prompt_file")
# Bloco que o Lume mantém no AGENTS.md da raiz. O Codex e o Antigravity leem esse arquivo mesmo quando os
# hooks ainda não rodaram, então é dele que vem o lembrete e a recuperação manual.
AGENTS_BLOCK_BEGIN = "<!-- >>> Lume: lembrete dos hooks (gerado por install; não edite entre as marcas) -->"
AGENTS_BLOCK_END = "<!-- <<< Lume -->"
CODEX_HOOK_REVIEW = "aprove os hooks do Lume em /hooks (Codex CLI) ou em Review hooks (app desktop)"
# Executáveis que as extensões do VS Code trazem quando a CLI não está no PATH.
BUNDLED = {
    "claude": ("anthropic.claude-code-*", "resources/native-binary/claude*"),
    "codex": ("openai.chatgpt-*", "bin/*/codex*"),
}


def remove_if_empty_dir(folder):
    try:
        folder.rmdir()
    except OSError:
        pass


def parse_clients(values):
    if isinstance(values, str):
        values = [values]
    tokens = [
        part for raw in values for part in re.split(r"[\s,]+", str(raw).strip().casefold())
        if part and part not in {"e", "and"}
    ]
    if not tokens:
        raise LumeError(
            "Informe os clientes desejados: claude (Claude Code), codex (ChatGPT / Codex), "
            "antigravity (Gemini no Antigravity) ou all (todos)."
        )
    if any(token in {"all", "todos", "tudo"} for token in tokens):
        invalid = [token for token in tokens if token not in {"all", "todos", "tudo", *CLIENT_ALIASES}]
        if invalid:
            raise LumeError("Cliente inválido: " + ", ".join(invalid))
        return list(CLIENTS)
    invalid = [token for token in tokens if token not in CLIENT_ALIASES]
    if invalid:
        raise LumeError(
            "Cliente inválido: " + ", ".join(invalid)
            + ". Opções: claude (Claude Code), codex (ChatGPT / Codex), antigravity (Gemini no Antigravity) ou all."
        )
    chosen = {CLIENT_ALIASES[token] for token in tokens}
    return [client for client in CLIENTS if client in chosen]


def configured_clients(storage):
    config = storage.read_json("config.json", {})
    if not isinstance(config, dict) or config.get("schema") != 1 or "clients" not in config:
        return None
    raw = config["clients"]
    if not isinstance(raw, list) or not raw or any(item not in CLIENTS for item in raw):
        raise LumeError("Lista de clientes inválida em memory/config.json.")
    return [client for client in CLIENTS if client in raw]


def safe_is_file(path):
    try:
        return path.is_file()
    except OSError:
        return False


def find_client(client):
    """Caminho do executável do cliente: PATH primeiro, depois os locais padrão da instalação."""
    binary = "agy" if client == "antigravity" else client
    found = shutil.which(binary)
    if found is not None:
        return found
    home = Path.home()
    if client == "antigravity":
        names = ("agy.exe", "agy") if os.name == "nt" else ("agy",)
        roots = [home / "AppData" / "Local" / "agy" / "bin", home / ".local" / "bin", home / ".agy" / "bin"]
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            roots.append(Path(local_app_data) / "agy" / "bin")
        for root in roots:
            for name in names:
                candidate = root / name
                if safe_is_file(candidate):
                    return str(candidate)
        return None
    pattern, inside = BUNDLED[client]
    names = {binary, binary + ".exe"}
    for root in (home / ".vscode" / "extensions", home / ".vscode-insiders" / "extensions"):
        try:
            if not root.is_dir():
                continue
            extensions = sorted(root.glob(pattern), reverse=True)
        except OSError:
            continue
        for extension in extensions:
            try:
                candidates = sorted(extension.glob(inside))
            except OSError:
                continue
            for candidate in candidates:
                if candidate.name in names and safe_is_file(candidate):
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
    if client == "antigravity":
        handler = {"type": "command", "command": codex_command(arguments), "timeout": 15}
        return {
            "lume": {
                "enabled": True,
                "SessionStart": [dict(handler)],
                "PreInvocation": [dict(handler)],
                "PostToolUse": [{"matcher": "run_command", "hooks": [dict(handler)]}],
                "Stop": [dict(handler)],
            }
        }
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


def runtime_payload(client, hooks):
    return hooks if client == "antigravity" else {"hooks": hooks}


def codex_project_path(storage, filename="hooks.json"):
    return project_path(storage, ".codex", filename)


def claude_project_path(storage):
    return project_path(storage, ".claude", "settings.local.json")


def antigravity_project_path(storage):
    return project_path(storage, ".agents", "hooks.json")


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


def uninstall_codex_project(storage):
    target = codex_project_path(storage)
    previous = storage.read_json(CODEX_PROJECT_RECORD, {})
    if target.exists() and isinstance(previous, dict) and previous:
        original = read_codex_project(target)
        config = deepcopy(original)
        groups_by_event = config.get("hooks", {})
        for event, old in previous.items():
            groups = groups_by_event.get(event)
            if isinstance(groups, list) and old in groups:
                groups.remove(old)
            if groups == []:
                groups_by_event.pop(event, None)
        if groups_by_event == {}:
            config.pop("hooks", None)
        if config != original:
            if not config:
                target.unlink()
                remove_if_empty_dir(target.parent)
            else:
                def check_target():
                    if read_codex_project(codex_project_path(storage)) != original:
                        raise LumeError(f"Os hooks do projeto mudaram durante a instalação: {target}")

                atomic_write(target, json_text(config), check_target)
    storage.path(CODEX_PROJECT_RECORD).unlink(missing_ok=True)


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


def uninstall_claude_project(storage):
    target = claude_project_path(storage)
    if not target.exists():
        return
    original = read_codex_project(target)
    config = deepcopy(original)
    groups_by_event = config.get("hooks", {})
    for event in list(groups_by_event):
        current = groups_by_event[event]
        if isinstance(current, list):
            kept = [group for group in current if not lume_group(group)]
            if kept:
                groups_by_event[event] = kept
            else:
                groups_by_event.pop(event, None)
    if groups_by_event == {}:
        config.pop("hooks", None)
    if config == original:
        return
    if not config:
        target.unlink()
        remove_if_empty_dir(target.parent)
        return

    def check_target():
        if read_codex_project(claude_project_path(storage)) != original:
            raise LumeError(f"A configuração do projeto mudou durante a instalação: {target}")

    atomic_write(target, json_text(config), check_target)


def claude_project_registered(storage, hooks):
    try:
        configured = read_codex_project(claude_project_path(storage)).get("hooks", {})
    except (LumeError, OSError, ValueError):
        return False
    return all(isinstance(configured.get(event), list)
               and [g for g in configured[event] if lume_group(g)] == groups
               for event, groups in hooks.items())


def read_antigravity_project(target):
    try:
        config = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(config, dict) or any(not isinstance(value, dict) for value in config.values()):
        raise LumeError(f"Configuração inválida em {target}")
    return config


def install_antigravity_project(storage, hooks):
    target = antigravity_project_path(storage)
    original = read_antigravity_project(target)
    config = deepcopy(original)
    config["lume"] = deepcopy(hooks["lume"])
    if config == original:
        return

    def check_target():
        if read_antigravity_project(antigravity_project_path(storage)) != original:
            raise LumeError(f"Os hooks do projeto mudaram durante a instalação: {target}")

    target.parent.mkdir(exist_ok=True)
    atomic_write(target, json_text(config), check_target)


def uninstall_antigravity_project(storage):
    target = antigravity_project_path(storage)
    if not target.exists():
        return
    original = read_antigravity_project(target)
    if "lume" not in original:
        return
    config = deepcopy(original)
    config.pop("lume", None)
    if not config:
        target.unlink()
        remove_if_empty_dir(target.parent)
        return

    def check_target():
        if read_antigravity_project(antigravity_project_path(storage)) != original:
            raise LumeError(f"Os hooks do projeto mudaram durante a instalação: {target}")

    atomic_write(target, json_text(config), check_target)


def antigravity_project_registered(storage, hooks):
    try:
        configured = read_antigravity_project(antigravity_project_path(storage))
    except (LumeError, OSError, ValueError):
        return False
    return configured.get("lume") == hooks["lume"]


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


def uninstall_codex_compact(storage):
    target = codex_project_path(storage, "config.toml")
    if not target.exists():
        return
    original, _ = read_toml(target)
    rest = without_block(original).strip()
    if not rest:
        target.unlink()
        remove_if_empty_dir(target.parent)
        return
    content = rest + "\n"
    if content == original:
        return

    def check_target():
        if read_toml(codex_project_path(storage, "config.toml"))[0] != original:
            raise LumeError(f"A configuração do projeto mudou durante a instalação: {target}")

    atomic_write(target, content, check_target)


def agents_block(storage, selected=None):
    active = set(CLIENTS if selected is None else selected)
    if not (active & {"codex", "antigravity"}):
        return ""
    script = Path(__file__).resolve().parents[1] / "lume.py"
    try:
        command = "python -B " + script.relative_to(storage.project.resolve()).as_posix()
    except ValueError:
        command = "python -B Lume/lume.py"
    sections = ["## Memória do Lume"]
    if "codex" in active:
        sections.append(f"""Faça esta conferência somente na primeira mensagem do usuário em cada sessão do Codex, sem anunciar que vai conferir. Confira se o Lume injetou contexto na abertura da sessão ou para essa primeira mensagem. “Lume ativo” e “Lume em segundo plano”, quando vêm do próprio Lume na sessão atual, confirmam que o hook correspondente rodou. Se houver contexto injetado, siga `Lume/PROTOCOL.md` e atenda ao pedido. Pule a consulta de confiança e qualquer mensagem ao usuário sobre a conferência.

Se faltar contexto injetado na primeira mensagem, rode `{command} check-hooks` na raiz do projeto para consultar a confiança. O comando abre outro processo do Codex. Confira se `codex_user_config` corresponde ao perfil da sessão ativa antes de aplicar o resultado à sessão. A interface identificada pela variável de ambiente não confirma o perfil.

- Se a consulta retornar `ready: true` para o perfil confirmado da sessão ativa, siga sem aviso.
- Em qualquer outro resultado, avise o usuário nesta primeira resposta, mesmo se a consulta falhar, o perfil for diferente ou incerto, ou os hooks aparecerem como `missing` ou `disabled`. Diga que o contexto automático do Lume não chegou. Se a interface ativa pedir aprovação ou a consulta ao mesmo perfil indicar `untrusted`, `modified` ou falta de confiança no projeto, informe que a aprovação está pendente. Nos demais casos, informe o motivo pelo qual a aprovação não pôde ser confirmada. Inclua o caminho para revisar os hooks na interface em uso.
- Em todos os casos sem contexto injetado, faça a recuperação manual e atenda o pedido sem esperar resposta. Leia `Lume/PROTOCOL.md`, recupere o contexto com `{command} resume` e, antes da resposta final, grave as decisões com `note` e o marco e o próximo passo com `progress`.

Para escolher o caminho de revisão dos hooks, identifique a interface pelo contexto da sessão ou pela variável `CODEX_INTERNAL_ORIGINATOR_OVERRIDE`. Um terminal integrado ao VS Code pode estar executando o Codex CLI, então a presença do VS Code ou o caminho do executável, por si só, não identifica a interface.

- **Extensão do VS Code** (`codex_vscode`): engrenagem do painel do Codex → **Codex settings** → **Hooks** → projeto atual.
- **Codex CLI** (`codex_cli_rs`): digite `/hooks` na sessão interativa do Codex para revisar e aprovar.
- **App desktop** (`codex_desktop`): clique em **Review hooks** na caixa de mensagem ou abra **Settings → Hooks**.

Mostre apenas o caminho da interface identificada e use o nome do projeto quando o caminho pedir que ele seja selecionado. Se não conseguir identificar a interface, apresente os caminhos com seus rótulos.""")
    if "antigravity" in active:
        sections.append(f"""### Antigravity

Faça esta conferência somente na primeira mensagem do usuário em cada sessão do Antigravity, sem anunciar que vai conferir. Se uma mensagem de sistema injetada pelo próprio Lume nesta sessão trouxer “Lume ativo” ou “Lume em segundo plano” (fora deste `AGENTS.md`), os hooks rodaram: siga `Lume/PROTOCOL.md` e atenda ao pedido sem qualquer mensagem ao usuário sobre a conferência.

Se faltar contexto injetado na primeira mensagem da sessão no Antigravity, avise o usuário nesta primeira resposta que o contexto automático do Lume não chegou e indique como revisar na interface em uso:

- **Antigravity App ou IDE**: confirme a confiança no workspace e verifique se o hook `lume` está ativo no painel do agente (**... → Customizations → Hooks**). Se o Lume acabou de ser instalado durante esta conversa, abra uma nova conversa para carregar `.agents/hooks.json`.
- **Antigravity CLI** (`agy`): aceite a confiança da pasta ao abrir o projeto e confira `/hooks`.

Em todos os casos sem contexto injetado no Antigravity, faça a recuperação manual e atenda o pedido sem esperar resposta: leia `Lume/PROTOCOL.md`, recupere o contexto com `{command} resume` e, antes da resposta final, grave as decisões com `note` e o marco e o próximo passo com `progress`.""")
    body = "\n\n".join(sections)
    return f"{AGENTS_BLOCK_BEGIN}\n{body}\n{AGENTS_BLOCK_END}\n"


def agents_path(storage):
    target = storage.project / "AGENTS.md"
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if reparse or not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise LumeError(f"Caminho inseguro para as instruções do projeto: {target}")
    return target


def split_agents(text):
    """Separa o AGENTS.md em (antes, bloco do Lume, depois); o bloco fica vazio se não houver."""
    start = text.find("<!-- >>> Lume")
    if start < 0:
        return text, "", ""
    end = text.find(AGENTS_BLOCK_END, start)
    if end < 0:
        raise LumeError("Bloco do Lume incompleto em AGENTS.md; remova-o e reinstale.")
    end += len(AGENTS_BLOCK_END)
    return text[:start], text[start:end], text[end:]


def read_agents(storage):
    try:
        return agents_path(storage).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def install_agents_reminder(storage, selected=None):
    target = agents_path(storage)
    new_block = agents_block(storage, selected).rstrip("\n")
    if not new_block and not target.exists():
        return
    original = read_agents(storage)
    before, block, after = split_agents(original)
    if not new_block:
        if not block:
            return
        rest = (before.rstrip("\r\n") + ("\n\n" if before.strip() and after.strip() else "") + after.lstrip("\r\n")).strip()
        if not rest:
            target.unlink()
            return
        content = rest + "\n"
    elif block:
        content = before + new_block + after
    elif original.strip():
        content = new_block + "\n\n" + original.lstrip("\r\n")
    else:
        content = new_block + "\n"
    if content == original:
        return

    def check_target():
        if read_agents(storage) != original:
            raise LumeError(f"As instruções do projeto mudaram durante a instalação: {target}")

    atomic_write(target, content, check_target)


def agents_reminder_registered(storage, client=None):
    selected = configured_clients(storage)
    if selected is None or (client is not None and client not in selected):
        return False
    expected = agents_block(storage, selected).rstrip("\n")
    if not expected:
        return False
    try:
        _, block, _ = split_agents(read_agents(storage))
    except (LumeError, OSError):
        return False
    return block == expected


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


def install(storage, project=True, import_from=None, clients=None):
    """Prepara memory/ e registra os hooks apenas para os clientes escolhidos pelo usuário:
    .claude/settings.local.json (Claude Code), .codex/ (Codex) e .agents/hooks.json (Antigravity).
    Com project=False, grava só em memory/ e os hooks valem apenas pelo lançador (run)."""
    parsed = parse_clients(clients) if clients is not None else None
    configurations = {client: hook_config(storage, client) for client in CLIENTS}
    with storage.lock():
        migration.prepare(storage, import_from)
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
        config_data = storage.read_json("config.json", None) or {"schema": 1}
        if parsed is not None:
            config_data = {**config_data, "schema": 1, "clients": parsed}
            storage.write("config.json", json_text(config_data))
        elif not storage.path("config.json").exists():
            storage.write("config.json", json_text(config_data))
        selected = configured_clients(storage)
        if not project:
            active = selected or list(CLIENTS)
            for client in CLIENTS:
                if client in active:
                    storage.write(f"runtime/{client}.json", json_text(runtime_payload(client, configurations[client])))
                else:
                    storage.path(f"runtime/{client}.json").unlink(missing_ok=True)
        elif selected is not None:
            for client in CLIENTS:
                if client in selected:
                    storage.write(f"runtime/{client}.json", json_text(runtime_payload(client, configurations[client])))
                else:
                    storage.path(f"runtime/{client}.json").unlink(missing_ok=True)
            if "claude" in selected:
                install_claude_project(storage, configurations["claude"])
            else:
                uninstall_claude_project(storage)
            if "codex" in selected:
                install_codex_project(storage, configurations["codex"])
                install_codex_compact(storage)
            else:
                uninstall_codex_project(storage)
                uninstall_codex_compact(storage)
            if "antigravity" in selected:
                install_antigravity_project(storage, configurations["antigravity"])
            else:
                uninstall_antigravity_project(storage)
            install_agents_reminder(storage, selected)
            storage.path(OBSOLETE_INSTALL_RECORD).unlink(missing_ok=True)
    return status(storage)


def status(storage):
    data = journal(storage)
    selected = configured_clients(storage)
    clients = {
        client: {
            "enabled": client in selected if selected is not None else False,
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
    clients["codex"]["project_agents_reminder"] = agents_reminder_registered(storage, "codex")
    clients["antigravity"]["project_hooks_registered"] = antigravity_project_registered(
        storage, hook_config(storage, "antigravity")
    )
    clients["antigravity"]["project_agents_reminder"] = agents_reminder_registered(storage, "antigravity")
    return clients


def pending_actions(storage):
    """O que ainda depende do usuário depois do install. Daí em diante, o AGENTS.md lembra a cada sessão."""
    selected = configured_clients(storage) or []
    if "codex" not in selected:
        return {}
    try:
        trust = check_codex_hooks(storage)
    except (LumeError, OSError, ValueError) as exc:
        return {"codex": {"ready": None, "error": str(exc), "action": (
            "Não foi possível conferir os hooks no Codex daqui. Ao abrir o Codex neste projeto, "
            + CODEX_HOOK_REVIEW + " se ele pedir. Enquanto faltar, o AGENTS.md lembra a cada sessão.")}}
    if trust["ready"]:
        return {}
    return {"codex": {"ready": False, "hooks": trust["hooks"],
                      "codex_user_config": trust["codex_user_config"],
                      "project_config_disabled_reason": trust["project_config_disabled_reason"],
                      "action": ("A consulta vale para o perfil do processo que executou o install. "
                                 "Se a interface do Codex pedir, " + CODEX_HOOK_REVIEW + ".")}}


def check_codex_hooks(storage):
    """Consulta os hooks do projeto com o perfil da CLI que executa o comando."""
    executable = find_client("codex")
    if executable is None:
        raise LumeError("Codex não encontrado para consultar a confiança dos hooks.")
    configuration = storage.read_json("runtime/codex.json", {})
    if not configuration.get("hooks"):
        raise LumeError("Não há registro de hooks do Lume instalados no projeto para o Codex.")
    configured = configuration["hooks"]
    target = codex_project_path(storage).resolve()
    cwd = str(storage.project)
    requests = (
        {"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "lume", "version": "1"}, "capabilities": {"experimentalApi": True},
        }},
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [cwd]}},
        {"id": 3, "method": "config/read", "params": {"cwd": cwd, "includeLayers": True}},
    )
    responses = {}
    with TemporaryFile() as stderr, subprocess.Popen([executable, "app-server"], cwd=storage.project,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                          text=True, encoding="utf-8") as process:
        timed_out = Event()

        def kill_on_timeout():
            if process.poll() is None:
                timed_out.set()
                process.kill()

        def failed():
            if timed_out.is_set():
                return LumeError("O Codex não respondeu à consulta de hooks em até 15 segundos.")
            # O processo pode morrer antes mesmo de receber o handshake.
            code = process.wait()
            stderr.seek(0, os.SEEK_END)
            stderr.seek(max(0, stderr.tell() - 4096))
            details = bounded(stderr.read().decode("utf-8", errors="replace").strip(), 1500)
            return LumeError(f"O Codex encerrou a consulta de hooks sem responder (código {code}). {details}".rstrip())

        timeout = Timer(15, kill_on_timeout)
        timeout.start()
        try:
            try:
                for request in requests:
                    process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
            except BrokenPipeError as exc:
                raise failed() from exc
            for line in process.stdout:
                response = json.loads(line)
                request_id = response.get("id")
                if request_id in (1, 2, 3) and "error" in response:
                    raise LumeError(f"Codex não conseguiu consultar os hooks: {response['error']['message']}")
                if request_id in (2, 3):
                    responses[request_id] = response["result"]
                if len(responses) == 2:
                    break
            else:
                raise failed()
        finally:
            timeout.cancel()
            process.terminate()
    entries = responses[2]["data"]
    layers = responses[3].get("layers") or []
    user_config = next((layer["name"].get("file") for layer in layers if layer["name"]["type"] == "user"), None)
    project_disabled = next((layer["disabledReason"] for layer in layers if layer.get("disabledReason")
                             and layer["name"]["type"] == "project"
                             and Path(layer["name"]["dotCodexFolder"]).resolve() == target.parent), None)
    hooks = {
        (item["eventName"].casefold(), item.get("matcher"), item.get("command")): item
        for entry in entries for item in entry["hooks"] if Path(item["sourcePath"]).resolve() == target
    }
    results = {}
    for event in EVENTS:
        (group,) = configured[event]
        item = hooks.get((event.casefold(), group.get("matcher"), group["hooks"][0]["command"])) if group else None
        results[event] = (item["trustStatus"] if item["enabled"] else "disabled") if item else "missing"
    return {
        "ready": all(state in {"trusted", "managed"} for state in results.values()),
        "codex_user_config": user_config,
        "project_config_disabled_reason": project_disabled,
        "hooks": results,
        "errors": [error["message"] for entry in entries for error in entry["errors"]],
    }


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
    if configuration != runtime_payload(client, hook_config(storage, client)):
        raise LumeError("Configuração de hooks divergente. Execute install para regenerá-la.")
    if client == "antigravity":
        if not antigravity_project_registered(storage, configuration):
            raise LumeError(
                "O Antigravity lê hooks apenas de .agents/hooks.json; execute install sem --session-only."
            )
        return []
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
        if client == "antigravity":
            raise LumeError("CLI do Antigravity (agy) não encontrada no PATH nem nos locais padrão.")
        raise LumeError(f"Executável {client} não encontrado no PATH nem nas extensões do VS Code.")
    if any(arg.startswith("-") for arg in extra[:1]):
        raise LumeError("O argumento opcional deve ser um prompt inicial.")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    return subprocess.call(
        [str(Path(executable).resolve()), *launch_arguments(storage, client), *extra],
        cwd=storage.project,
        env=env,
    )
