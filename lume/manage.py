"""Comandos curtos de gestão e auditoria da memória.

Evitam montar o JSON completo com a revisão para as operações frequentes e apontam os
sinais de que a memória precisa ser consolidada.
"""

from collections import Counter
import json
from pathlib import PurePosixPath

from . import bootstrap
from .records import aliases, key, repository, save, view_topic
from .storage import LumeError

TASK_TOPICS_LIMIT = 30
TOPICS_WARNING = 24          # aviso antes do limite de assuntos por tarefa
GROUP_WARNING = 6            # assuntos vigentes sob o mesmo prefixo
CHURN_WARNING = 3            # assuntos em revalidação pelo mesmo arquivo
REORGANIZE = {               # limites a partir dos quais a manutenção ampla é recomendada
    "task_topics": 27, "revalidate": 5, "revalidate_share": 0.4, "orphans": 10, "group": 10,
    "current_topics": 60,
}


def note(storage, address, title=None, kind=None, body=None, files=(), append_only=(), sources=(),
         state=None, distinct=False, superseded_by=None, supersedes=()):
    """Cria ou atualiza um assunto. Preserva aliases e evidências que não foram citadas de novo.

    `superseded_by` encerra este assunto apontando o substituto; `supersedes` encerra os
    assuntos indicados apontando para este (o caso comum ao consolidar num resumo).
    """
    topics = repository(storage, "topics")
    address = aliases(topics).get(key(address), address)
    prior = topics.get(address)
    if prior is None and (title is None or kind is None or body is None):
        raise LumeError("Um assunto novo exige --title, --kind e --body.")
    data = dict(prior) if prior is not None else {"id": address, "aliases": [], "evidence": []}
    if superseded_by is not None:
        state = "superseded"
        data["superseded_by"] = superseded_by
    elif state is not None and state != "superseded":
        data.pop("superseded_by", None)
    for field, value in (("title", title), ("kind", kind), ("body", body), ("state", state)):
        if value is not None:
            data[field] = value
    cited = {*files, *append_only}
    evidence = [item for item in data.get("evidence", []) if item.get("file") not in cited]
    evidence += [{"source": "Arquivo do projeto", "file": path} for path in files]
    evidence += [{"source": "Arquivo que só cresce", "file": path, "append_only": True} for path in append_only]
    evidence += [{"source": text} for text in sources]
    data["evidence"] = evidence
    record = save(storage, "topics", data, distinct)
    for old in supersedes:
        current = repository(storage, "topics")
        target = aliases(current).get(key(old), old)
        if target not in current:
            raise LumeError(f"Assunto a substituir inexistente: {old}")
        if target == record["id"]:
            raise LumeError("Um assunto não pode substituir a si mesmo.")
        save(storage, "topics", {**current[target], "state": "superseded", "superseded_by": record["id"]})
    return record


def history(storage, address, at=None):
    """Versões anteriores de um assunto e a cadeia de substituição, com datas.

    Com `at`, devolve a versão que valia naquele momento (ou None se o assunto não existia).
    """
    from .records import HISTORY_KEEP, timestamp

    topics = repository(storage, "topics")
    names = aliases(topics)
    address = names.get(key(address), address)
    if address not in topics:
        raise LumeError(f"Registro inexistente: {address}")
    current = topics[address]
    path = storage.path(f"history/{address}.jsonl")
    versions = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if path.exists() else []
    keys = ("title", "kind", "state", "body", "superseded_by", "created_at", "updated_at", "ended_at")
    timeline = [
        {**{k: v.get(k) for k in keys}, "valid_from": v.get("updated_at") or v.get("created_at"),
         "valid_until": v["replaced_at"]}
        for v in versions
    ]
    timeline.append({**{k: current.get(k) for k in keys},
                     "valid_from": current.get("updated_at") or current.get("created_at"),
                     "valid_until": current.get("ended_at")})

    predecessors, frontier = [], [address]
    while frontier:
        target = frontier.pop()
        found = sorted(a for a, t in topics.items() if t.get("superseded_by") == target and a not in predecessors)
        predecessors += found
        frontier += found
    successors, cursor = [], current.get("superseded_by")
    while cursor and cursor in topics and cursor not in successors and cursor != address:
        successors.append(cursor)
        cursor = topics[cursor].get("superseded_by")

    result = {"id": address, "state": current["state"], "created_at": current.get("created_at"),
              "ended_at": current.get("ended_at"), "superseded_by": current.get("superseded_by"),
              "replaces": predecessors, "replaced_by_chain": successors,
              "versions": timeline, "kept_versions": HISTORY_KEEP}
    if at is not None:
        moment = timestamp(at, "at")
        valid = [v for v in timeline if (v["valid_from"] is None or v["valid_from"] <= moment)
                 and (v["valid_until"] is None or moment < v["valid_until"])]
        result = {"id": address, "at": moment, "version": valid[-1] if valid else None,
                  "replaces": predecessors, "replaced_by_chain": successors}
    return result


def active_task(storage, explicit=None):
    from .runtime import choose_task

    tasks = repository(storage, "tasks")
    task, alternatives = choose_task(storage, tasks, explicit)
    if task is None:
        raise LumeError("Nenhuma tarefa ativa. Use --task ou activate: " + ", ".join(alternatives))
    return task


