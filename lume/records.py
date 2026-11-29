from datetime import datetime, timezone
import difflib
import hashlib
import json
import re
from pathlib import PurePosixPath

from .storage import LumeError, digest, prefix_digest


KINDS = {"fact", "estimate", "hypothesis", "decision", "constraint", "blocker", "observation"}
STATES = {"current", "conflict", "resolved", "superseded"}
TASK_STATES = {"active", "blocked", "done"}
KEY = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])$")


def key(value):
    if not isinstance(value, str) or len(value) > 180 or not all(
        KEY.fullmatch(part) and not RESERVED.fullmatch(part) for part in value.split("/")
    ):
        raise LumeError(f"Invalid address: {value!r}")
    return value


def string(data, field, maximum, default=None):
    value = data.get(field, default)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise LumeError(f"Field {field} must contain text of up to {maximum} characters.")
    return value.strip()


def items(data, field, maximum):
    value = data.get(field, [])
    if not isinstance(value, list) or len(value) > maximum:
        raise LumeError(f"Field {field} must be a list of up to {maximum} items.")
    return value


def parse_record(path):
    raw = path.read_bytes()
    lines = raw.decode("utf-8").splitlines()
    try:
        if len(lines) < 5 or lines[0] != "---":
            raise ValueError
        end = lines.index("---", 1)
        metadata = json.loads("\n".join(lines[1:end]))
        if not isinstance(metadata, dict) or lines[end + 1] != "":
            raise ValueError
    except (ValueError, IndexError) as exc:
        raise LumeError(f"Invalid Markdown record: {path}") from exc
    metadata["body"] = "\n".join(lines[end + 2:]).strip()
    metadata["revision"] = hashlib.sha256(raw).hexdigest()
    return metadata


def repository(storage, section):
    root = storage.path(section)
    records = {}
    for candidate in sorted(root.rglob("*.md")):
        path = storage.path(candidate.relative_to(storage.root))
        expected = path.relative_to(root).with_suffix("").as_posix()
        records[expected] = read_record(storage, section, path, expected)
    return records


def read_record(storage, section, path, expected):
    record = parse_record(path)
    if key(record.get("id")) != expected:
        raise LumeError(f"Address does not match the path: {path}")
    return {**normalize(storage, section, record, refresh=False), "revision": record["revision"]}


def record_text(record):
    metadata = {field: value for field, value in record.items() if field != "body"}
    return "---\n" + json.dumps(metadata, indent=2, ensure_ascii=False) + "\n---\n\n" + record["body"] + "\n"


def aliases(topics):
    names = {address: address for address in topics}
    for address, topic in topics.items():
        for alias in topic.get("aliases", []):
            if alias in names and names[alias] != address:
                raise LumeError(f"Conflicting address or alias: {alias}")
            names[alias] = address
    return names


def validate_references(topics, tasks):
    names = aliases(topics)
    broken = [(task["id"], name) for task in tasks.values() for name in task["topics"] if name not in names]
    broken += [(address, topic["superseded_by"]) for address, topic in topics.items()
               if topic.get("superseded_by") and topic["superseded_by"] not in names]
    if broken:
        raise LumeError("Invalid references: " + ", ".join(f"{task} → {name}" for task, name in broken))


def normalize(storage, section, record, refresh):
    result = {
        "id": key(record.get("id")),
        "title": string(record, "title", 160),
        "body": string(record, "body", 12000),
    }
    if section == "tasks":
        state = string(record, "state", 30)
        if state not in TASK_STATES:
            raise LumeError("Invalid task state.")
        result["state"] = state
        result["milestone"] = string(record, "milestone", 2000, "No verified milestone.")
        if state != "done" or "next" in record:
            result["next"] = string(record, "next", 1200)
        result["topics"] = list(dict.fromkeys(key(entry) for entry in items(record, "topics", 30)))
        attempts = items(record, "attempts", 15)
        result["attempts"] = [string({"attempt": value}, "attempt", 700) for value in attempts]
        return result

    kind = string(record, "kind", 30)
    state = string(record, "state", 30, "current")
    if kind not in KINDS or state not in STATES:
        raise LumeError("Invalid topic kind or state.")
    result.update(kind=kind, state=state)
    result["aliases"] = list(dict.fromkeys(key(entry) for entry in items(record, "aliases", 20)))
    result["evidence"] = []
    for item in items(record, "evidence", 20):
        if not isinstance(item, dict):
            raise LumeError("Each evidence item must be an object.")
        source = {"source": string(item, "source", 1000)}
        if "file" in item:
            source["file"] = string(item, "file", 1000)
            storage.evidence_path(source["file"])
            append_only = item.get("append_only", False)
            if not isinstance(append_only, bool):
                raise LumeError("The append_only field must be true or false.")
            fingerprint = item.get("sha256")
            size = item.get("size")
            if refresh and fingerprint is None:
                path = storage.evidence(source["file"])
                if not path.is_file():
                    raise LumeError(f"Evidence file unavailable: {source['file']}")
                fingerprint = digest(path)
                size = path.stat().st_size
            if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                raise LumeError("File evidence requires a valid SHA-256.")
            source["sha256"] = fingerprint
            if append_only:
                # File that only grows (changelog, log): the existing part is what counts.
                if type(size) is not int or size < 0:
                    raise LumeError("append_only evidence requires the recorded size in bytes.")
                source.update(append_only=True, size=size)
        result["evidence"].append(source)
    if state == "conflict" and len(result["evidence"]) < 2:
        raise LumeError("A conflict needs at least two evidence items.")
    for field in TIMESTAMPS:
        if record.get(field) is not None:
            result[field] = timestamp(record[field], field)
    if record.get("superseded_by") is not None:
        result["superseded_by"] = key(record["superseded_by"])
    return result


