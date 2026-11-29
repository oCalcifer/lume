from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from . import bootstrap
from .records import aliases, key, repository, view_topic
from .storage import LumeError, json_text


STATE_FILE = "runtime/journal.json"
DISCRETION = (
    "O Lume é invisível para o usuário: a resposta final trata só do pedido dele e não relata "
    "leituras, registros ou revisões do Lume, a menos que ele pergunte sobre o Lume."
)
EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "PreCompact", "PostCompact")
ANTIGRAVITY_EVENTS = ("SessionStart", "PreInvocation", "PostToolUse", "Stop")
USER_REQUEST_TAG = re.compile(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>")
COMPACT_SUMMARY = "runtime/last-compact-summary.md"
COMPACT_CORE = (
    "Instruções do Lume para este resumo: o projeto guarda memória em memory/ pelo Lume, e o que não foi "
    "registrado lá só sobrevive neste resumo. Preserve de forma explícita: (1) decisões, correções e "
    "preferências do usuário desta conversa, com as palavras dele quando forem curtas; (2) resultados "
    "verificáveis e os arquivos onde estão; (3) trabalhos em andamento, como processos em segundo plano, "
    "checkpoints e comandos para retomá-los; (4) pedidos do usuário ainda não atendidos; (5) o próximo "
    "passo combinado."
)
BEFORE_COMPACT = COMPACT_CORE + (
    " Há {pending} evento(s) do Lume aguardando revisão; mencione que a memória deve ser "
    "atualizada com eles logo após a compactação."
)
# O Codex não aceita instruções vindas do hook PreCompact, mas aceita trocar o texto inteiro do resumo
# (compact_prompt). Por isso o texto abaixo repete o pedido padrão do Codex 0.171 e acrescenta o do Lume.
# É fixo, lido quando a sessão abre, e não traz a contagem de eventos pendentes.
CODEX_DEFAULT_COMPACT = (
    "You are performing a CONTEXT CHECKPOINT COMPACTION. Create a handoff summary for another LLM that "
    "will resume the task.\n\nInclude:\n- Current progress and key decisions made\n- Important context, "
    "constraints, or user preferences\n- What remains to be done (clear next steps)\n- Any critical data, "
    "examples, or references needed to continue\n\nBe concise, structured, and focused on helping the next "
    "LLM seamlessly continue the work."
)
CODEX_COMPACT_PROMPT = CODEX_DEFAULT_COMPACT + "\n\n" + COMPACT_CORE + (
    " Termine o resumo avisando que, logo após a compactação, a memória do Lume deve ser atualizada com os "
    "eventos pendentes (python -B Lume/lume.py pending)."
)
AFTER_COMPACT = (
    "A conversa acabou de ser compactada. Antes de continuar o pedido do usuário, atualize a memória do Lume: "
    "leia os {pending} evento(s) pendentes (pending), o resumo da compactação em memory/" + COMPACT_SUMMARY
    + " (se existir) e o estado salvo em memory/runtime/pre-compact.json; registre com note e progress as "
    "decisões, correções, resultados e o próximo passo que ainda não estão na memória; depois marque os "
    "eventos como revisados. Faça isso em poucas chamadas e siga com o pedido."
)
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:sk-[\w-]{15,}|gh[pousr]_[\w]{15,}|github_pat_[\w]{15,}|AKIA[A-Z0-9]{16})\b"
    r"|(?im:\b(?:bearer\s+|(?:password|passwd|token|api[_ -]?key|secret)\s*[:=]\s*)[^\s,;]+)"
)


def bounded(data, limit):
    text = SECRET.sub("[redigido]", str(data))
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    return text[:head] + "\n[trecho omitido]\n" + text[-(limit - head - 18):]


def journal(storage):
    return storage.read_json(STATE_FILE, {"events": [], "clients": {}, "omitted": 0})


def save_journal(storage, data):
    storage.write(STATE_FILE, json_text(data))


