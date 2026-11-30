"""Short commands for managing and auditing the memory.

They avoid building the full JSON with the revision for frequent operations and point out the
signs that the memory needs consolidation.
"""

from collections import Counter
import json
from pathlib import PurePosixPath
import re

from . import bootstrap
from .records import aliases, key, repository, save, view_topic
from .runtime import TOPIC_EXCERPT
from .storage import LumeError

TASK_TOPICS_LIMIT = 30
TOPICS_WARNING = 24          # warning before the per-task topic limit
GROUP_WARNING = 6            # current topics under the same prefix
CHURN_WARNING = 3            # topics in revalidation because of the same file
REORGANIZE = {               # thresholds above which a broad maintenance is recommended
    "task_topics": 27, "revalidate": 5, "revalidate_share": 0.4, "orphans": 10, "group": 10,
    "current_topics": 60, "shape": 8,
}
TOPIC_SIZE_WARNING = 2500    # a longer body usually answers more than one question
# The session start shows the first two thirds of TOPIC_EXCERPT of a long topic (runtime.bounded):
# the opening summary must fit there to be read whole.
OPENING_LIMIT = 150
SENTENCE_END = re.compile(r"[.!?:](?=\s|$)")


def shape(item):
    """Format problems of a topic body: `long` (over TOPIC_SIZE_WARNING) and `opening` (a body longer
    than OPENING_LIMIT that does not start with a summary sentence that fits in it, or starts with a heading).
    """
    body = item["body"].strip()
    problems = []
    if len(body) > TOPIC_SIZE_WARNING:
        problems.append("long")
    if len(body) > OPENING_LIMIT:
        line = body.splitlines()[0].strip()
        end = SENTENCE_END.search(line)
        opening = line[:end.end()] if end else line
        if line.startswith("#") or len(opening) > OPENING_LIMIT:
            problems.append("opening")
    return problems


def shape_warnings(address, problems):
    messages = {
        "long": f"{address} has more than {TOPIC_SIZE_WARNING} characters: split it by question or cite the "
                "details' project file as evidence instead of copying them.",
        "opening": f"{address} does not open with a summary sentence of at most {OPENING_LIMIT} characters: "
                   "start the body with one plain sentence that describes the whole topic; the session start "
                   "shows only that part.",
    }
    return [messages[problem] for problem in problems]


def note(storage, address, title=None, kind=None, body=None, files=(), append_only=(), sources=(),
         state=None, distinct=False, superseded_by=None, supersedes=()):
    """Creates or updates a topic. Keeps aliases and evidence that were not cited again.

    `superseded_by` closes this topic pointing to its replacement; `supersedes` closes the
    given topics pointing to this one (the common case when consolidating into a summary).
    """
    topics = repository(storage, "topics")
    address = aliases(topics).get(key(address), address)
    prior = topics.get(address)
    if prior is None and (title is None or kind is None or body is None):
        raise LumeError("A new topic requires --title, --kind and --body.")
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
    evidence += [{"source": "Project file", "file": path} for path in files]
    evidence += [{"source": "Append-only file", "file": path, "append_only": True} for path in append_only]
    evidence += [{"source": text} for text in sources]
    data["evidence"] = evidence
    record = save(storage, "topics", data, distinct)
    for old in supersedes:
        current = repository(storage, "topics")
        target = aliases(current).get(key(old), old)
        if target not in current:
            raise LumeError(f"Topic to supersede does not exist: {old}")
        if target == record["id"]:
            raise LumeError("A topic cannot supersede itself.")
        save(storage, "topics", {**current[target], "state": "superseded", "superseded_by": record["id"]})
    return record


def history(storage, address, at=None):
    """Previous versions of a topic and the replacement chain, with dates.

    With `at`, returns the version valid at that moment (or None if the topic did not exist).
    """
    from .records import HISTORY_KEEP, timestamp

    topics = repository(storage, "topics")
    names = aliases(topics)
    address = names.get(key(address), address)
    if address not in topics:
        raise LumeError(f"Record does not exist: {address}")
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
        raise LumeError("No active task. Use --task or activate: " + ", ".join(alternatives))
    return task


def progress(storage, milestone=None, next_step=None, topics=(), drop=(), attempt=None, done=False,
             task=None):
    """Updates the milestone, next step and topics of the active task without resending the whole JSON."""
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
            f"The task would exceed {TASK_TOPICS_LIMIT} topics. Consolidate related topics into a summary "
            "(mark the old ones as superseded) or close the phase with progress --done and start.")
    data["topics"] = listed
    if done:
        data["state"] = "done"
    return save(storage, "tasks", data)