TIMESTAMPS = ("created_at", "updated_at", "ended_at")
HISTORY_KEEP = 30  # previous versions kept per topic


def timestamp(value, field):
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise LumeError(f"Field {field} must be an ISO 8601 date.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def stamp_topic(record, prior, names, address):
    """Dates and replacement: Lume sets the dates; the replacing record comes from the record itself."""
    moment = now()
    record["created_at"] = (prior or {}).get("created_at") or moment
    closed = record["state"] in {"superseded", "resolved"}
    was_closed = prior is not None and prior["state"] in {"superseded", "resolved"}
    unchanged = prior is not None and all(prior.get(f) == record.get(f) for f in ("title", "body", "state",
                                                                                 "superseded_by", "kind"))
    record["updated_at"] = prior.get("updated_at", moment) if unchanged else moment
    if closed:
        record["ended_at"] = prior["ended_at"] if was_closed and prior.get("ended_at") else moment
    else:
        record.pop("ended_at", None)
    successor = record.get("superseded_by")
    if successor is not None:
        if record["state"] != "superseded":
            raise LumeError("superseded_by only applies to topics in the superseded state.")
        successor = names.get(successor, successor)
        if successor == address or successor not in names:
            raise LumeError(f"Replacement topic does not exist: {successor}")
        record["superseded_by"] = successor
    return unchanged


def log_version(storage, address, prior):
    """Stores the replaced version in memory/history/<address>.jsonl (append-only, bounded)."""
    relative = f"history/{address}.jsonl"
    path = storage.path(relative)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    entry = {field: prior.get(field) for field in ("title", "kind", "state", "body", "superseded_by",
                                                   "created_at", "updated_at", "ended_at")}
    entry.update(revision=prior["revision"], replaced_at=now())
    lines.append(json.dumps(entry, ensure_ascii=False))
    storage.write(relative, "\n".join(lines[-HISTORY_KEEP:]) + "\n")


def save(storage, section, data, distinct=False):
    address = key(data.get("id"))
    with storage.lock():
        current = repository(storage, section)
        topics = current if section == "topics" else repository(storage, "topics")
        names = aliases(topics)
        if section == "topics":
            address = names.get(address, address)
        prior = current.get(address)
        if (prior is None and data.get("revision") is not None) or (
            prior is not None and data.get("revision") != prior["revision"]
        ):
            raise LumeError(f"Revision mismatch for {address}. Read the record before updating.")
        record = normalize(storage, section, {**data, "id": address}, refresh=True)
        unchanged = True
        if section == "topics":
            unchanged = stamp_topic(record, prior, names, address)
            aliases({**topics, address: record})
            if prior is None and not distinct:
                parent = PurePosixPath(address).parent
                candidates = [
                    name for name, other in topics.items()
                    if other["title"].casefold() == record["title"].casefold()
                    or (PurePosixPath(name).parent == parent
                        and difflib.SequenceMatcher(None, name, address).ratio() >= 0.86)
                ]
                if candidates:
                    raise LumeError("Possible duplicate: " + ", ".join(candidates)
                                    + ". Reuse the address or use --distinct for a different aspect.")
        else:
            missing = [entry for entry in record["topics"] if entry not in names]
            if missing:
                raise LumeError("Assuntos inexistentes: " + ", ".join(missing))
            record["topics"] = list(dict.fromkeys(names[entry] for entry in record["topics"]))
        if section == "topics" and prior is not None and not unchanged:
            log_version(storage, address, prior)
        storage.write(f"{section}/{address}.md", record_text(record))
        return parse_record(storage.path(f"{section}/{address}.md"))


def freshness(storage, record):
    state = record["state"]
    if state != "current":
        return state, []
    changed = []
    for source in record.get("evidence", []):
        if "file" not in source:
            continue
        try:
            path = storage.evidence(source["file"])
            if source.get("append_only"):
                if prefix_digest(path, source["size"]) == source["sha256"]:
                    continue
            elif digest(path) == source["sha256"]:
                continue
        except (LumeError, OSError, RuntimeError):
            pass
        changed.append(source["file"])
    return ("revalidate" if changed else state), changed


def view_topic(storage, record):
    state, changed = freshness(storage, record)
    return {**record, "effective_state": state, "changed_files": changed}
