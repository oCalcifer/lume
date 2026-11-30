# Lume

**English** | [Português (Brasil)](README.pt-BR.md)

Local memory that lets you pick the work back up after the conversation is compacted, in a new session, or when switching between Claude Code, ChatGPT (Codex) and Gemini in Antigravity. Requires Python 3.11 or later. It uses only the standard library inside the project folder and the agents already available in your environment.

## How to install it in a project

The simplest way is to ask your agent directly. Open the project in Claude Code, Codex or Antigravity and send:

```text
Download https://github.com/oCalcifer/lume into the Lume/ folder at the root of this project, read Lume/INSTALL.md and set up Lume in this project.
```

If you have already copied or cloned the `Lume/` folder into the project root, just ask:

```text
Read Lume/INSTALL.md and set up Lume in this project.
```

Write the request in the language you want to use: the agent will always talk to you and write the memory in the language of the installation request (you can ask it to switch later).

During installation, the agent asks which models/clients you want to enable support for (**Claude Code**, **ChatGPT / Codex**, **Gemini in Antigravity**, or more than one) and, only once per computer, whether you want to turn on local meaning-based search. After that, you just talk to your agent as usual: Lume remembers and updates the context behind the scenes.

If you prefer to download it from the terminal before calling the agent, run this at the project root:

```powershell
git clone https://github.com/oCalcifer/lume.git Lume
python -B Lume/lume.py install
```

- [Full installation and activation guide](INSTALL.md)
- [Usage protocol for the agents](PROTOCOL.md)

To run the local test suite (it uses temporary folders):

```powershell
python -B -m unittest discover -s Lume/tests -v
```

---

## How Lume works inside (detailed guide)

> **Note:** If you only want to use Lume day to day, the section above is enough. The section below is for those who want to understand in detail how the project was designed and how each piece works behind the scenes.

### 1. The problem Lume solves

Working on long projects with AI agents usually runs into three limits:

1. **Context compaction:** when the conversation gets large, the client summarizes the history automatically, and important details (decisions made, user constraints, tests that already failed, file paths) get lost.
2. **Switching sessions or tools:** opening a new conversation or switching between Claude Code, Codex and Antigravity usually means explaining all over again where the work stopped.
3. **Single memory files that age badly:** writing everything into one `MEMORY.md` makes the text grow out of control, mixes closed subjects with current rules, and keeps asserting things about files that have since changed.

Lume solves this with a structured memory, verifiable through file hashes and triggered automatically by **hooks**, without the user having to keep asking the agent to "save" or "read" notes.

### 2. Invisible use driven by hooks

Once installed, Lume stays invisible in the conversation: the agent answers only your request, while the hooks take care of the memory cycle at the right moments:

1. **Session start (`SessionStart`):** Lume gives the agent a compact overview with the active task, the last milestone reached, the agreed next step and a summary of the topics linked to that task.
2. **On every user request (`UserPromptSubmit` / `PreInvocation`):** Lume records the request in a temporary review queue and automatically searches the memory for up to **three topics relevant** to that message, injecting them as historical context for the turn.
3. **After terminal commands (`PostToolUse`):** failures and exit codes of commands run in the project are noted in the temporary queue (ignoring calls to Lume itself and masking common patterns of keys, passwords and tokens).
4. **Before the final answer:** following [PROTOCOL.md](PROTOCOL.md), the agent turns decisions, user corrections, verifiable findings and stage progress into permanent records in the `memory/` folder, and marks the temporary events as reviewed.

### 3. How the `memory/` folder is organized

Apart from the hook files of the chosen clients, everything Lume writes stays inside `memory/` at the project root, in plain Markdown files with a readable JSON header:

* **`memory/topics/` (Topics):** units of knowledge split by subject (for example, `database/orders-index.md` or `project/preferences.md`). Each topic has a clear kind:
  * `decision` (a decision made), `constraint` (a restriction or preference that must be respected), `fact` (a verified fact), `observation` (an observed result), `hypothesis` (an open hypothesis), `estimate` (an estimate) or `blocker` (an impediment).
