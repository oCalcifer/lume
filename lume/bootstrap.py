from . import migration
from .records import repository, validate_references
from .storage import LumeError, json_text


OVERVIEW = "project/overview"
MARKER = "bootstrap.json"


def status(storage):
    if any(batch["state"] == "pending" for batch in migration.status(storage)):
        return "migration_pending"
    marker = storage.read_json(MARKER)
    if marker is not None:
        if not isinstance(marker, dict) or marker.get("state") not in {"in_progress", "complete"}:
            raise LumeError("Invalid initial analysis state in memory/bootstrap.json.")
        return marker["state"]
    if any(any(storage.path(section).rglob("*.md")) for section in ("topics", "tasks")):
        return "existing"
    return "available"


def transition(storage, action):
    with storage.lock():
        state = status(storage)
        if state == "migration_pending":
            raise LumeError("Finish the legacy memory migration before the initial analysis. See migration status.")
        if action == "begin":
            if state == "available":
                state = "in_progress"
                storage.write(MARKER, json_text({"state": state}))
            return state
        if state == "complete":
            return state
        if state != "in_progress":
            raise LumeError("Start the analysis with bootstrap begin before finishing it.")
        topics = repository(storage, "topics")
        overview = topics.get(OVERVIEW)
        if not overview or overview["state"] != "current" or not overview["evidence"]:
            raise LumeError(f"Record {OVERVIEW} with the sources of the initial analysis.")
        validate_references(topics, repository(storage, "tasks"))
        storage.write(MARKER, json_text({"state": "complete"}))
        return "complete"