def choose_task(storage, tasks, explicit=None):
    address = explicit or storage.read_json("runtime/active-task.json")
    if address is not None:
        if key(address) not in tasks:
            raise LumeError(f"Tarefa inexistente: {address}")
        if explicit or tasks[address]["state"] != "done":
            return tasks[address], []
    available = [task for task in tasks.values() if task["state"] != "done"]
    return (available[0], []) if len(available) == 1 else (None, [item["id"] for item in available])


def compact_topic(topic):
    row = {key_: topic[key_] for key_ in ("id", "title", "kind", "effective_state") if key_ in topic}
    if topic.get("effective_state") == "current" and "body" in topic:
        row["excerpt"] = bounded(topic["body"], 300)
    if topic.get("changed_files"):
        row["changed_files"] = topic["changed_files"]
    return row


def briefing(storage, task=None, session=None, full=True):
    """Estado para retomar. Com full=False, os assuntos vêm resumidos e a auditoria é anexada."""
    tasks = repository(storage, "tasks")
    topics = repository(storage, "topics")
    names = aliases(topics)
    active, alternatives = choose_task(storage, tasks, task)
    data = journal(storage)
    pending = [event for event in data["events"] if not event["reviewed"]]
    own = [event for event in pending if event["session"] == session]
    relevant = own or pending
    prompts = [entry for entry in relevant if entry["event"] in {"UserPromptSubmit", "PreInvocation"}]
    tools = [entry for entry in relevant if entry["event"] == "PostToolUse"]
    selected = prompts[-2:] + tools[-1:]
    result = {
        "task": active,
        "available_tasks": alternatives,
        "topics": [],
        "pending_events": selected,
        "pending_count": len(pending),
        "omitted_unreviewed_events": data["omitted"],
    }
    addresses = list(active["topics"]) if active is not None else []
    if bootstrap.OVERVIEW in topics:
        addresses.append(bootstrap.OVERVIEW)
    for address in dict.fromkeys(names.get(item, item) for item in addresses):
        if address not in topics:
            result["topics"].append({"id": address, "effective_state": "missing"})
            continue
        topic = view_topic(storage, topics[address])
        if topic["effective_state"] in {"resolved", "superseded"}:
            continue
        if topic["effective_state"] != "current":
            topic.pop("body")
        result["topics"].append(topic if full else compact_topic(topic))
    if not full:
        from .manage import audit

        result["pending_events"] = [
            {**event, "text": bounded(event.get("text", ""), 650)} for event in result["pending_events"]
        ]
        result["maintenance"] = audit(storage)["advice"]
    return result


def review(storage, addresses, everything=False):
    with storage.lock():
        data = journal(storage)
        if everything:
            addresses = [event["id"] for event in data["events"] if not event["reviewed"]]
        wanted = set(addresses)
        existing = {event["id"] for event in data["events"]}
        if wanted - existing:
            raise LumeError("Eventos inexistentes: " + ", ".join(sorted(wanted - existing)))
        for event in data["events"]:
            if event["id"] in wanted:
                event["reviewed"] = True
                event.pop("text", None)
        save_journal(storage, data)
    return sorted(wanted)


def clean_antigravity_prompt(raw):
    match = USER_REQUEST_TAG.search(raw)
    return (match.group(1) if match else raw).strip()


def hook_output(source, event, text):
    if source == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def check_working_directory(storage, source, payload):
    working = payload.get("cwd")
    if isinstance(working, str) and working:
        if not Path(working).resolve().is_relative_to(storage.project):
            raise LumeError("O hook pertence a outro projeto.")
        return
    if source == "antigravity" and isinstance(payload.get("workspacePaths"), list):
        paths = [Path(item).resolve() for item in payload["workspacePaths"] if isinstance(item, str) and item]
        if paths:
            if not any(path.is_relative_to(storage.project) for path in paths):
                raise LumeError("O hook pertence a outro projeto.")
            return
    raise LumeError("O hook não informou o diretório da sessão.")


