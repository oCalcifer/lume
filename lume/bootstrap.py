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
            raise LumeError("Estado da análise inicial inválido em memory/bootstrap.json.")
        return marker["state"]
    if any(any(storage.path(section).rglob("*.md")) for section in ("topics", "tasks")):
        return "existing"
    return "available"


def transition(storage, action):
    with storage.lock():
        state = status(storage)
        if state == "migration_pending":
            raise LumeError("Conclua a migração da memória legada antes da análise inicial. Consulte migration status.")
        if action == "begin":
            if state == "available":
                state = "in_progress"
                storage.write(MARKER, json_text({"state": state}))
            return state
        if state == "complete":
            return state
        if state != "in_progress":
            raise LumeError("Inicie a análise com bootstrap begin antes de concluí-la.")
        topics = repository(storage, "topics")
        overview = topics.get(OVERVIEW)
        if not overview or overview["state"] != "current" or not overview["evidence"]:
            raise LumeError(f"Registre {OVERVIEW} com as fontes da análise inicial.")
        validate_references(topics, repository(storage, "tasks"))
        storage.write(MARKER, json_text({"state": "complete"}))
        return "complete"
