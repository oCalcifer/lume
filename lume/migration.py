from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import stat

from . import records
from .storage import LumeError, digest, json_text


ARCHIVES = "history/imports"
BATCH = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{16}")


def manifests(storage):
    root = storage.path(ARCHIVES)
    for path in sorted(root.glob("*/manifest.json")):
        identifier = path.parent.name
        if BATCH.fullmatch(identifier):
            yield identifier, storage.read_json(path.relative_to(storage.root))


def status(storage):
    return [
        {"id": identifier, "archive": f"memory/{ARCHIVES}/{identifier}", "files": len(manifest["files"]),
         "state": "complete" if storage.path(ARCHIVES, identifier, "complete.json").is_file() else "pending"}
        for identifier, manifest in manifests(storage)
    ]


def plain_path(path):
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise LumeError(f"Junction or link in the migration source: {path}")
    if stat.S_ISDIR(info.st_mode):
        return False
    if stat.S_ISREG(info.st_mode):
        return True
    raise LumeError(f"Regular file or directory expected in the migration: {path}")


def walk(path, relative, skip):
    if skip(relative):
        return
    if plain_path(path):
        yield relative.as_posix(), path
    else:
        for child in sorted(path.iterdir()):
            yield from walk(child, relative / child.name, skip)


def native_config(storage):
    try:
        storage.require_initialized()
    except (LumeError, ValueError):
        return False
    return True


def native_record(storage, relative, path):
    parts = Path(relative).parts
    if len(parts) < 2 or parts[0] not in {"topics", "tasks"} or path.suffix.casefold() != ".md":
        return False
    try:
        records.read_record(storage, parts[0], path, Path(*parts[1:]).with_suffix("").as_posix())
    except (LumeError, ValueError):
        return False
    return True


def local_sources(storage):
    compatible = native_config(storage)
    native = compatible or any(
        native_record(storage, path.relative_to(storage.root), storage.path(path.relative_to(storage.root)))
        for section in ("topics", "tasks") for path in storage.path(section).rglob("*.md") if path.is_file()
    )

    def skip(path):
        name = path.as_posix()
        return (path.name in {".git", ".gitignore", ".lume.lock"} or path.name.startswith(".lume-")
                or name == ARCHIVES or (native and path.parts and path.parts[0] in {"history", "runtime"}))

    for relative, path in walk(storage.root, Path(), skip):
        path = storage.path(relative)
        parts = Path(relative).parts
        detach = relative == "config.json" or parts[0] == "runtime"
        if relative == "config.json" and compatible:
            continue
        if relative == "bootstrap.json":
            try:
                marker = storage.read_json(relative)
                if native and isinstance(marker, dict) and marker.get("state") in {"complete", "in_progress"}:
                    continue
            except ValueError:
                pass
            detach = True
        if len(parts) > 1 and parts[0] in {"tasks", "topics"} and path.suffix.casefold() == ".md":
            if native_record(storage, relative, path):
                continue
            detach = True
        # Old history may occupy the same path as Lume revisions.
        if not native and parts[0] == "history":
            detach = True
        yield relative, path, detach


def external_sources(storage, source):
    source = Path(source).absolute()
    for part in reversed((source, *source.parents)):
        plain_path(part)
    source = source.resolve(strict=True)
    lume = storage.project / "Lume"
    if (source.is_relative_to(storage.root) or storage.root.is_relative_to(source)
            or source.is_relative_to(lume) or not source.name):
        raise LumeError("Give a source file or folder outside memory/ and Lume/.")
    root = source.parent if source.is_file() else source
    yield from ((name, path, False) for name, path in walk(source, source.relative_to(root),
                lambda p: p.name == ".git"))


def archive(storage, origin, sources):
    previous = {(name, item["sha256"]): (identifier, item["detach"])
                for identifier, manifest in manifests(storage) if manifest["origin"] == origin
                for name, item in manifest["files"].items()}
    new = {}
    files = {}
    for name, path, detach in sources:
        signature = digest(path)
        saved = previous.get((name, signature))
        if saved is None or (detach and not saved[1]):
            new[name] = {"sha256": signature, "detach": detach}
        files[name] = (path, signature, detach, saved[0] if saved else None)
    identifier = None
    if new:
        data = {"origin": origin, "files": new}
        fingerprint = hashlib.sha256(json_text(data).encode("utf-8")).hexdigest()[:16]
        root = storage.path(ARCHIVES)
        existing = next((p.name for p in root.glob(f"*-{fingerprint}") if BATCH.fullmatch(p.name)), None)
        identifier = existing or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ-") + fingerprint
        for name, item in new.items():
            source = files[name][0]
            target = Path(ARCHIVES, identifier, "original", name)
            with source.open("rb") as stream:
                storage.write(target, stream)
            if digest(storage.path(target)) != item["sha256"]:
                raise LumeError(f"The source changed during the copy: {name}. Run install again.")
        storage.write(Path(ARCHIVES, identifier, "manifest.json"), json_text(data))
    for name, (source, signature, detach, saved) in files.items():
        if detach:
            archived = storage.path(ARCHIVES, identifier if name in new else saved, "original", name)
            if digest(archived) != signature or digest(storage.path(name)) != signature:
                raise LumeError(f"The source or historical copy changed: {name}. Run install again.")
            source.unlink()


