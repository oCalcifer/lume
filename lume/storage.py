import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile


class LumeError(Exception):
    pass


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prefix_digest(path, size):
    """SHA-256 dos primeiros `size` bytes, ou None se o arquivo ficou menor."""
    hasher = hashlib.sha256()
    remaining = size
    with path.open("rb") as stream:
        while remaining:
            block = stream.read(min(remaining, 1 << 20))
            if not block:
                return None
            hasher.update(block)
            remaining -= len(block)
    return hasher.hexdigest()


def json_text(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def atomic_write(target, content, check_target):
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".lume-", delete=False, mode="wb") as stream:
        temp = Path(stream.name)
        try:
            if isinstance(content, str):
                stream.write(content.encode("utf-8"))
            else:
                shutil.copyfileobj(content, stream)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        check_target()
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


class Storage:
    def __init__(self, project):
        self.project = Path(project).resolve(strict=True)
        if not self.project.is_dir():
            raise LumeError("O projeto deve ser uma pasta.")
        self.root = self.project / "memory"

    def path(self, *parts):
        target = self.root.joinpath(*parts)
        if not target.is_relative_to(self.root) or ".." in target.parts:
            raise LumeError("Caminho fora de memory/.")
        cursor = self.project
        for part in target.relative_to(self.project).parts:
            cursor = cursor / part
            try:
                info = cursor.lstat()
            except FileNotFoundError:
                continue
            reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            if stat.S_ISLNK(info.st_mode) or reparse:
                raise LumeError(f"Link ou junção em memory/: {cursor}")
            if cursor != target and not stat.S_ISDIR(info.st_mode):
                raise LumeError(f"O caminho deve ser uma pasta: {cursor}")
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise LumeError(f"Tipo de arquivo não suportado: {cursor}")
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise LumeError(f"Arquivo com múltiplos links: {cursor}")
        return target

    def require_initialized(self):
        if not self.path("config.json").is_file():
            raise LumeError("Memória ainda não inicializada. Consulte Lume/INSTALL.md.")
        settings = self.read_json("config.json")
        if not isinstance(settings, dict) or settings.get("schema") != 1:
            raise LumeError("Versão de memory/config.json incompatível.")

    def write(self, relative, content):
        target = self.path(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target = self.path(relative)
        atomic_write(target, content, lambda: self.path(relative))

    def read_json(self, relative, default=None):
        path = self.path(relative)
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    @contextlib.contextmanager
    def lock(self):
        self.path().mkdir(exist_ok=True)
        with self.path(".lume.lock").open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def evidence(self, relative):
        path = self.evidence_path(relative)
        target = (self.project / path).resolve()
        if not target.is_relative_to(self.project):
            raise LumeError(f"Evidência fora do projeto: {relative}")
        self.evidence_path(target.relative_to(self.project).as_posix())
        return target

    @staticmethod
    def evidence_path(relative):
        path = Path(relative)
        if path.is_absolute() or path.anchor or ".." in path.parts or ":" in relative:
            raise LumeError(f"Evidência deve ser um arquivo relativo ao projeto: {relative}")
        if not path.parts or path.parts[0].casefold() in {"memory", "lume", ".git"}:
            raise LumeError(f"Evidência deve vir do projeto: {relative}")
        return path