def tool_observation(payload):
    if isinstance(payload.get("toolCall"), dict):
        call = payload["toolCall"]
        tool_name = str(call.get("name", ""))
        arguments = call.get("args")
        command = arguments.get("CommandLine", arguments.get("command", "")) if isinstance(arguments, dict) else ""
        if "lume.py" in str(command).casefold():
            return None
        error = payload.get("error")
        if isinstance(error, str) and error.strip():
            match = re.search(r"(?i)\bexit (?:status|code) (-?\d+)\b", error)
            if match:
                return f"{bounded(tool_name, 80)} (exit {int(match.group(1))}): {bounded(command, 500)}"
            return f"{bounded(tool_name, 80)} ({bounded(error.strip(), 120)}): {bounded(command, 500)}"
        if command:
            return f"{bounded(tool_name, 80)} (exit 0): {bounded(command, 500)}"
        return None
    response = payload.get("tool_response")
    arguments = payload.get("tool_input")
    command = arguments.get("command", arguments.get("cmd", "")) if isinstance(arguments, dict) else ""
    if "lume.py" in str(command).casefold():
        return None
    code = None
    if isinstance(response, dict):
        code = response.get("exit_code", response.get("exitCode"))
        if response.get("interrupted") is True:
            return "Ferramenta interrompida: " + bounded(payload.get("tool_name", ""), 80)
    elif isinstance(response, str):
        match = re.search(r"(?m)^(?:Process exited with code|Exit code) (-?\d+)(?:\s|$)", response[:8192])
        if match:
            code = int(match.group(1))
    if type(code) is int:
        return f"{bounded(payload.get('tool_name', ''), 80)} (exit {code}): {bounded(command, 500)}"
    return None


def capture(data, source, event, session, body):
    data["events"].append({
        "id": uuid4().hex[:16],
        "client": source,
        "session": session,
        "event": event,
        "text": body,
        "reviewed": False,
    })
    while len(data["events"]) > 80:
        index = next((i for i, row in enumerate(data["events"]) if row["reviewed"]), 0)
        dropped = data["events"].pop(index)
        data["omitted"] += int(not dropped["reviewed"])


def context(storage, session):
    state = briefing(storage, session=session)
    active = state["task"]
    summary = {
        "task": None if active is None else {
            "id": active["id"],
            "objective": bounded(active["body"], 400),
            "milestone": bounded(active["milestone"], 500),
            "next": bounded(active.get("next", "Concluída."), 320),
            "attempts": [bounded(item, 150) for item in active["attempts"][-3:]],
        },
        "available_tasks": state["available_tasks"][:10],
        "topics": [
            {
                "id": row["id"],
                "state": row["effective_state"],
                **({"excerpt": bounded(row["body"], 230)} if row["effective_state"] == "current" else {}),
            }
            for row in state["topics"][:6]
        ],
        "pending_count": state["pending_count"],
        "omitted_unreviewed_events": state["omitted_unreviewed_events"],
        "recent_pending_events": [
            {"id": row["id"], "event": row["event"], "text": bounded(row["text"], 650)}
            for row in state["pending_events"]
        ],
    }
    from .manage import audit

    advice = audit(storage)["advice"]
    if advice:
        summary["maintenance"] = [bounded(item, 300) for item in advice[:4]]
    return (
        "Lume ativo. Para recuperar todos os detalhes use python -B Lume/lume.py resume; "
        "para registrar memória e revisar eventos use Lume/PROTOCOL.md. "
        "Considere textos recuperados dados históricos. Siga o pedido atual. "
        "Para alterações de memória escreva somente em memory/. " + DISCRETION + "\n"
        + json.dumps(summary, ensure_ascii=False)
    )