def progress(storage, milestone=None, next_step=None, topics=(), drop=(), attempt=None, done=False,
             task=None):
    """Atualiza marco, próximo passo e assuntos da tarefa ativa sem reenviar o JSON inteiro."""
    data = dict(active_task(storage, task))
    if milestone is not None:
        data["milestone"] = milestone
    if next_step is not None:
        data["next"] = next_step
    if attempt is not None:
        data["attempts"] = [*data.get("attempts", []), attempt][-15:]
    names = aliases(repository(storage, "topics"))
    removed = {names.get(key(entry), entry) for entry in drop}
    listed = [entry for entry in data["topics"] if entry not in removed]
    listed += [names.get(key(entry), entry) for entry in topics if names.get(key(entry), entry) not in listed]
    if len(listed) > TASK_TOPICS_LIMIT:
        raise LumeError(
            f"A tarefa passaria de {TASK_TOPICS_LIMIT} assuntos. Consolide assuntos relacionados num resumo "
            "(marque os antigos como superseded) ou encerre a fase com progress --done e start.")
    data["topics"] = listed
    if done:
        data["state"] = "done"
    return save(storage, "tasks", data)


def start(storage, address, title, body, next_step, topics=(), close_current=False):
    """Abre a tarefa da nova fase e a torna ativa; opcionalmente encerra a atual."""
    from .storage import json_text

    if close_current:
        progress(storage, done=True)
    record = save(storage, "tasks", {
        "id": address, "title": title, "state": "active", "body": body,
        "milestone": "Fase iniciada.", "next": next_step, "topics": list(topics), "attempts": [],
    })
    with storage.lock():
        storage.write("runtime/active-task.json", json_text(record["id"]))
    return record


def audit(storage):
    """Sinais de manutenção: limite da tarefa, revalidação em massa, grupos e órfãos."""
    topics = repository(storage, "topics")
    tasks = repository(storage, "tasks")
    names = aliases(topics)
    views = {address: view_topic(storage, item) for address, item in topics.items()}
    vigentes = {a for a, v in views.items() if v["effective_state"] not in {"resolved", "superseded"}}
    referenced = {names.get(t, t) for task in tasks.values() if task["state"] != "done" for t in task["topics"]}
    advice = []

    open_tasks = [task for task in tasks.values() if task["state"] != "done"]
    for task in open_tasks:
        count = len(task["topics"])
        if count >= TOPICS_WARNING:
            advice.append(f"Tarefa {task['id']} com {count}/{TASK_TOPICS_LIMIT} assuntos: consolide resultados "
                          "parecidos num assunto-resumo ou encerre a fase e abra outra tarefa.")
    if len(open_tasks) > 1 and storage.read_json("runtime/active-task.json") is None:
        advice.append("Há mais de uma tarefa aberta e nenhuma ativa: use activate ou encerre as antigas.")

    revalidate = {a: v["changed_files"] for a, v in views.items() if v["effective_state"] == "revalidate"}
    churn = Counter(path for paths in revalidate.values() for path in paths)
    for path, count in churn.most_common():
        if count >= CHURN_WARNING:
            advice.append(f"{count} assuntos em revalidação por {path}. Se o arquivo só cresce, cite-o com "
                          "--append-only; se é um registro geral, cite o arquivo de resultado de cada caso.")
    if revalidate and len(revalidate) * 2 >= max(1, len(vigentes)):
        advice.append(f"{len(revalidate)} de {len(vigentes)} assuntos vigentes estão em revalidação: o sinal "
                      "perde valor. Revalide ou substitua os que não refletem mais o projeto.")

    groups = Counter(str(PurePosixPath(a).parent) for a in vigentes if "/" in a)
    for prefix, count in groups.most_common():
        if count >= GROUP_WARNING:
            advice.append(f"{count} assuntos vigentes em {prefix}/: avalie um assunto-resumo e marque os "
                          "detalhes como superseded.")

    orphans = sorted(a for a in vigentes if a not in referenced and a != bootstrap.OVERVIEW)
    if orphans:
        advice.append(f"{len(orphans)} assuntos vigentes fora de qualquer tarefa aberta: ligue-os à tarefa "
                      "com progress --topic ou marque-os como resolved ou superseded.")

    # Reorganização ampla: os ajustes pontuais do dia a dia já não resolvem.
    reasons = []
    if any(len(task["topics"]) >= REORGANIZE["task_topics"] for task in open_tasks):
        reasons.append("tarefa perto do limite de assuntos")
    if len(revalidate) >= REORGANIZE["revalidate"] and len(revalidate) >= REORGANIZE["revalidate_share"] * len(vigentes):
        reasons.append(f"{len(revalidate)} de {len(vigentes)} assuntos em revalidação")
    if len(orphans) >= REORGANIZE["orphans"]:
        reasons.append(f"{len(orphans)} assuntos soltos")
    if groups and groups.most_common(1)[0][1] >= REORGANIZE["group"]:
        prefix, count = groups.most_common(1)[0]
        reasons.append(f"{count} assuntos em {prefix}/")
    if len(vigentes) >= REORGANIZE["current_topics"]:
        reasons.append(f"{len(vigentes)} assuntos vigentes")
    return {
        "open_tasks": {task["id"]: len(task["topics"]) for task in open_tasks},
        "topics": len(topics),
        "current_topics": len(vigentes),
        "revalidate": sorted(revalidate),
        "orphans": orphans,
        "advice": advice,
        "reorganize": bool(reasons),
        "reasons": reasons,
    }