def prepare(storage, source=None):
    """Runs under the installer lock. Writes the manifest before releasing reserved paths."""
    if source is not None:
        absolute = Path(source).resolve(strict=True)
        identity = hashlib.sha256(str(absolute).encode("utf-8")).hexdigest()
        archive(storage, {"external": absolute.name, "id": identity}, external_sources(storage, source))
    archive(storage, {"local": "memory"}, local_sources(storage))


def validate_plan(storage, identifier, manifest, data):
    if not isinstance(data, dict) or set(data) - {"topics", "tasks", "archive_only"}:
        raise LumeError("The plan must contain topics and tasks lists and an archive_only object.")
    archived_only = data.get("archive_only", {})
    files = manifest["files"]
    if (not isinstance(archived_only, dict) or set(archived_only) - files.keys()
            or not all(isinstance(reason, str) and reason.strip() for reason in archived_only.values())):
        raise LumeError("archive_only must list manifest files and the reason to only archive them.")
    combined = {section: records.repository(storage, section) for section in ("topics", "tasks")}
    generated = {"topics": {}, "tasks": {}}
    covered = set(archived_only)
    for section in generated:
        for entry in records.items(data, section, 10000):
            if not isinstance(entry, dict):
                raise LumeError("Each migration record must be an object.")
            sources = records.items(entry, "sources", 10000)
            if (not sources or any(not isinstance(name, str) or name not in files for name in sources)
                    or set(sources) & archived_only.keys()):
                raise LumeError("Each record must list in sources manifest files still in use.")
            covered.update(sources)
            address = records.key(entry.get("id"))
            if address in combined[section] or storage.path(section, f"{address}.md").exists():
                raise LumeError(f"Address already exists in the migration: {section}/{address}.")
            references = [f"memory/{ARCHIVES}/{identifier}/original/{name}" for name in dict.fromkeys(sources)]
            record = dict(entry)
            if section == "topics":
                record["evidence"] = records.items(entry, "evidence", 20) + [
                    {"source": f"Legacy memory: {reference}"} for reference in references
                ]
            else:
                record["body"] = records.string(entry, "body", 12000) + "\n\nLegacy memory sources\n" + "\n".join(
                    f"- `{reference}`" for reference in references
                )
            normalized = records.normalize(storage, section, record, refresh=True)
            combined[section][address] = generated[section][address] = normalized
    if missing := files.keys() - covered:
        raise LumeError("Files still without a destination in the plan: " + ", ".join(sorted(missing)))
    records.validate_references(combined["topics"], combined["tasks"])
    names = records.aliases(combined["topics"])
    for address, record in generated["topics"].items():
        records.stamp_topic(record, None, names, address)
    for record in generated["tasks"].values():
        record["topics"] = list(dict.fromkeys(names[name] for name in record["topics"]))
    return generated


def apply(storage, identifier, data=None):
    if not BATCH.fullmatch(identifier):
        raise LumeError("Invalid migration identifier. See migration status.")
    root = Path(ARCHIVES, identifier)
    with storage.lock():
        manifest = storage.read_json(root / "manifest.json")
        if manifest is None:
            raise LumeError(f"Migration does not exist: {identifier}")
        if completed := storage.read_json(root / "complete.json"):
            return completed
        for name, item in manifest["files"].items():
            if digest(storage.path(root, "original", name)) != item["sha256"]:
                raise LumeError(f"Historical copy changed: {name}")
        plan = storage.read_json(root / "plan.json")
        if plan is None:
            if data is None:
                raise LumeError("Provide the plan to validate with migration apply ID --file PLAN.json.")
            plan = {"input": data, "records": validate_plan(storage, identifier, manifest, data)}
            storage.write(root / "plan.json", json_text(plan))
        elif data is not None and data != plan["input"]:
            raise LumeError("A validated plan already exists for this migration. Resume without --file.")
        generated = plan["records"]
        combined = {section: records.repository(storage, section) for section in generated}
        pending = []
        for section, entries in generated.items():
            for address, record in entries.items():
                target = f"{section}/{records.key(address)}.md"
                content = records.record_text(record)
                path = storage.path(target)
                if not path.exists():
                    pending.append((target, content))
                elif path.read_bytes() != content.encode("utf-8"):
                    raise LumeError(f"A record conflicts with the validated plan: {target}")
                combined[section][address] = record
        records.validate_references(combined["topics"], combined["tasks"])
        for target, content in pending:
            storage.write(target, content)
        from .manage import shape, shape_warnings

        result = {"id": identifier, "state": "complete", "topics": len(generated["topics"]),
                  "tasks": len(generated["tasks"]), "archive_only": plan["input"].get("archive_only", {})}
        warnings = [text for address, record in sorted(generated["topics"].items())
                    if record["state"] not in {"superseded", "resolved"}
                    for text in shape_warnings(address, shape(record))]
        if warnings:
            result["warnings"] = warnings
        storage.write(root / "complete.json", json_text(result))
        return result