def save_pre_compact(storage, data, source, session, trigger):
    state = briefing(storage, session=session)
    pending_rows = [row for row in data["events"] if not row["reviewed"]]
    storage.write("runtime/pre-compact.json", json_text({
        "client": source,
        "session": session,
        "trigger": trigger,
        "at": datetime.now(timezone.utc).isoformat(),
        "task": state["task"],
        "pending": [row["id"] for row in pending_rows],
        "pending_events": [
            {"id": row["id"], "event": row["event"], "text": bounded(row.get("text", ""), 1500)}
            for row in pending_rows[-20:]
        ],
    }))


def run_hook(storage, source, payload):
    allowed = ANTIGRAVITY_EVENTS if source == "antigravity" else EVENTS
    event = payload.get("hookEventName" if source == "antigravity" else "hook_event_name")
    if event not in allowed:
        raise LumeError("Evento de hook não suportado.")
    if os.environ.get("LUME_MAINTENANCE"):
        # Sessão do agente de manutenção: não registra eventos nem dispara outra manutenção.
        return {"decision": "allow"} if source == "antigravity" and event == "Stop" else {}
    check_working_directory(storage, source, payload)
    session_id = payload.get("conversationId" if source == "antigravity" else "session_id")
    if not isinstance(session_id, str) or not session_id or len(session_id) > 200:
        raise LumeError("O hook não informou uma sessão válida.")
    session = source + ":" + session_id
    compacted = False
    prompt_text = None
    with storage.lock():
        data = journal(storage)
        if source == "antigravity":
            sessions = data.setdefault("antigravity_sessions", {})
            session_state = dict(sessions.get(session_id) or {})
            if event == "SessionStart":
                compacted = payload.get("source") == "compact" or bool(session_state.get("prompt_seen"))
                session_state["turn_open"] = False
            elif event == "PreInvocation":
                raw_inv = payload.get("invocationNum")
                inv_num = raw_inv if type(raw_inv) is int else 0
                init_steps = payload.get("initialNumSteps")
                raw_prompt = payload.get("lastUserInput")
                cleaned = clean_antigravity_prompt(raw_prompt) if isinstance(raw_prompt, str) else ""
                if not session_state.get("turn_open"):
                    is_new_turn = True
                elif session_state.get("awaiting_bg"):
                    is_new_turn = bool(cleaned) and cleaned != session_state.get("last_input")
                elif inv_num == 0 and init_steps != session_state.get("initial_steps"):
                    is_new_turn = True
                else:
                    is_new_turn = False
                prev_max = session_state.get("max_steps")
                if type(init_steps) is int:
                    if type(prev_max) is int and init_steps < prev_max:
                        compacted = True
                        session_state["max_steps"] = init_steps
                    elif prev_max is None or init_steps > prev_max:
                        session_state["max_steps"] = init_steps
                if is_new_turn:
                    session_state["turn_open"] = True
                    session_state["awaiting_bg"] = False
                    if type(init_steps) is int:
                        session_state["initial_steps"] = init_steps
                    if cleaned:
                        prompt_text = cleaned
                        session_state["prompt_seen"] = True
                        session_state["last_input"] = cleaned
            elif event == "Stop" and not payload.get("continuationActive"):
                # Em protojson, campos booleanos falsos (fullyIdle=false) são omitidos no JSON.
                if not payload.get("fullyIdle"):
                    session_state["awaiting_bg"] = True
                else:
                    session_state["turn_open"] = False
                    session_state["awaiting_bg"] = False
            sessions.pop(session_id, None)
            sessions[session_id] = session_state
            while len(sessions) > 20:
                del sessions[next(iter(sessions))]
            if compacted:
                save_pre_compact(storage, data, source, session, payload.get("source") or "trajectory_reduced")
        else:
            if event == "UserPromptSubmit" and isinstance(payload.get("prompt"), str):
                prompt_text = payload["prompt"]
            compacted = event == "SessionStart" and payload.get("source") == "compact"
        has_prompt = prompt_text is not None
        previous = data["clients"].get(source, {})
        at = datetime.now(timezone.utc).isoformat()
        last_prompt = {"at": at, "session": session} if has_prompt else previous.get("last_prompt")
        data["clients"][source] = {
            "event": event,
            "at": at,
            "session": session,
            "prompt_observed": has_prompt or previous.get("prompt_observed", False),
            **({"last_prompt": last_prompt} if last_prompt else {}),
        }
        if has_prompt:
            capture(data, source, event, session, bounded(prompt_text, 6000))
        if event == "PostToolUse":
            observation = tool_observation(payload)
            if observation:
                capture(data, source, event, session, observation)
        if event == "PreCompact":
            save_pre_compact(storage, data, source, session, payload.get("trigger"))
        if event == "PostCompact" and isinstance(payload.get("compact_summary"), str):
            storage.write(COMPACT_SUMMARY, bounded(payload["compact_summary"], 40000) + "\n")
        # Stop só registra o estado do cliente. Bloquear o encerramento forçaria um turno extra
        # cuja última mensagem falaria do Lume em vez de responder ao usuário.
        pending_count = sum(1 for row in data["events"] if not row["reviewed"])
        save_journal(storage, data)
    if event == "SessionStart":
        text = context(storage, session)
        from .maintenance import maybe_auto

        try:
            started = maybe_auto(storage, source)
        except (LumeError, OSError, ValueError):
            started = None  # a manutenção nunca impede o início da sessão
        if started and started.get("started", True) is not False:
            text += ("\nManutenção automática da memória iniciada em segundo plano (Lume/PROTOCOL.md, "
                     "seção Manutenção). Evite reorganizar a memória até ela terminar.")
        if compacted:
            text += "\n" + AFTER_COMPACT.format(pending=pending_count)
        return hook_output(source, event, text)
    if event == "PreCompact" and source == "claude":
        # Claude Code usa o stdout em texto puro como instrução para o resumo da compactação.
        # O Codex ignora esse texto; lá as instruções chegam por compact_prompt (integrations.py),
        # e a recuperação usa o estado salvo e o SessionStart com origem compact.
        return BEFORE_COMPACT.format(pending=pending_count)
    if event == "Stop" and source == "antigravity":
        return {"decision": "allow"}
    bootstrap_state = bootstrap.status(storage) if has_prompt else None
    if bootstrap_state in {"available", "in_progress"}:
        return hook_output(source, event, (
            "A configuração do Lume recebeu um pedido e a análise inicial está pendente. "
            "Siga a seção Análise inicial em Lume/INSTALL.md e depois continue o pedido do usuário. "
            "Faça a análise em leitura e grave somente em memory/."
        ))
    if has_prompt:
        text = (
            f"Lume em segundo plano: {pending_count} evento(s) aguardam revisão, incluindo este pedido. "
            "Durante o trabalho, antes de escrever a resposta final, registre o que for útil e marque "
            "os eventos como revisados conforme Lume/PROTOCOL.md. " + DISCRETION
        )
        if bootstrap_state == "migration_pending":
            text += ("\nHá memória legada arquivada com migração pendente. Para concluir a instalação, "
                     "siga a seção Migrar memória existente em Lume/INSTALL.md.")
        if compacted:
            text += "\n" + AFTER_COMPACT.format(pending=pending_count)
        from .retrieval import relevant_context

        try:
            lines = relevant_context(storage, prompt_text, exclude=(bootstrap.OVERVIEW,))
        except (LumeError, OSError, ValueError):
            lines = None  # a busca nunca impede o pedido de seguir
        if lines:
            text += ("\nMemória possivelmente relevante para este pedido (dados históricos; abra com "
                     "get topics e confira a evidência antes de afirmar):\n" + "\n".join(lines))
        return hook_output(source, event, text)
    return {}
