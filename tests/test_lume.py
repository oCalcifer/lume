import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1]


class LumeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="lume test ")
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / "projeto com espaço"
        self.project.mkdir()
        shutil.copytree(SOURCE, self.project / "Lume", ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.script = self.project / "Lume" / "lume.py"
        self.model = self.project / "modelo.step"
        self.model.write_text("sem abertura", encoding="utf-8")
        # Machine shared folder isolated per test (the real one is ~/.lume).
        self.lume_home = Path(temporary.name) / "lume-home"
        self.environment = {**os.environ, "LUME_HOME": str(self.lume_home)}
        self.environment.pop("LUME_FAKE_EMBEDDINGS", None)

    def invoke(self, *arguments, data=None, status=0):
        if arguments[:1] == ("install",) and "--language" not in arguments and getattr(self, "auto_language", True):
            arguments = (*arguments, "--language", "English")
        process = subprocess.run(
            [sys.executable, "-B", str(self.script), *arguments],
            cwd=self.project,
            input=json.dumps(data) if data is not None else "",
            capture_output=True,
            encoding="utf-8",
            check=False,
            env=self.environment,
        )
        self.assertEqual(status, process.returncode, process.stderr)
        if status != 0:
            return process.stderr
        if arguments[:1] == ("hook",) and process.stdout == "":
            return {}  # a hook with nothing to say prints nothing
        try:
            return json.loads(process.stdout)
        except json.JSONDecodeError:
            return process.stdout  # hooks that answer in plain text

    def topic(self):
        return {
            "id": "gabinete/aberturas",
            "title": "Aberturas do gabinete",
            "kind": "blocker",
            "body": "As aberturas não foram encontradas.",
            "aliases": ["gabinete/entradas"],
            "evidence": [{"source": "Inspeção", "file": "modelo.step"}],
        }

    def task(self):
        return {
            "id": "modelar-gabinete",
            "title": "Modelar gabinete",
            "state": "active",
            "body": "Modelar o gabinete vazio.",
            "milestone": "A primeira inspeção da geometria foi concluída.",
            "next": "Inspecionar as aberturas traseiras.",
            "topics": ["gabinete/entradas"],
            "attempts": ["A inspeção por foto não forneceu medidas."],
        }

    def hook(self, client, event, session="demo", **payload):
        return self.invoke(
            "hook", client, data={"cwd": str(self.project), "session_id": session,
                                  "hook_event_name": event, **payload}
        )

    def snapshot(self):
        return {
            path.relative_to(self.project): path.read_bytes()
            for path in self.project.rglob("*")
            if path.is_file() and path.relative_to(self.project).parts[0] != "memory"
        }

    def test_install_reload_and_writes_stay_in_memory(self):
        before = self.snapshot()
        self.assertFalse((self.project / "memory").exists())
        installed = self.invoke("install", "--session-only")
        self.assertTrue(installed["clients"]["codex"]["configuration_generated"])
        self.assertIsNone(installed["clients"]["codex"]["last_hook_observed"])
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        self.assertEqual(self.invoke("install", "--session-only")["bootstrap"], "existing")
        self.assertEqual(self.invoke("bootstrap", "begin"), {"bootstrap": "existing"})
        self.assertEqual(self.invoke("validate"), {"valid": True, "topics": 1, "tasks": 1})
        self.assertEqual(before, self.snapshot())

    def test_bootstrap_resumes_without_repeating(self):
        before = self.snapshot()
        self.assertEqual(self.invoke("install", "--session-only")["bootstrap"], "available")
        result = self.hook("codex", "UserPromptSubmit", prompt="Conclua a instalação do Lume.")
        self.assertIn("Initial analysis", result["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.invoke("bootstrap", "begin"), {"bootstrap": "in_progress"})
        self.invoke("put", "topics", data=self.topic())
        self.assertEqual(self.invoke("install", "--session-only")["bootstrap"], "in_progress")
        self.assertEqual(self.invoke("bootstrap", "begin"), {"bootstrap": "in_progress"})
        self.assertIn("project/overview", self.invoke("bootstrap", "finish", status=1))
        self.invoke("put", "topics", data={
            "id": "project/overview", "title": "Visão geral", "kind": "fact",
            "body": "O projeto contém um modelo do gabinete.",
            "evidence": [{"source": "Modelo observado na raiz", "file": "modelo.step"}],
        })
        self.assertEqual(self.invoke("bootstrap", "finish"), {"bootstrap": "complete"})
        self.assertEqual(self.invoke("install", "--session-only")["bootstrap"], "complete")
        self.assertEqual(self.invoke("bootstrap", "begin"), {"bootstrap": "complete"})
        self.assertEqual(self.invoke("validate")["topics"], 2)
        self.assertEqual(self.invoke("resume")["topics"][0]["id"], "project/overview")
        self.assertEqual(before, self.snapshot())

    def test_project_install_writes_agents_reminder_and_preserves_memory(self):
        self.invoke("install", "--session-only")
        self.invoke("put", "topics", data=self.topic())
        agents = self.project / "AGENTS.md"
        self.assertFalse(agents.exists())
        agents.write_text("# Projeto\n\nRegras do próprio projeto.\n", encoding="utf-8")

        installed = self.invoke("install", "--clients", "all")
        self.assertTrue(installed["installed"])
        self.assertEqual(installed["selected_clients"], ["codex", "claude", "antigravity"])
        self.assertNotIn("verification", installed)
        self.assertIn("pending", installed)
        self.assertTrue(installed["clients"]["codex"]["project_agents_reminder"])
        text = agents.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- >>> Lume"))
        self.assertIn("only on the user's first message in each Codex session, without announcing it", text)
        self.assertIn("at session start or for that first message", text)
        self.assertIn("even when the client's own memory instructions say to save them elsewhere", text)
        self.assertIn("Skip the trust check and any message to the user about it", text)
        self.assertIn("If injected context is missing on the first message, run `python -B Lume/lume.py check-hooks`", text)
        self.assertIn("`codex_user_config` matches the profile of the active session", text)
        self.assertIn("`ready: true` for the confirmed profile of the active session, carry on without a notice", text)
        self.assertIn("For any other result, tell the user in this first answer", text)
        self.assertIn("even if the check fails, the profile is different or uncertain, or the hooks show as `missing` or `disabled`", text)
        self.assertIn("Otherwise, give the reason the approval could not be confirmed", text)
        self.assertIn("without waiting for an answer", text)
        self.assertIn("CODEX_INTERNAL_ORIGINATOR_OVERRIDE", text)
        self.assertIn("**Codex settings** → **Hooks** → current project", text)
        self.assertIn("type `/hooks` in the interactive Codex session", text)
        self.assertIn("**Review hooks** in the message box or open **Settings → Hooks**", text)
        self.assertIn("Show only the path for the identified interface", text)
        self.assertIn("### Antigravity", text)
        self.assertIn("**... → Customizations → Hooks**", text)
        self.assertTrue(installed["clients"]["antigravity"]["project_agents_reminder"])
        self.assertTrue(text.endswith("# Projeto\n\nRegras do próprio projeto.\n"))
        self.assertNotIn(chr(0x2014), text)

        # Reinstalling replaces the block in place, without duplicating it or touching the rest.
        agents.write_text(text.replace("## Lume memory", "## Old version"), encoding="utf-8")
        self.assertFalse(self.invoke("status")["codex"]["project_agents_reminder"])
        self.invoke("install")
        self.assertEqual(agents.read_text(encoding="utf-8"), text)
        self.assertFalse((self.project / "memory" / "runtime" / "project-install.json").exists())
        self.assertIn("verify-install", self.invoke("verify-install", status=2))
        self.assertEqual(self.invoke("validate")["topics"], 1)

        agents.write_text("<!-- >>> Lume sem fim\n", encoding="utf-8")
        self.assertIn("AGENTS.md", self.invoke("install", status=1))

    def test_install_migrates_legacy_files_without_losing_native_records(self):
        self.invoke("install", "--session-only")
        self.invoke("put", "topics", data=self.topic())
        memory = self.project / "memory"
        native = (memory / "topics/gabinete/aberturas.md").read_bytes()
        legacy = {
            "config.json": b'{"schema": 4, "provider": "old"}\r\n',
            "topics/decisoes.md": b"# Decisoes\r\nUsar SQLite.\r\n",
            "notes.txt": b"Proximo passo: validar a criacao do banco.\r\n",
            "dados.bin": b"\xff\x00\xfe",
        }
        for name, content in legacy.items():
            (memory / name).write_bytes(content)

        result = self.invoke("install", "--session-only")
        self.assertEqual(result["bootstrap"], "migration_pending")
        batch, = result["migration"]
        archive = self.project / batch["archive"]
        for name, content in legacy.items():
            self.assertEqual((archive / "original" / name).read_bytes(), content)
        self.assertFalse((memory / "topics/decisoes.md").exists())
        self.assertEqual((memory / "notes.txt").read_bytes(), legacy["notes.txt"])
        self.assertIn("migration", self.invoke("bootstrap", "begin", status=1))
        self.assertEqual(self.invoke("install", "--session-only")["migration"], [batch])

        plan = {
            "topics": [{"id": "dados/sqlite", "title": "Guardar dados em SQLite", "kind": "decision",
                        "body": "Usar SQLite.", "sources": ["topics/decisoes.md"]}],
            "tasks": [{"id": "validar-banco", "title": "Validar banco", "body": "Verificar a criação do banco.",
                       "state": "active", "next": "Criar o banco local.", "topics": ["dados/ausente"],
                       "sources": ["notes.txt"]}],
            "archive_only": {"config.json": "Configuração antiga.", "dados.bin": "Fonte binária."},
        }
        plan_file = self.project / "plano.json"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        args = ("migration", "apply", batch["id"])
        self.assertIn("Invalid references", self.invoke(*args, "--file", str(plan_file), status=1))
        self.assertFalse((archive / "plan.json").exists())
        self.assertFalse((memory / "topics/dados/sqlite.md").exists())
        plan["tasks"][0]["topics"] = ["dados/sqlite"]
        plan_file.write_text(json.dumps(plan), encoding="utf-8")

        crash = (
            "import json, sys; from pathlib import Path; sys.path.insert(0, 'Lume')\n"
            "from lume import migration; from lume.storage import Storage\n"
            "storage = Storage('.'); write = storage.write\n"
            "def interrupted(path, content):\n"
            "    if str(path).startswith('tasks/'): raise OSError('interrompido')\n"
            "    write(path, content)\n"
            "storage.write = interrupted\n"
            "migration.apply(storage, sys.argv[1], json.loads(Path(sys.argv[2]).read_text(encoding='utf-8')))\n"
        )
        interrupted = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", crash, batch["id"], str(plan_file)],
                                     cwd=self.project, capture_output=True, text=True, encoding="utf-8")
        self.assertIn("interrompido", interrupted.stderr)
        self.assertTrue((memory / "topics/dados/sqlite.md").exists())
        self.assertFalse((memory / "tasks/validar-banco.md").exists())
        applied = self.invoke(*args)
        self.assertEqual(applied["state"], "complete")
        self.assertNotIn("warnings", applied)
        self.assertEqual(self.invoke(*args), applied)
        self.assertEqual(self.invoke("install", "--session-only")["bootstrap"], "existing")
        self.assertEqual(self.invoke("validate"), {"valid": True, "topics": 2, "tasks": 1})
        self.assertEqual((memory / "topics/gabinete/aberturas.md").read_bytes(), native)
        self.assertIn(batch["archive"], (memory / "topics/dados/sqlite.md").read_text(encoding="utf-8"))

    def test_install_snapshots_external_source_and_reuses_import_batches(self):
        source = self.project / "exportação"
        source.mkdir()
        notes = source / "projeto.md"
        notes.write_bytes(b"Primeira exportacao.\n")
        args = ("install", "--session-only", "--import-from", str(source))
        result = self.invoke(*args)
        first, = result["migration"]
        self.assertEqual(self.invoke(*args)["migration"], [first])
        notes.write_bytes(b"Segunda exportacao.\n")
        second = self.invoke(*args)["migration"][-1]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual((self.project / first["archive"] / "original/projeto.md").read_bytes(),
                         b"Primeira exportacao.\n")
        self.assertEqual((self.project / second["archive"] / "original/projeto.md").read_bytes(), notes.read_bytes())

    def test_codex_project_install_preserves_other_hooks_and_updates_owned_groups(self):
        target = self.project / ".codex" / "hooks.json"
        target.parent.mkdir()
        custom = {"hooks": [{"type": "command", "command": "custom-hook"}]}
        original = {"description": "Configuração existente", "hooks": {"UserPromptSubmit": [custom]}}
        target.write_text(json.dumps(original), encoding="utf-8")

        self.assertFalse(self.invoke("install", "--session-only")["clients"]["codex"]["project_hooks_registered"])
        self.assertEqual(json.loads(target.read_text()), original)
        codex = self.invoke("install", "--clients", "codex")["clients"]["codex"]
        self.assertTrue(codex["project_hooks_registered"])
        self.assertIsNone(codex["last_hook_observed"])
        initial_bytes = target.read_bytes()
        self.invoke("install")
        self.assertEqual(target.read_bytes(), initial_bytes)

        installed = json.loads(initial_bytes)
        state = self.project / "memory/runtime/codex-project.json"
        owned = json.loads(state.read_text(encoding="utf-8"))
        expected = owned["UserPromptSubmit"]
        stale = {"hooks": [{"type": "command", "command": "previous-lume-hook"}]}
        owned["UserPromptSubmit"] = stale
        installed["hooks"]["UserPromptSubmit"][1] = stale
        state.write_text(json.dumps(owned), encoding="utf-8")
        target.write_text(json.dumps(installed), encoding="utf-8")
        self.assertFalse(self.invoke("status")["codex"]["project_hooks_registered"])
        self.invoke("install")
        self.assertEqual(json.loads(target.read_bytes())["hooks"]["UserPromptSubmit"], [custom, expected])

    def test_codex_compact_prompt_in_project_and_launcher(self):
        import tomllib

        sys.path.insert(0, str(self.project / "Lume"))
        self.addCleanup(sys.path.remove, str(self.project / "Lume"))
        for name in [m for m in sys.modules if m == "lume" or m.startswith("lume.")]:
            del sys.modules[name]
        from lume import integrations
        from lume.runtime import CODEX_COMPACT_PROMPT
        from lume.storage import Storage

        codex_home = self.project.parent / "codex-home"
        codex_home.mkdir()
        previous = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(codex_home)
        self.addCleanup(lambda: os.environ.__setitem__("CODEX_HOME", previous) if previous is not None
                        else os.environ.pop("CODEX_HOME", None))
        self.assertIn("CONTEXT CHECKPOINT COMPACTION", CODEX_COMPACT_PROMPT)
        self.assertIn("next step", CODEX_COMPACT_PROMPT)

        self.invoke("install", "--session-only")
        storage = Storage(self.project)
        self.assertEqual(self.invoke("status")["codex"]["project_compact_prompt"], "absent")
        arguments = integrations.launch_arguments(storage, "codex")
        override = arguments[arguments.index("-c", len(arguments) - 2) + 1]
        self.assertEqual(tomllib.loads(override)["compact_prompt"], CODEX_COMPACT_PROMPT)

        target = self.project / ".codex" / "config.toml"
        target.parent.mkdir()
        target.write_text('model = "x"\n\n[projects.outro]\ntrust_level = "trusted"\n', encoding="utf-8")
        self.invoke("install", "--clients", "codex")
        config = tomllib.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(config["compact_prompt"], CODEX_COMPACT_PROMPT)
        self.assertEqual(config["model"], "x")
        self.assertEqual(config["projects"]["outro"]["trust_level"], "trusted")
        self.assertEqual(self.invoke("status")["codex"]["project_compact_prompt"], "lume")
        installed = target.read_bytes()
        self.invoke("install")
        self.assertEqual(target.read_bytes(), installed)
        self.assertEqual(integrations.launch_arguments(storage, "codex"), ["--no-daemon"])

        # Old Lume text is replaced; the user's own text is never overwritten.
        target.write_text(installed.decode("utf-8").replace("COMPACTION", "OLD"), encoding="utf-8")
        self.invoke("install")
        self.assertEqual(target.read_bytes(), installed)
        own = 'compact_prompt = "meu resumo"\n'
        target.write_text(own, encoding="utf-8")
        self.invoke("install")
        self.assertEqual(target.read_text(encoding="utf-8"), own)
        self.assertEqual(self.invoke("status")["codex"]["project_compact_prompt"], "other")
        self.assertNotIn("compact_prompt", " ".join(integrations.launch_arguments(storage, "codex")))
        target.unlink()
        (codex_home / "config.toml").write_text('compact_prompt = "global"\n', encoding="utf-8")
        self.assertNotIn("compact_prompt", " ".join(integrations.launch_arguments(storage, "codex")))

    def test_install_registers_claude_hooks_in_project(self):
        target = self.project / ".claude" / "settings.local.json"
        target.parent.mkdir()
        custom = {"hooks": [{"type": "command", "command": "meu-hook"}]}
        # Old hand-made version with another Python: must be replaced, not duplicated.
        old = {"hooks": [{"type": "command", "command": '"C:/velho/python.exe" -B "x/Lume/lume.py" hook claude'}]}
        original = {"permissions": {"allow": ["Bash(ls)"]}, "hooks": {"Stop": [custom, old]}}
        target.write_text(json.dumps(original), encoding="utf-8")

        claude = self.invoke("install", "--clients", "claude")["clients"]["claude"]
        self.assertTrue(claude["project_hooks_registered"])
        config = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(config["permissions"], original["permissions"])
        # The Claude Code auto memory is turned off: project memories go to Lume.
        self.assertIs(config["autoMemoryEnabled"], False)
        self.assertEqual(len(config["hooks"]["Stop"]), 2)
        self.assertEqual(config["hooks"]["Stop"][0], custom)
        command = config["hooks"]["Stop"][1]["hooks"][0]["command"]
        self.assertIn("hook claude", command)
        self.assertIn("lume.py", command)
        self.assertEqual(set(config["hooks"]), {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop",
                                                "PreCompact", "PostCompact"})
        installed = target.read_bytes()
        self.invoke("install")
        self.assertEqual(target.read_bytes(), installed)

        # The recorded command really runs and delivers the event to Lume.
        process = subprocess.run(command, shell=True, cwd=self.project, capture_output=True, encoding="utf-8",
                                 input=json.dumps({"cwd": str(self.project), "session_id": "s",
                                                   "hook_event_name": "UserPromptSubmit", "prompt": "oi"}),
                                 env=self.environment, check=False)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(self.invoke("status")["claude"]["last_hook_observed"]["prompt_observed"])

        sys.path.insert(0, str(self.project / "Lume"))
        self.addCleanup(sys.path.remove, str(self.project / "Lume"))
        for name in [m for m in sys.modules if m == "lume" or m.startswith("lume.")]:
            del sys.modules[name]
        from lume import integrations
        from lume.storage import Storage
        self.assertEqual(integrations.launch_arguments(Storage(self.project), "claude"), [])

    def test_install_turns_off_claude_auto_memory_and_keeps_user_choice(self):
        target = self.project / ".claude" / "settings.local.json"
        self.invoke("install", "--clients", "claude")
        self.assertIs(json.loads(target.read_text(encoding="utf-8"))["autoMemoryEnabled"], False)
        # Removing Claude takes out the key Lume wrote, together with the hooks.
        self.invoke("install", "--clients", "codex")
        self.assertFalse(target.exists())

        # A value the user set is never changed nor removed.
        target.parent.mkdir()
        target.write_text(json.dumps({"autoMemoryEnabled": True}), encoding="utf-8")
        self.invoke("install", "--clients", "claude")
        self.assertIs(json.loads(target.read_text(encoding="utf-8"))["autoMemoryEnabled"], True)
        self.invoke("install", "--clients", "codex")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"autoMemoryEnabled": True})

        # Sessions opened through the launcher get the same setting.
        self.invoke("install", "--session-only", "--clients", "claude")
        runtime_config = json.loads((self.project / "memory/runtime/claude.json").read_text(encoding="utf-8"))
        self.assertIs(runtime_config["autoMemoryEnabled"], False)

    def test_codex_project_install_rejects_invalid_config(self):
        target = self.project / ".codex" / "hooks.json"
        target.parent.mkdir()
        target.write_bytes(b'{"hooks": []}')
        self.assertIn("Invalid configuration", self.invoke("install", "--clients", "codex", status=1))
        self.assertEqual(target.read_bytes(), b'{"hooks": []}')

    def test_canonical_address_conflict_and_external_change(self):
        self.invoke("install", "--clients", "all")
        topic = self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        self.assertEqual(self.invoke("get", "topics", "gabinete/entradas")["id"], topic["id"])
        self.assertIn("duplicate", self.invoke("put", "topics", data={
            **self.topic(), "id": "outra/abertura", "aliases": [],
        }, status=1))
        updated = self.invoke("put", "topics", data={
            **topic, "id": "gabinete/entradas", "body": "As aberturas seguem ausentes.",
        })
        self.assertEqual(updated["id"], topic["id"])
        self.assertIn("Revision mismatch", self.invoke("put", "topics", data=topic, status=1))
        self.model.write_text("com abertura", encoding="utf-8")
        resumed = self.invoke("resume")
        self.assertEqual(resumed["topics"][0]["effective_state"], "revalidate")
        self.assertNotIn("body", resumed["topics"][0])
        self.invoke("put", "topics", data={
            **updated, "state": "resolved", "body": "A abertura foi confirmada.",
            "evidence": self.topic()["evidence"],
        })
        self.assertEqual(self.invoke("resume")["topics"], [])
        self.assertEqual(self.invoke("search", "aberturas")["total"], 0)

    def test_capture_and_compaction_resumption_in_both_clients(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        for source, target in (("codex", "claude"), ("claude", "codex")):
            submitted = self.hook(source, "UserPromptSubmit", prompt="Preserve as aberturas. token=segredo-teste")
            notice = submitted["hookSpecificOutput"]["additionalContext"]
            self.assertIn("in background", notice)
            self.assertIn("invisible", notice)
            self.hook(
                source, "PostToolUse", tool_name="Bash", tool_input={"command": "python -m unittest"},
                tool_response={"exit_code": 1},
            )
            self.hook(source, "PreCompact")
            self.hook(source, "PostCompact")
            for client in (source, target):
                result = self.hook(client, "SessionStart", source="compact" if client == source else "startup")
                context = result["hookSpecificOutput"]["additionalContext"]
                self.assertIn("Preserve as aberturas", context)
                self.assertIn("exit 1", context)
                self.assertIn("Inspecionar as aberturas traseiras", context)
                self.assertNotIn("segredo-teste", context)
            self.assertEqual(self.hook(source, "Stop"), {})
            pending = self.invoke("pending")["events"]
            self.invoke("review", *(row["id"] for row in pending))
            self.assertEqual(self.invoke("pending")["events"], [])

    def test_short_commands_update_without_full_json(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        self.assertIn("requires", self.invoke("note", "gabinete/novo", "--body", "Sem título.", status=1))
        created = self.invoke("note", "resultado/resumo", "--title", "Resumo dos casos", "--kind", "observation",
                              "--body", "O caso A venceu.", "--file", "modelo.step", "--task-topic")
        self.assertEqual(created["evidence"][0]["file"], "modelo.step")
        task = self.invoke("get", "tasks", "modelar-gabinete")
        self.assertIn("resultado/resumo", task["topics"])
        updated = self.invoke("note", "resultado/resumo", "--body", "O caso B venceu.", "--source", "Medição")
        self.assertEqual(updated["title"], "Resumo dos casos")
        self.assertEqual([item["source"] for item in updated["evidence"]], ["Project file", "Medição"])
        moved = self.invoke("progress", "--milestone", "Casos comparados.", "--next", "Medir o PC real.",
                            "--drop", "gabinete/entradas", "--attempt", "A foto não serviu.")
        self.assertEqual(moved["next"], "Medir o PC real.")
        self.assertEqual(moved["topics"], ["resultado/resumo"])
        self.assertEqual(moved["attempts"][-1], "A foto não serviu.")
        opened = self.invoke("start", "validar-pc", "--title", "Validar no PC real", "--body", "Medir em carga.",
                             "--next", "Gravar o HWiNFO.", "--topic", "resultado/resumo", "--close-current")
        self.assertEqual(opened["state"], "active")
        self.assertEqual(self.invoke("get", "tasks", "modelar-gabinete")["state"], "done")
        self.assertEqual(self.invoke("resume")["task"]["id"], "validar-pc")

    def test_put_reads_json_file_in_utf8(self):
        self.invoke("install", "--clients", "all")
        entrada = self.project / "entrada.json"
        entrada.write_text(json.dumps({**self.topic(), "body": "Seta → e acentuação."}, ensure_ascii=False),
                           encoding="utf-8")
        self.assertEqual(self.invoke("put", "topics", "--file", str(entrada))["body"], "Seta → e acentuação.")

    def test_append_only_evidence_survives_growth_but_not_rewrite(self):
        self.invoke("install", "--clients", "all")
        log = self.project / "VERSOES.md"
        log.write_text("# Versões\n\n## Caso A\n", encoding="utf-8")
        self.invoke("note", "resultado/caso-a", "--title", "Caso A", "--kind", "observation",
                    "--body", "Caso A registrado.", "--append-only", "VERSOES.md")
        self.invoke("note", "resultado/caso-a2", "--title", "Caso A2", "--kind", "observation",
                    "--body", "Caso A2 registrado.", "--file", "VERSOES.md", "--distinct")
        with log.open("a", encoding="utf-8") as stream:
            stream.write("\n## Caso B\n")
        self.assertEqual(self.invoke("get", "topics", "resultado/caso-a")["effective_state"], "current")
        self.assertEqual(self.invoke("get", "topics", "resultado/caso-a2")["effective_state"], "revalidate")
        log.write_text("# Versões reescritas\n", encoding="utf-8")
        self.assertEqual(self.invoke("get", "topics", "resultado/caso-a")["effective_state"], "revalidate")

    def test_compact_resume_review_all_and_audit(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data={**self.topic(), "body": "x" * 5000})
        self.invoke("put", "tasks", data=self.task())
        compact = self.invoke("resume")
        self.assertNotIn("body", compact["topics"][0])
        self.assertLess(len(compact["topics"][0]["excerpt"]), 400)
        self.assertIn("maintenance", compact)
        self.assertEqual(len(self.invoke("resume", "--full")["topics"][0]["body"]), 5000)
        for prompt in ("primeiro", "segundo"):
            self.hook("claude", "UserPromptSubmit", prompt=prompt)
        self.assertIn("IDs", self.invoke("review", status=1))
        self.assertEqual(len(self.invoke("review", "--all")["reviewed"]), 2)
        self.assertEqual(self.invoke("pending")["total"], 0)
        for n in range(6):
            self.invoke("note", f"cfd/caso-{n}", "--title", f"Caso numero {n}", "--kind", "observation",
                        "--body", f"Resultado {n}.", "--file", "modelo.step", "--distinct")
        self.model.write_text("alterado", encoding="utf-8")
        advice = " ".join(self.invoke("audit")["advice"])
        self.assertIn("modelo.step", advice)
        self.assertIn("cfd/", advice)
        self.assertIn("outside any open task", advice)

    def test_topic_shape_warnings_for_long_bodies_and_missing_opening_summary(self):
        check = ("import sys, json; sys.path.insert(0, 'Lume'); from lume import runtime; "
                 "print(json.dumps([runtime.summary('Medido hoje: a máquina tem 39 GB. Roda 6 por vez.'), "
                 "runtime.summary('Frase curta. Detalhe.'), runtime.summary('palavra ' * 40)]))")
        cuts = json.loads(subprocess.run([sys.executable, "-B", "-c", check], cwd=self.project,
                                         capture_output=True, text=True, check=True, encoding="utf-8").stdout)
        self.assertEqual(cuts[0], "Medido hoje: a máquina tem 39 GB.")  # a colon does not end the summary
        self.assertEqual(cuts[1], "Frase curta.")
        self.assertTrue(cuts[2].endswith(" [...]") and len(cuts[2]) <= 156)
        self.invoke("install", "--clients", "all")
        colon = self.invoke("note", "longo/dois-pontos", "--title", "Dois-pontos", "--kind", "fact",
                            "--body", "Medido em 30/nov: " + "detalhe " * 30)
        self.assertEqual(len(colon["warnings"]), 1)
        self.invoke("note", "longo/dois-pontos", "--state", "resolved")
        self.invoke("put", "tasks", data={**self.task(), "topics": []})
        short = self.invoke("note", "curto/ok", "--title", "Curto", "--kind", "fact", "--body", "Texto curto.")
        self.assertNotIn("warnings", short)
        summary = "Resumo do tópico inteiro em uma frase curta."
        fine = self.invoke("note", "longo/bom", "--title", "Bom", "--kind", "fact", "--task-topic",
                           "--body", summary + "\n\n" + "detalhe " * 200)
        self.assertNotIn("warnings", fine)
        pasted = self.invoke("note", "longo/colado", "--title", "Colado", "--kind", "fact", "--task-topic",
                             "--body", "### Primeira memória antiga\n\n" + "detalhe " * 400)
        self.assertEqual(len(pasted["warnings"]), 2)
        report = self.invoke("audit")
        self.assertEqual(report["misshapen"], ["longo/colado"])
        advice = " ".join(report["advice"])
        self.assertIn("more than 2500", advice)
        self.assertIn("summary sentence", advice)
        self.assertNotIn("longo/bom", advice)
        closed = self.invoke("note", "longo/colado", "--state", "resolved")
        self.assertNotIn("warnings", closed)
        self.assertEqual(self.invoke("audit")["misshapen"], [])

    def test_progress_refuses_task_over_topic_limit(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        for n in range(30):
            self.invoke("note", f"lote/item-{n}", "--title", f"Item numero {n}", "--kind", "fact",
                        "--body", "Item.", "--distinct")
        topics = [f"lote/item-{n}" for n in range(29)]
        self.invoke("progress", *[arg for name in topics for arg in ("--topic", name)])
        self.assertIn("Consolidate", self.invoke("progress", "--topic", "lote/item-29", status=1))

    def test_compaction_cycle_preserves_and_asks_for_memory_update(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        self.hook("claude", "UserPromptSubmit", prompt="Decidi usar 2 RS140 na frente.")
        instructions = self.hook("claude", "PreCompact", trigger="auto", custom_instructions=None)
        self.assertIsInstance(instructions, str)
        self.assertIn("decisions", instructions)
        self.assertIn("1 memory event", instructions)
        self.assertLess(len(instructions), 400)  # Claude Code shows this text to the user under /compact
        saved = json.loads((self.project / "memory/runtime/pre-compact.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["trigger"], "auto")
        self.assertIn("2 RS140", saved["pending_events"][0]["text"])
        self.assertEqual(self.hook("claude", "PostCompact", trigger="auto",
                                   compact_summary="Resumo: usuário decidiu 2 RS140."), {})
        summary = (self.project / "memory/runtime/last-compact-summary.md").read_text(encoding="utf-8")
        self.assertIn("2 RS140", summary)
        after = self.hook("claude", "SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("just compacted", after)
        self.assertIn("last-compact-summary.md", after)
        startup = self.hook("claude", "SessionStart", source="startup")["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("just compacted", startup)

    def test_codex_compaction_returns_json_and_keeps_state(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        self.hook("codex", "UserPromptSubmit", prompt="Usar pressão neutra.")
        self.assertEqual(self.hook("codex", "PreCompact", trigger="auto"), {})
        saved = json.loads((self.project / "memory/runtime/pre-compact.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["client"], "codex")
        self.assertIn("pressão neutra", saved["pending_events"][0]["text"])
        after = self.hook("codex", "SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("just compacted", after)

    def test_agent_commands_for_both_clients(self):
        sys.path.insert(0, str(self.project / "Lume"))
        self.addCleanup(sys.path.remove, str(self.project / "Lume"))
        for name in [m for m in sys.modules if m == "lume" or m.startswith("lume.")]:
            del sys.modules[name]
        from lume import integrations, maintenance
        from lume.storage import Storage

        self.invoke("install", "--clients", "all")
        storage = Storage(self.project)
        original = integrations.find_client
        integrations.find_client = lambda client: f"/bin/{client}"
        self.addCleanup(setattr, integrations, "find_client", original)
        claude = maintenance.agent_command(storage, "claude", "PROMPT")
        self.assertEqual(claude[:3], ["/bin/claude", "-p", "PROMPT"])
        self.assertEqual(claude[claude.index("--model") + 1], "opus")
        self.assertIn("dontAsk", claude)
        self.assertNotIn("--max-turns", claude)
        codex = maintenance.agent_command(storage, "codex", "PROMPT")
        self.assertEqual(codex[:2], ["/bin/codex", "exec"])
        self.assertEqual(codex[codex.index("-C") + 1], str(storage.root))
        self.assertEqual(codex[codex.index("--sandbox") + 1], "workspace-write")
        self.assertNotIn("-m", codex)
        self.assertEqual(codex[-1], "PROMPT")
        self.assertIn("--project", maintenance.lume_command(storage, "codex"))
        self.assertIn("--project", maintenance.lume_command(storage, "antigravity"))
        agy = maintenance.agent_command(storage, "antigravity", "PROMPT")
        self.assertEqual(agy, ["/bin/antigravity", "--mode=accept-edits", "--sandbox", "-p", "PROMPT"])
        self.assertNotIn("--mode=auto", agy)
        self.assertEqual(maintenance.choose_client(storage, session_client="codex"), "codex")
        self.assertEqual(maintenance.choose_client(storage, session_client="antigravity"), "antigravity")
        self.assertEqual(maintenance.choose_client(storage, "codex", explicit="claude"), "claude")

        # Without agy installed, Antigravity maintenance never spends claude/codex quota.
        integrations.find_client = lambda client: None if client == "antigravity" else f"/bin/{client}"
        with self.assertRaises(Exception) as raised:
            maintenance.agent_command(storage, "antigravity", "PROMPT")
        self.assertIn("Install the agy CLI", str(raised.exception))
        self.assertIn("--client claude", str(raised.exception))
        auto = maintenance.maybe_auto(storage, session_client="antigravity")
        self.assertIsNone(auto)  # auto está desligado por padrão
        self.messy_memory()
        self.invoke("maintain", "--enable-auto")
        blocked = maintenance.maybe_auto(storage, session_client="antigravity")
        self.assertFalse(blocked["started"])
        self.assertIn("Install the agy CLI", blocked["reason"])

    def test_antigravity_maintenance_guard(self):
        sys.path.insert(0, str(self.project / "Lume"))
        self.addCleanup(sys.path.remove, str(self.project / "Lume"))
        for name in [m for m in sys.modules if m == "lume" or m.startswith("lume.")]:
            del sys.modules[name]
        from lume import maintenance
        from lume.storage import Storage

        self.invoke("install", "--clients", "all")
        storage = Storage(self.project)
        script = self.project / "Lume" / "lume.py"

        def decide(name, **args):
            return maintenance.guard(storage, {"toolCall": {"name": name, "args": args}})["decision"]

        lume = f'"{sys.executable}" -B "{script}" --project "{self.project}"'
        self.assertEqual(decide("run_command", CommandLine=lume + " audit"), "auto_approve")
        self.assertEqual(decide("run_command", CommandLine=f'python -B "{script.as_posix()}" note x --body y'),
                         "auto_approve")
        self.assertEqual(decide("run_command", CommandLine="python -B ../Lume/lume.py resume",
                                Cwd=str(storage.root)), "auto_approve")
        for line in (lume + " install --clients all", lume + " maintain --run", lume + " audit & del x",
                     lume + " audit | more", "del README.md", "python -c print(1)",
                     f'python -B "{script}" --project "{self.project.parent}" audit'):
            self.assertEqual(decide("run_command", CommandLine=line), "deny", line)
        self.assertEqual(decide("view_file", AbsolutePath=str(self.project / "README.md")), "auto_approve")
        self.assertEqual(decide("view_file", AbsolutePath=str(self.project.parent / "fora.txt")), "deny")
        for tool in ("write_to_file", "replace_file_content", "multi_replace_file_content"):
            self.assertEqual(decide(tool, TargetFile=str(storage.root / "topics" / "a.md")), "deny")
        for tool in ("search_web", "read_url_content", "browser_click", "invoke_subagent", "generate_image"):
            self.assertEqual(decide(tool), "deny")
        self.assertEqual(maintenance.guard(storage, {})["decision"], "deny")

        # The hook exists only during the run, which uses memory/ as the working folder.
        observed = self.project / "observado.json"
        probe = ("import json, os, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.dumps("
                 "{'cwd': os.getcwd(), 'guard': os.path.isfile('.agents/hooks.json')}))")
        storage.write(maintenance.STATE, json.dumps({"client": "antigravity", "log": "memory/runtime/m.log"}))
        maintenance.work(storage, [sys.executable, "-c", probe, str(observed)])
        seen = json.loads(observed.read_text(encoding="utf-8"))
        self.assertEqual(Path(seen["cwd"]).resolve(), storage.root.resolve())
        self.assertTrue(seen["guard"])
        self.assertFalse(maintenance.guard_path(storage).exists())

        process = subprocess.run(
            [sys.executable, "-B", str(script), "--project", str(self.project), "guard"], cwd=self.project,
            input="não é json", capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual(json.loads(process.stdout)["decision"], "deny")

    def test_finds_client_bundled_in_vscode_extension(self):
        home = self.project / "casa"
        binary = home / ".vscode/extensions/openai.chatgpt-9.9.9-win32-x64/bin/windows-x86_64/codex.exe"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")
        (binary.parent / "codex-command-runner.exe").write_bytes(b"")
        self.invoke("install")
        env = {"USERPROFILE": str(home), "HOME": str(home), "PATH": str(Path(sys.executable).parent)}
        status = self.invoke_env("status", env=env)
        self.assertEqual(Path(status["codex"]["executable"]), binary)
        self.assertTrue(status["codex"]["available"])

    def test_ranked_search_ignores_accents_and_closed_topics(self):
        self.invoke("install")
        notes = [
            ("fans/configuracao-final", "Configuração final das ventoinhas",
             "Duas RS140 na frente, RS120 traseira e radiador no teto."),
            ("cfd/radiador-vazao", "Vazão do radiador", "O radiador recebe 118 m³/h com a frente a 1200 RPM."),
            ("gabinete/cores", "Cores do gabinete", "Gabinete branco com iluminação ARGB."),
        ]
        for address, title, body in notes:
            self.invoke("note", address, "--title", title, "--kind", "fact", "--body", body, "--distinct")
        found = self.invoke("search", "configuracao ventoinhas radiador")
        self.assertEqual(found["matches"][0]["id"], "fans/configuracao-final")
        self.assertNotIn("gabinete/cores", [row["id"] for row in found["matches"]])
        self.invoke("note", "fans/configuracao-final", "--state", "resolved")
        ids = [row["id"] for row in self.invoke("search", "configuracao ventoinhas")["matches"]]
        self.assertNotIn("fans/configuracao-final", ids)
        ids = [row["id"] for row in self.invoke("search", "configuracao ventoinhas", "--all")["matches"]]
        self.assertIn("fans/configuracao-final", ids)

    def test_search_tolerates_voice_transcription_errors(self):
        self.invoke("install")
        self.invoke("note", "decisao/fans-finais", "--title", "Fans da montagem final", "--kind", "decision",
                    "--body", "Duas RS140 na frente e a traseira em exaustão.")
        self.invoke("note", "gabinete/cores", "--title", "Cores do gabinete", "--kind", "fact",
                    "--body", "Gabinete branco com iluminação.")
        for heard in ("as fãs da montagem", "a tracera em exaustão", "montagens finais"):
            ids = [row["id"] for row in self.invoke("search", heard)["matches"]]
            self.assertEqual(ids[:1], ["decisao/fans-finais"], heard)
            self.assertNotIn("gabinete/cores", ids)

    def test_prompt_injects_relevant_memory_only(self):
        self.invoke("install")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        self.invoke("note", "fans/configuracao-final", "--title", "Configuração final das ventoinhas",
                    "--kind", "decision", "--body", "Duas RS140 na frente e RS120 na traseira, sem chapa.")
        self.invoke("note", "gabinete/cores", "--title", "Cores do gabinete", "--kind", "fact",
                    "--body", "Gabinete branco.")
        context = self.hook("claude", "UserPromptSubmit",
                            prompt="Qual foi a conclusão sobre a configuração das ventoinhas?")
        text = context["hookSpecificOutput"]["additionalContext"]
        self.assertIn("possibly relevant", text)
        self.assertIn("fans/configuracao-final", text)
        self.assertNotIn("gabinete/cores", text)
        found = self.invoke("search", "ventoinhas configuração")["matches"][0]
        self.assertEqual(found["summary"], "Duas RS140 na frente e RS120 na traseira, sem chapa.")
        silent = subprocess.run(
            [sys.executable, "-B", str(self.script), "hook", "claude"], cwd=self.project, capture_output=True,
            encoding="utf-8", env=self.environment, check=True,
            input=json.dumps({"cwd": str(self.project), "session_id": "demo", "hook_event_name": "Stop"}),
        )
        self.assertEqual(silent.stdout, "")  # the client shows hook output to the user: no bare {}
        trivial = self.hook("claude", "UserPromptSubmit", prompt="ok, beleza")
        self.assertNotIn("possibly relevant", trivial["hookSpecificOutput"]["additionalContext"])
        # The same session does not receive the same topic twice, unless its body changed.
        question = "E a configuração das ventoinhas, qual foi a conclusão?"
        again = self.hook("claude", "UserPromptSubmit", prompt=question)
        self.assertNotIn("fans/configuracao-final", again["hookSpecificOutput"]["additionalContext"])
        self.invoke("note", "fans/configuracao-final", "--body", "Três RS140 na frente, sem chapa.")
        changed = self.hook("claude", "UserPromptSubmit", prompt=question)
        self.assertIn("Três RS140", changed["hookSpecificOutput"]["additionalContext"])
        start = self.hook("claude", "SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        self.assertIn('search "terms"', start)  # without an AGENTS.md block (Claude only), the hook carries it
        after = self.hook("claude", "UserPromptSubmit", prompt=question)
        self.assertIn("fans/configuracao-final", after["hookSpecificOutput"]["additionalContext"])

    def test_history_keeps_versions_dates_and_replacement_chain(self):
        self.invoke("install")
        first = self.invoke("note", "fans/teste-a", "--title", "Caso A", "--kind", "observation",
                            "--body", "Radiador a 30,1 °C.", "--distinct")
        self.assertTrue(first["created_at"])
        self.assertNotIn("ended_at", first)
        self.invoke("note", "fans/teste-b", "--title", "Caso B", "--kind", "observation",
                    "--body", "Radiador a 29,8 °C.", "--distinct")
        updated = self.invoke("note", "fans/teste-a", "--body", "Radiador a 30,09 °C.")
        self.assertEqual(updated["created_at"], first["created_at"])
        summary = self.invoke("note", "fans/resumo", "--title", "Resumo dos casos", "--kind", "observation",
                              "--body", "B venceu A.", "--supersedes", "fans/teste-a", "--supersedes",
                              "fans/teste-b")
        old = self.invoke("get", "topics", "fans/teste-a")
        self.assertEqual(old["state"], "superseded")
        self.assertEqual(old["superseded_by"], "fans/resumo")
        self.assertTrue(old["ended_at"])
        chain = self.invoke("history", "fans/resumo")
        self.assertEqual(chain["replaces"], ["fans/teste-a", "fans/teste-b"])
        detail = self.invoke("history", "fans/teste-a")
        self.assertEqual(detail["replaced_by_chain"], ["fans/resumo"])
        bodies = [version["body"] for version in detail["versions"]]
        self.assertEqual(bodies[:2], ["Radiador a 30,1 °C.", "Radiador a 30,09 °C."])
        before = self.invoke("history", "fans/teste-a", "--at", updated["updated_at"])
        self.assertEqual(before["version"]["body"], "Radiador a 30,09 °C.")
        self.assertIsNone(self.invoke("history", "fans/teste-a", "--at", "2999-01-01T00:00:00+00:00")["version"])
        reopened = self.invoke("note", "fans/teste-a", "--state", "current")
        self.assertNotIn("ended_at", reopened)
        self.assertNotIn("superseded_by", reopened)
        self.assertIn("does not exist", self.invoke("note", "fans/teste-b", "--superseded-by", "fans/nao-existe",
                                                 status=1))
        self.assertEqual(summary["id"], "fans/resumo")
        self.assertTrue(self.invoke("validate")["valid"])

    def fake_semantic_install(self):
        """Simulates the shared installation with the fake model (without downloading fastembed)."""
        self.lume_home.mkdir(parents=True, exist_ok=True)
        (self.lume_home / "installed.json").write_text(json.dumps({
            "python": sys.executable, "model": "google/embeddinggemma-300m", "dimensions": 64, "package": "teste",
        }), encoding="utf-8")
        self.environment["LUME_FAKE_EMBEDDINGS"] = "1"
        self.addCleanup(lambda: self.invoke("semantic", "stop"))

    def test_install_asks_for_semantic_only_when_missing(self):
        asked = self.invoke("install")["semantic"]
        self.assertFalse(asked["enabled"])
        self.assertIn("Which one to install", asked["ask_user"])
        self.assertEqual(asked["options"], ["none", "embeddinggemma"])
        refused = self.invoke("install", "--semantic", "none")["semantic"]
        self.assertEqual(refused["choice"], "none")
        self.assertFalse((self.lume_home / "venv").exists(), "must not install anything without permission")
        self.assertFalse((self.lume_home / "installed.json").exists())
        again = self.invoke("install")["semantic"]
        self.assertNotIn("ask_user", again, "a refusal applies to the machine: never ask again")
        self.assertIn("Declined", again["note"])
        self.assertEqual(self.invoke("semantic", "status")["choice"], "none")
        self.fake_semantic_install()
        reused = self.invoke("install")["semantic"]
        self.assertTrue(reused["enabled"])
        self.assertTrue(reused["already_installed"])
        self.assertNotIn("ask_user", reused)

    def test_install_ignores_obsolete_semantic_model(self):
        self.lume_home.mkdir()
        (self.lume_home / "installed.json").write_text(json.dumps({
            "python": sys.executable, "model": "obsolete-model", "size": "small",
        }), encoding="utf-8")
        (self.lume_home / "choice.json").write_text('{"choice":"small"}', encoding="utf-8")

        asked = self.invoke("install")["semantic"]
        self.assertFalse(asked["enabled"])
        self.assertEqual(asked["options"], ["none", "embeddinggemma"])
        started = self.invoke("semantic", "start")
        self.assertFalse(started["ready"])
        self.assertFalse(started["installed"])
        self.assertFalse((self.lume_home / "server.starting").exists())

    def test_hybrid_search_uses_shared_server_and_project_cache(self):
        self.invoke("install", "--semantic", "none")
        self.fake_semantic_install()
        self.invoke("note", "fans/montagem", "--title", "Montagem das ventoinhas", "--kind", "decision",
                    "--body", "Duas RS140 na frente e RS120 atrás.")
        self.invoke("note", "gabinete/cores", "--title", "Cores", "--kind", "fact", "--body", "Gabinete branco.")
        lexical_only = self.invoke("search", "montagem ventoinhas")["matches"]
        self.assertTrue(all(row["similarity"] is None for row in lexical_only if row["section"] == "topics"))
        started = self.invoke("semantic", "start")
        self.assertTrue(started["ready"])
        self.assertTrue(started["server_running"])
        self.assertEqual(self.invoke("semantic", "reindex")["indexed"], 2)
        cache = json.loads((self.project / "memory/runtime/embeddings.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(cache["items"]), ["fans/montagem", "gabinete/cores"])
        hybrid = [row for row in self.invoke("search", "montagem ventoinhas")["matches"] if row["section"] == "topics"]
        self.assertEqual(hybrid[0]["id"], "fans/montagem")
        self.assertIsNotNone(hybrid[0]["similarity"])
        self.invoke("note", "fans/montagem", "--body", "Duas RS140 na frente, RS120 atrás e radiador no teto.")
        stale = [row for row in self.invoke("search", "radiador teto")["matches"] if row["id"] == "fans/montagem"]
        self.assertIsNone(stale[0]["similarity"], "a changed record only enters by words until reindexing")
        self.invoke("semantic", "reindex")  # o mesmo que o hook dispara em segundo plano
        cache = json.loads((self.project / "memory/runtime/embeddings.json").read_text(encoding="utf-8"))
        current = self.invoke("get", "topics", "fans/montagem")["revision"]
        self.assertEqual(cache["items"]["fans/montagem"]["revision"], current)
        self.assertFalse((self.project / "memory/runtime/reindex.running").exists())
        self.assertFalse(any(self.project.rglob("*.onnx")), "the model must not go into the project")

    def messy_memory(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())
        for n in range(10):
            self.invoke("note", f"cfd/caso-{n}", "--title", f"Caso numero {n}", "--kind", "observation",
                        "--body", f"Resultado {n}.", "--file", "modelo.step", "--distinct")
        self.model.write_text("alterado", encoding="utf-8")

    def fake_agent(self):
        """Fake agent: records arguments and environment and writes a summary through the Lume CLI."""
        script = self.project / "agente_falso.py"
        script.write_text(
            "import json, os, subprocess, sys\n"
            "open('agente.json', 'w', encoding='utf-8').write(json.dumps({'args': sys.argv[1:],"
            " 'flag': os.environ.get('LUME_MAINTENANCE')}))\n"
            "subprocess.run([sys.executable, '-B', 'Lume/lume.py', 'note', 'cfd/resumo', '--title', 'Resumo',"
            " '--kind', 'observation', '--body', 'Casos consolidados.', '--task-topic'], check=True)\n",
            encoding="utf-8")
        return json.dumps([sys.executable, str(script)])

    def invoke_env(self, *arguments, env, status=0):
        process = subprocess.run(
            [sys.executable, "-B", str(self.script), *arguments], cwd=self.project, input="",
            capture_output=True, encoding="utf-8", check=False, env={**self.environment, **env},
        )
        self.assertEqual(status, process.returncode, process.stderr)
        return json.loads(process.stdout) if status == 0 else process.stderr

    def test_maintenance_backup_agent_and_restore(self):
        self.messy_memory()
        report = self.invoke("audit")
        self.assertTrue(report["reorganize"])
        result = self.invoke_env("maintain", "--run", "--wait", env={"LUME_AGENT_COMMAND": self.fake_agent()})
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["trigger"], "manual")
        seen = json.loads((self.project / "agente.json").read_text(encoding="utf-8"))
        self.assertEqual(seen["flag"], "1")
        self.assertIn("Management rules", seen["args"][-1])
        self.assertEqual(self.invoke("get", "topics", "cfd/resumo")["title"], "Resumo")
        self.assertFalse(self.invoke("maintain", "--status")["running"])
        self.assertEqual(self.invoke("maintain", "--restore")["restored"], result["backup"])
        self.assertIn("does not exist", self.invoke("get", "topics", "cfd/resumo", status=1))
        self.assertEqual(self.invoke("get", "tasks", "modelar-gabinete")["topics"], ["gabinete/aberturas"])

    def test_maintenance_auto_is_opt_in_with_cooldown_and_no_recursion(self):
        self.messy_memory()
        env = {"LUME_AGENT_COMMAND": self.fake_agent(), "LUME_MAINTENANCE_SYNC": "1"}
        payload = {"cwd": str(self.project), "session_id": "s", "hook_event_name": "SessionStart"}

        def session_start(extra=None):
            process = subprocess.run(
                [sys.executable, "-B", str(self.script), "hook", "claude"], cwd=self.project,
                input=json.dumps(payload), capture_output=True, encoding="utf-8",
                env={**self.environment, **env, **(extra or {})},
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            return json.loads(process.stdout) if process.stdout else {}

        self.assertNotIn("Automatic memory maintenance", session_start()["hookSpecificOutput"]["additionalContext"])
        self.assertFalse((self.project / "agente.json").exists())
        self.invoke("maintain", "--enable-auto")
        self.assertIn("Automatic memory maintenance", session_start()["hookSpecificOutput"]["additionalContext"])
        self.assertTrue((self.project / "agente.json").exists())
        self.assertEqual(self.invoke("maintain", "--status")["last"]["client"], "claude")
        (self.project / "agente.json").unlink()
        session_start()
        self.assertFalse((self.project / "agente.json").exists(), "minimum interval not respected")
        self.assertEqual(session_start({"LUME_MAINTENANCE": "1"}), {})
        self.assertIn("cannot start", self.invoke_env("maintain", "--run", env={"LUME_MAINTENANCE": "1"},
                                                          status=1))

    def test_traversal_and_links_are_refused(self):
        self.invoke("install", "--clients", "all")
        invalid = {**self.topic(), "id": "../fora"}
        self.assertIn("Invalid address", self.invoke("put", "topics", data=invalid, status=1))
        invalid = {**self.topic(), "evidence": [{"source": "Fora", "file": "../fora.txt"}]}
        self.assertIn("relative to the project", self.invoke("put", "topics", data=invalid, status=1))
        target = self.project / "memory" / "runtime" / "journal.json"
        try:
            os.link(self.model, target)
        except OSError as exc:
            self.skipTest(f"File system without hard link support: {exc}")
        self.assertIn("multiple links", self.invoke("status", status=1))
        self.assertEqual(self.model.read_text(encoding="utf-8"), "sem abertura")

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "PowerShell no Windows")
    def test_windows_hook_command_preserves_stdin_and_unicode_path(self):
        self.invoke("install", "--clients", "codex")
        config = json.loads((self.project / "memory/runtime/codex.json").read_text(encoding="utf-8"))
        command = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        envelope = {
            "cwd": str(self.project), "session_id": "powershell",
            "hook_event_name": "UserPromptSubmit", "prompt": "Revisão automática.",
        }
        process = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            input=json.dumps(envelope), capture_output=True, encoding="utf-8", cwd=self.project,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        output = json.loads(process.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "UserPromptSubmit")
        self.assertIn("Initial analysis", output["additionalContext"])
        self.assertEqual(self.invoke("pending")["events"][0]["text"], "Revisão automática.")

    def antigravity_hook(self, event, session="agy-demo", cwd=True, **payload):
        body = {"conversationId": session, "hookEventName": event, **payload}
        if cwd:
            body["cwd"] = str(self.project)
        return self.invoke("hook", "antigravity", data=body)

    def test_install_registers_antigravity_hooks_and_preserves_other_named_hooks(self):
        target = self.project / ".agents" / "hooks.json"
        target.parent.mkdir()
        custom = {"PostToolUse": [{"matcher": "run_command", "hooks": [{"command": "lint"}]}]}
        stale = {"enabled": True, "Stop": [{"type": "command", "command": "old-lume"}]}
        target.write_text(json.dumps({"lint-checker": custom, "lume": stale}), encoding="utf-8")

        session_only = self.invoke("install", "--session-only")["clients"]["antigravity"]
        self.assertTrue(session_only["configuration_generated"])
        self.assertFalse(session_only["project_hooks_registered"])

        sys.path.insert(0, str(self.project / "Lume"))
        self.addCleanup(sys.path.remove, str(self.project / "Lume"))
        for name in [m for m in sys.modules if m == "lume" or m.startswith("lume.")]:
            del sys.modules[name]
        from lume import integrations
        from lume.storage import Storage

        with self.assertRaises(Exception) as raised:
            integrations.launch_arguments(Storage(self.project), "antigravity")
        self.assertIn(".agents/hooks.json", str(raised.exception))

        antigravity = self.invoke("install", "--clients", "antigravity")["clients"]["antigravity"]
        self.assertTrue(antigravity["project_hooks_registered"])
        config = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(config["lint-checker"], custom)
        lume_cfg = config["lume"]
        self.assertTrue(lume_cfg["enabled"])
        self.assertEqual(set(lume_cfg), {"enabled", "SessionStart", "PreInvocation", "PostToolUse", "Stop"})
        for flat_event in ("SessionStart", "PreInvocation", "Stop"):
            self.assertEqual(len(lume_cfg[flat_event]), 1)
            self.assertNotIn("hooks", lume_cfg[flat_event][0])
            self.assertTrue(lume_cfg[flat_event][0]["command"])
        self.assertEqual(lume_cfg["PostToolUse"][0]["matcher"], "run_command")
        self.assertEqual(integrations.launch_arguments(Storage(self.project), "antigravity"), [])

        installed_bytes = target.read_bytes()
        self.invoke("install")
        self.assertEqual(target.read_bytes(), installed_bytes)

        if os.name == "nt":
            # Antigravity runs the command through cmd /c from the folder that holds hooks.json (.agents/).
            command = lume_cfg["PreInvocation"][0]["command"]
            envelope = {
                "cwd": str(self.project),
                "conversationId": "cmd-c",
                "hookEventName": "PreInvocation",
                "invocationNum": 0,
                "initialNumSteps": 1,
                "lastUserInput": "Teste pelo cmd.",
            }
            process = subprocess.run(
                ["cmd.exe", "/c", command],
                input=json.dumps(envelope), capture_output=True, encoding="utf-8", cwd=target.parent,
                env=self.environment, check=False,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            injected = json.loads(process.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("Initial analysis", injected)

        target.write_bytes(b'{"lume": []}')
        self.assertIn("Invalid configuration", self.invoke("install", status=1))

    def test_antigravity_hooks_deduplicate_invocations_and_share_memory(self):
        self.invoke("install", "--clients", "all")
        self.invoke("put", "topics", data=self.topic())
        self.invoke("put", "tasks", data=self.task())

        # SessionStart without an explicit cwd, using workspacePaths.
        started = self.antigravity_hook("SessionStart", cwd=False, workspacePaths=[str(self.project)])
        startup_msg = started["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Lume active", startup_msg)
        self.assertIn("Inspecionar as aberturas traseiras", startup_msg)

        # Turn 1: the <USER_REQUEST> envelope is stripped; a second model call after a tool does not duplicate.
        wrapped = (
            "<USER_REQUEST>\nPreserve as aberturas. token=segredo-teste\n</USER_REQUEST>\n"
            "<ADDITIONAL_METADATA>\nThe current local time is: 2026-11-29.\n</ADDITIONAL_METADATA>"
        )
        first_pass = self.antigravity_hook(
            "PreInvocation", invocationNum=0, initialNumSteps=2, lastUserInput=wrapped,
        )
        notice = first_pass["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Lume in background", notice)
        self.assertEqual(self.invoke("pending")["total"], 1)
        recorded_text = self.invoke("pending")["events"][0]["text"]
        self.assertIn("Preserve as aberturas.", recorded_text)
        self.assertNotIn("USER_REQUEST", recorded_text)
        self.assertNotIn("ADDITIONAL_METADATA", recorded_text)
        self.assertNotIn("segredo-teste", recorded_text)

        # A repeated PreInvocation in the same turn (after a tool) returns {} without duplicating.
        second_pass = self.antigravity_hook(
            "PreInvocation", invocationNum=1, initialNumSteps=2, lastUserInput=wrapped,
        )
        self.assertEqual(second_pass, {})
        self.assertEqual(self.invoke("pending")["total"], 1)

        # PostToolUse ignores lume.py itself and records failures of other commands.
        self.assertEqual(self.antigravity_hook(
            "PostToolUse", toolCall={"id": "1", "name": "run_command",
                                     "args": {"CommandLine": "python -B Lume/lume.py resume"}},
        ), {})
        self.assertEqual(self.invoke("pending")["total"], 1)
        self.assertEqual(self.antigravity_hook(
            "PostToolUse", toolCall={"id": "2", "name": "run_command",
                                     "args": {"CommandLine": "python -m unittest"}},
            error="exit status 1",
        ), {})
        self.assertEqual(self.invoke("pending")["total"], 2)

        # Stop with a background task (in protojson fullyIdle=false is omitted) does not duplicate on resume,
        # but accepts a real new user request even when invocationNum is cumulative (> 0).
        self.assertEqual(self.antigravity_hook("Stop"), {"decision": "allow"})
        self.assertEqual(self.antigravity_hook(
            "PreInvocation", invocationNum=4, initialNumSteps=6, lastUserInput=wrapped,
        ), {})
        self.assertEqual(self.invoke("pending")["total"], 2)
        new_msg_after_bg = self.antigravity_hook(
            "PreInvocation", invocationNum=5, initialNumSteps=7, lastUserInput="Novo pedido com contador cumulativo.",
        )
        self.assertIn("Lume in background", new_msg_after_bg["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual(self.invoke("pending")["total"], 3)

        # The final Stop (fullyIdle=True) returns the required decision, even during maintenance.
        self.assertEqual(self.antigravity_hook("Stop", executionNum=0, continuationActive=False, fullyIdle=True),
                         {"decision": "allow"})
        maint_stop = subprocess.run(
            [sys.executable, "-B", str(self.script), "hook", "antigravity"],
            cwd=self.project, encoding="utf-8", capture_output=True, check=False,
            env={**self.environment, "LUME_MAINTENANCE": "1"},
            input=json.dumps({"cwd": str(self.project), "conversationId": "agy-demo", "hookEventName": "Stop"}),
        )
        self.assertEqual(json.loads(maint_stop.stdout), {"decision": "allow"})

        # Two turns in a row with the same text ("ok") after Stop(fullyIdle=True) are recorded separately.
        self.antigravity_hook("PreInvocation", invocationNum=6, initialNumSteps=8, lastUserInput="ok")
        self.antigravity_hook("Stop", fullyIdle=True)
        self.antigravity_hook("PreInvocation", invocationNum=7, initialNumSteps=12, lastUserInput="ok")
        self.antigravity_hook("Stop", fullyIdle=True)
        self.assertEqual(self.invoke("pending")["total"], 5)

        # A drop in initialNumSteps signals compaction and saves pre-compact.json.
        after_compact = self.antigravity_hook(
            "PreInvocation", invocationNum=0, initialNumSteps=3, lastUserInput="Continuar após compactar.",
        )
        compact_msg = after_compact["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("just compacted", compact_msg)
        self.assertTrue((self.project / "memory/runtime/pre-compact.json").is_file())

        # Another client (Claude or Codex) sees what came from Antigravity as usual.
        claude_start = self.hook("claude", "SessionStart", source="startup")
        claude_ctx = claude_start["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Continuar após compactar.", claude_ctx)
        self.assertIn("exit 1", claude_ctx)

    def test_finds_agy_in_standard_user_bin(self):
        home = self.project / "casa"
        name = "agy.exe" if os.name == "nt" else "agy"
        binary = home / "AppData/Local/agy/bin" / name
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"")
        self.invoke("install")
        env = {
            "USERPROFILE": str(home), "HOME": str(home),
            "LOCALAPPDATA": str(home / "AppData/Local"),
            "PATH": str(Path(sys.executable).parent),
        }
        status = self.invoke_env("status", env=env)
        self.assertEqual(Path(status["antigravity"]["executable"]), binary)
        self.assertTrue(status["antigravity"]["available"])

    def test_no_long_em_dash_in_repository_files(self):
        for path in (self.project / "Lume").rglob("*"):
            if path.is_file() and path.suffix in {".py", ".md"}:
                self.assertNotIn(chr(0x2014), path.read_text(encoding="utf-8"), str(path))

    def test_install_asks_for_clients_and_installs_only_selected_subset(self):
        before = self.snapshot()
        first = self.invoke("install")
        self.assertFalse(first["installed"])
        self.assertIsNone(first["selected_clients"])
        ask = first["client_selection"]
        self.assertIn("Claude Code", ask["ask_user"])
        self.assertIn("ChatGPT / Codex", ask["ask_user"])
        self.assertIn("Gemini in Antigravity", ask["ask_user"])
        self.assertEqual(ask["options"], ["claude", "codex", "antigravity", "all"])
        # Nothing outside memory/ is touched before the user chooses the clients.
        self.assertEqual(before, self.snapshot())

        chosen = self.invoke("install", "--clients", "cloud, gemini")
        self.assertTrue(chosen["installed"])
        self.assertEqual(chosen["selected_clients"], ["claude", "antigravity"])
        self.assertEqual(chosen["pending"], {})
        self.assertTrue((self.project / ".claude/settings.local.json").is_file())
        self.assertTrue((self.project / ".agents/hooks.json").is_file())
        self.assertFalse((self.project / ".codex").exists())
        agents_text = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("### Antigravity", agents_text)
        self.assertNotIn("check-hooks", agents_text)

        # Reinstalling without --clients reuses the clients saved in the project without asking again.
        reinstalled = self.invoke("install")
        self.assertTrue(reinstalled["installed"])
        self.assertEqual(reinstalled["selected_clients"], ["claude", "antigravity"])
        self.assertFalse((self.project / ".codex").exists())

        # Switching to Claude only removes .agents/ and the AGENTS.md generated by Lume.
        only_claude = self.invoke("install", "--clients", "claude")
        self.assertEqual(only_claude["selected_clients"], ["claude"])
        self.assertTrue((self.project / ".claude/settings.local.json").is_file())
        self.assertFalse((self.project / ".agents").exists())
        self.assertFalse((self.project / "AGENTS.md").exists())

        # Switching to ChatGPT/Codex only removes .claude/ and writes only .codex/ + the Codex block in AGENTS.md.
        only_codex = self.invoke("install", "--clients", "chatgpt")
        self.assertEqual(only_codex["selected_clients"], ["codex"])
        self.assertFalse((self.project / ".claude").exists())
        self.assertTrue((self.project / ".codex/hooks.json").is_file())
        self.assertTrue((self.project / ".codex/config.toml").is_file())
        codex_agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("check-hooks", codex_agents)
        self.assertNotIn("### Antigravity", codex_agents)

        self.assertIn("Invalid client", self.invoke("install", "--clients", "invalido", status=1))

    def test_install_records_the_request_language_for_the_agent(self):
        self.auto_language = False
        first = self.invoke("install", "--clients", "claude", "codex")
        self.assertFalse(first["installed"])
        self.assertIsNone(first["language"])
        self.assertIn("Do not ask", first["language_selection"]["then"])
        self.assertNotIn("client_selection", first)

        chosen = self.invoke("install", "--language", "Português (Brasil)")
        self.assertTrue(chosen["installed"])
        self.assertEqual(chosen["language"], "Português (Brasil)")
        rule = "Always communicate with the user in Português (Brasil) and write memory records in Português (Brasil)"
        self.assertIn(rule, (self.project / "AGENTS.md").read_text(encoding="utf-8"))
        context = self.hook("claude", "UserPromptSubmit", prompt="Revisar o gabinete.")
        self.assertIn(rule, context["hookSpecificOutput"]["additionalContext"])
        # With the AGENTS.md block in place the client already loads the rule: the hook does not repeat it.
        start = self.hook("codex", "SessionStart", source="startup")
        self.assertNotIn(rule, start["hookSpecificOutput"]["additionalContext"])
        self.assertIn("invisible", (self.project / "AGENTS.md").read_text(encoding="utf-8"))
        # Claude only: there is no AGENTS.md block, so the session start carries the rules.
        self.invoke("install", "--clients", "claude")
        self.assertFalse((self.project / "AGENTS.md").exists())
        start = self.hook("claude", "SessionStart", source="startup")
        self.assertIn(rule, start["hookSpecificOutput"]["additionalContext"])
        self.invoke("install", "--clients", "claude", "codex")

        # Reinstalling without --language keeps the saved language.
        again = self.invoke("install")
        self.assertTrue(again["installed"])
        self.assertEqual(again["language"], "Português (Brasil)")
        self.assertIn("Give the language", self.invoke("install", "--language", " ", status=1))