def start(storage, address, title, body, next_step, topics=(), close_current=False):
    """Opens the task for the new phase and makes it active; optionally closes the current one."""
    from .storage import json_text

    if close_current:
        progress(storage, done=True)
    record = save(storage, "tasks", {
        "id": address, "title": title, "state": "active", "body": body,
        "milestone": "Phase started.", "next": next_step, "topics": list(topics), "attempts": [],
    })
    with storage.lock():
        storage.write("runtime/active-task.json", json_text(record["id"]))
    return record


def audit(storage):
    """Maintenance signals: task limit, mass revalidation, groups and orphans."""
    topics = repository(storage, "topics")
    tasks = repository(storage, "tasks")
    names = aliases(topics)
    views = {address: view_topic(storage, item) for address, item in topics.items()}
    live = {a for a, v in views.items() if v["effective_state"] not in {"resolved", "superseded"}}
    referenced = {names.get(t, t) for task in tasks.values() if task["state"] != "done" for t in task["topics"]}
    advice = []

    open_tasks = [task for task in tasks.values() if task["state"] != "done"]
    for task in open_tasks:
        count = len(task["topics"])
        if count >= TOPICS_WARNING:
            advice.append(f"Task {task['id']} has {count}/{TASK_TOPICS_LIMIT} topics: consolidate similar "
                          "results into a summary topic or close the phase and open another task.")
    if len(open_tasks) > 1 and storage.read_json("runtime/active-task.json") is None:
        advice.append("More than one task is open and none is active: use activate or close the old ones.")

    revalidate = {a: v["changed_files"] for a, v in views.items() if v["effective_state"] == "revalidate"}
    churn = Counter(path for paths in revalidate.values() for path in paths)
    for path, count in churn.most_common():
        if count >= CHURN_WARNING:
            advice.append(f"{count} topics in revalidation because of {path}. If the file only grows, cite it with "
                          "--append-only; if it is a general log, cite each case's result file.")
    if revalidate and len(revalidate) * 2 >= max(1, len(live)):
        advice.append(f"{len(revalidate)} of {len(live)} current topics are in revalidation: the signal "
                      "loses value. Revalidate or replace the ones that no longer reflect the project.")

    groups = Counter(str(PurePosixPath(a).parent) for a in live if "/" in a)
    for prefix, count in groups.most_common():
        if count >= GROUP_WARNING:
            advice.append(f"{count} current topics in {prefix}/: consider a summary topic and mark the "
                          "details as superseded.")

    orphans = sorted(a for a in live if a not in referenced and a != bootstrap.OVERVIEW)
    if orphans:
        advice.append(f"{len(orphans)} current topics outside any open task: link them to the task "
                      "with progress --topic or mark them as resolved or superseded.")

    shapes = {a: shape(topics[a]) for a in sorted(live)}
    for problem, text in (
        ("long", f"have more than {TOPIC_SIZE_WARNING} characters: split them by question or cite the "
                 "details' project file as evidence instead of copying them"),
        ("opening", f"do not open with a summary sentence of at most {OPENING_LIMIT} characters: start the "
                    "body with one plain sentence that describes the whole topic"),
    ):
        found = [a for a, problems in shapes.items() if problem in problems]
        if found:
            listed = ", ".join(found[:5]) + (", ..." if len(found) > 5 else "")
            advice.append(f"{len(found)} current topics {text} ({listed}).")
    misshapen = [a for a, problems in shapes.items() if problems]

    # Broad reorganization: the small day-to-day fixes are no longer enough.
    reasons = []
    if any(len(task["topics"]) >= REORGANIZE["task_topics"] for task in open_tasks):
        reasons.append("task near the topic limit")
    if len(revalidate) >= REORGANIZE["revalidate"] and len(revalidate) >= REORGANIZE["revalidate_share"] * len(live):
        reasons.append(f"{len(revalidate)} of {len(live)} topics in revalidation")
    if len(orphans) >= REORGANIZE["orphans"]:
        reasons.append(f"{len(orphans)} loose topics")
    if groups and groups.most_common(1)[0][1] >= REORGANIZE["group"]:
        prefix, count = groups.most_common(1)[0]
        reasons.append(f"{count} topics in {prefix}/")
    if len(misshapen) >= REORGANIZE["shape"]:
        reasons.append(f"{len(misshapen)} topics too long or without an opening summary")
    if len(live) >= REORGANIZE["current_topics"]:
        reasons.append(f"{len(live)} current topics")
    return {
        "open_tasks": {task["id"]: len(task["topics"]) for task in open_tasks},
        "topics": len(topics),
        "current_topics": len(live),
        "revalidate": sorted(revalidate),
        "orphans": orphans,
        "misshapen": misshapen,
        "advice": advice,
        "reorganize": bool(reasons),
        "reasons": reasons,
    }