* **`memory/tasks/` (Tasks):** represent the current phase of the work. They hold the phase goal, the last milestone reached (`milestone`), the required next step (`next`), attempts that already failed (`attempts`, so another agent doesn't walk into the same dead end) and the list of related topics.
* **`memory/history/` (Version history):** nothing is overwritten without a trace. When the content or state of a topic changes, the previous version goes into a `.jsonl` file with the date range in which it was valid. When a new decision replaces an old one (`--supersedes`), Lume keeps the full replacement chain, which can be queried with the `history` command.
* **`memory/runtime/` (Local execution, outside Git):** holds the temporary event queue (`journal.json`), the active task, the local search vector cache (`embeddings.json`), backups and the concurrency lock (`.lume.lock`).

### 4. Verifiable evidence (automatic detection of outdated memory)

A topic in Lume doesn't have to be a loose statement: it can point to real project files as **evidence** (`evidence`).

* When the agent records a fact based on a file (such as a report, schema or measurement result), Lume stores that file's **SHA-256** hash.
* For files that only grow at the end (such as `CHANGELOG.md` or logs), the `--append-only` mode checks the hash of only the part that already existed: new additions at the end don't invalidate the record, but any rewrite of the past is detected.
* If an evidence file is changed elsewhere, Lume automatically switches that topic's effective state to **`revalidate`** on the next read, and avoids injecting the old text as settled truth until the agent checks the updated file.

### 5. Two-layer search: words (tolerant of voice dictation) and meaning

To find the right topic without flooding the AI's context window with the whole `memory/` folder, Lume combines two searches:

* **Word search (always on, no extra dependencies):** builds an in-memory SQLite FTS5 index on the fly from `memory/topics/`. It ignores accents, plural/gender variations and common phonetic errors from voice-dictation transcripts (in Portuguese, for example, searching for *"analize"* finds *"análise"*, and *"tracera"* finds *"traseira"*), giving more weight to titles and aliases (`aliases`).
* **Meaning search (optional, free and 100% local):** if enabled during installation, Lume installs the `fastembed` package and the **EmbeddingGemma** model (~1.4 GB) in a single isolated environment on the computer (`~/.lume`), shared by all your projects and with no internet needed after the download. A small invisible local server (`127.0.0.1` with a random token) keeps the model in memory while it is in use and shuts down by itself after 30 idle minutes. This lets it find memories even when you ask using words completely different from the ones that were saved.

### 6. Protection during conversation compaction

When a long conversation goes through automatic or manual compaction (`/compact`), the risk is losing recent decisions the agent hadn't written to `memory/` yet. Lume acts on three fronts:

1. **Before compaction, or when it is detected:** it saves the active task and the recent events not yet reviewed in `memory/runtime/pre-compact.json`. In Claude Code (`PreCompact`) and Codex (`compact_prompt` in `.codex/config.toml`), it instructs the compaction summary itself to preserve decisions, verifiable results, ongoing processes and the next step.
2. **Recording the summary (`PostCompact`):** when the client delivers the summarized text, Lume stores it in `memory/runtime/last-compact-summary.md`.
3. **On resuming after compaction:** in Claude Code, Codex and Antigravity (where a drop in the number of trajectory steps or a new `SessionStart` signals compaction), Lume tells the agent to consolidate the pending events before moving on.

### 7. Background audit and maintenance ("cleanup")

To keep the memory from turning into a disorganized dump over weeks of use, the `audit` command checks objective health rules: too many topics in the same task, current topics left loose (outside any task), excessive concentration under one prefix, a pile-up of items asking for revalidation, or topics too long or without a short opening summary (the part the agent sees at session start). `note` and `migration apply` give the same warning as soon as the topic is written.

When a larger reorganization is needed, the `maintain` command first makes an **automatic backup** of `topics/` and `tasks/` (which can be undone with `maintain --restore`) and starts an agent in the background, without opening windows, allowed only to read the project and run Lume commands to consolidate summaries and update evidence. It never switches tools on its own without the user knowing (respecting the quota of the chosen client).

### 8. Hook trust and safety net

Each tool protects hook execution in its own way: in Claude Code and Antigravity, project hooks follow the workspace trust; in Codex, each new or changed hook requires explicit approval from the user.

When Codex or Antigravity are among the clients chosen at installation, Lume keeps a delimited block in the root `AGENTS.md`. If the hooks are already running, the agent works silently; if for some reason the automatic context doesn't arrive on the first message of the session (for example, approval pending in Codex or a disabled hook), the agent itself explains how to enable it in the interface in use and recovers the memory manually so you don't lose momentum.

## License

MIT, see [LICENSE](LICENSE). You may use, modify and sell Lume, as long as you keep the copyright notice. The optional meaning search model (EmbeddingGemma) is downloaded separately and follows the Gemma Terms of Use.
