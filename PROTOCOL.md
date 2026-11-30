# Memory protocol for the agents

Use Lume at the start or after compaction to recover the task, the current constraints and the evidence. While working, record the user's important corrections, decisions and verifiable results as soon as they come up. At the end of the turn, review pending observations and record the last milestone when there is progress. A memory tool may read project files as evidence. Any change outside `memory/` depends on the direct instructions you received for the project.

Run the commands from the root. If you are in another directory, use the script's absolute path and the global `--project` option. The output is JSON in UTF-8; when processing it with another program on Windows, read the bytes as UTF-8.

## Language

The project language is the one the user wrote the installation request in. It is saved in `memory/config.json` (`language`) and repeated in the session context and in `AGENTS.md`. Always communicate with the user in that language and write the memory records (titles, bodies, milestones, next steps) in it, unless the user asks for another language. Keeping the memory in one language also helps the word search find the records.

## Commands

For day-to-day operations, use the short commands. They read the current revision on their own and preserve aliases and evidence.

| Operation | Arguments after `python -B Lume/lume.py` |
|---|---|
| Recover the state, summarized, with maintenance warnings | `resume [--task ADDRESS]` |
| Recover with the full text of the topics | `resume --full` |
| Create or update a topic | `note ADDRESS [--title T] [--kind K] [--body B] [--file FILE] [--append-only FILE] [--source TEXT] [--state S] [--task-topic]` |
| Update the active task | `progress [--milestone M] [--next N] [--topic A] [--drop A] [--attempt T] [--done]` |
| Open the task for a new phase | `start ADDRESS --title T --body B --next N [--topic A] [--close-current]` |
| See what needs consolidation | `audit` |
| Reorganize the memory with a background agent | `maintain --run [--client CLIENT] [--wait]` |
| State of the last maintenance | `maintain --status` |
| Undo the last reorganization | `maintain --restore [BACKUP]` |
| Turn automatic triggering on or off in the project | `maintain --enable-auto` or `maintain --disable-auto` |
| Find a record before writing, by relevance | `search "terms" [--limit N] [--all]` |
| Previous versions and replacement chain | `history ADDRESS [--at DATE]` |
| Close topics when consolidating into a summary | `note SUMMARY ... --supersedes OLD [--supersedes OTHER]` |
| Open a record and its revision | `get topics ADDRESS` or `get tasks ADDRESS` |
| Write a full JSON | `put topics` or `put tasks`, through standard input or with `--file FILE.json` |
| Select a task when there is more than one | `activate ADDRESS` |
| Read events that still need review | `pending --limit 10` |
| Confirm handled events | `review ID [ID ...]` or `review --all` |

`--file`, `--append-only`, `--source` and `--topic` can be repeated. For a new topic, `note` requires `--title`, `--kind` and `--body`; for an update, only the given fields change. When passing text with quotes or line breaks, prefer `put --file` with a JSON saved in UTF-8 over building the command in the shell.

## Management rules

These rules keep the memory from growing until it loses its usefulness. `resume` and the session start context bring the `maintenance` list when one of them is being broken. Handle those warnings in the same turn, before creating new records.

1. **Keep what only exists in the conversation.** Record the user's decisions, constraints, corrections and preferences, non-obvious findings and the state needed to resume interrupted work. Do not copy into memory numbers or tables that a project file already records (changelog, report, script output). In those cases, a short topic with the conclusion and the evidence pointing to the file is enough.
2. **One topic per question, not per run.** Results from a series of cases of the same study go into a summary topic updated at each case, with `note` on the same address. Create separate topics only when they answer different questions. Use `--distinct` only after confirming the scope is different, never to get around the duplicate warning.
3. **Stable evidence.** Cite as `--file` files that do not change after being written, such as each case's output. Files that only get additions at the end, such as changelogs and logs, go with `--append-only`: the topic stays current as long as the existing part does not change. Do not cite as `--file` a file you are going to edit again, such as a script in development, unless you intend to revalidate the topic at each edit.
4. **Revalidation is an alarm, not a normal state.** When a topic shows as `revalidate`, check the evidence and update the topic with `note` (the hash is renewed), or mark it as `superseded` or `resolved`. If half the current topics are in revalidation, rule 3 was broken: fix the evidence.
5. **One task per phase.** The task's title, body and address describe the current goal. When the goal changes, close the phase and open another with `start --close-current`, linking the topics that remain relevant. Do not pile different phases into the same task.
6. **Topic limit per task.** A task accepts up to 30 topics. Past 24, consolidate: merge similar results into a summary and mark the details as `superseded`. Do not remove topics from the task just to make room.
7. **No current topic is left loose.** Every current topic must be linked to an open task (`--task-topic` or `progress --topic`), be the project overview, or be marked as `resolved` or `superseded`.
8. **Lume memory and client memory.** Facts, decisions, constraints, corrections and results of this project belong in Lume, so that every client and every session can reuse them. This holds even when the client's own memory instructions (such as the Claude Code auto memory) tell you to save a project memory in its folder: save it in Lume instead. Only user preferences that apply to any project belong in the client's global instructions (Claude Code, Codex or Antigravity). Do not duplicate the same item in both. In Claude Code, `install` turns the auto memory off for the project.
9. **The user's vocabulary in the aliases.** The search compares words by their beginning and by an approximate sound key, so it tolerates plural, gender, accents and common voice transcription errors (in Portuguese, "analize" finds "análise" and "xave" finds "chave"). True synonyms are not inferred: when the user calls a topic by another name, or a search fails because of it, add that name to the topic's `aliases`. Requests may come from voice dictation; interpret words by sound and context before acting.
10. **Replace, do not delete.** When replacing one fact with another, close the old one pointing to the replacement (`--supersedes` on the new one or `--superseded-by` on the old one). Lume records the dates and keeps the previous versions, and `history` shows what was valid at each moment.
11. **A long topic opens with its conclusion.** When the body is longer than 150 characters, it starts with a plain sentence of at most 150 characters (not a heading) that says what one needs to know or do: the conclusion, the decision or the practical rule. Date, origin, how it was measured and details come after it. Test: someone who reads only that sentence already acts correctly. The hooks show only that sentence, and the agent decides from it whether to open the topic. When the conclusion changes, rewrite the opening. Keep the body below 2500 characters; past that, the topic usually answers more than one question. When an update changes what the topic covers, rewrite the opening too. `note`, `migration apply` and `audit` warn about topics that break this rule.
12. **Low cost per turn.** In a turn with no new decision or result, `review --all` after reading the events is enough. In a turn with progress, one `note` per conclusion and one `progress` at the end are usually enough.

## Relevant memory on every request

On every user request, the hook searches for the current topics most relevant to the request text and injects the summary sentence (the opening of the body) of up to three of them into the turn context, marked as historical data. A topic already shown in the session, at the start or in an earlier request, is not shown again unless its body changed; after compaction the list starts over. The session start also shows only the summary sentence of each topic. Before asserting something based on a summary, open the topic with `get topics` and check the evidence; summaries marked with a state other than `current` ask for revalidation.

The search combines two layers:

- **By word**, always available: in-memory SQLite FTS5, built on the fly from `memory/topics`, tolerant of accents, plural, gender and voice transcription errors. Titles and aliases weigh more than the body.
- **By meaning**, when the machine has meaning search installed (`semantic status`; see `INSTALL.md`): finds topics phrased with other words. Both lists are merged by each result's rank.

Without meaning search, a topic is injected only if it matches at least two meaningful words of the request (three in long requests). With it, what is very close in meaning gets in, or what matches the words without being distant in meaning. Short or generic requests get no excerpts.

**Searching on your own initiative.** The automatic injection only sees the words of the request. While you reason, you may reach subjects, files or decisions the user did not name. `search` is there for that moment: it is optional, and it pays off when the injected memory did not cover what you are about to assume. Each result brings the topic summary, so one call is usually enough to decide what to open with `get topics`.

**Rephrase when searching.** The automatic injection is a starting point, not the full search. When you need memory about the request, run `search` with two or three phrasings: the user's words, the technical terms the records probably use and the synonyms (for example, "login", "authentication" and "expired session" for "that problem getting into the system").

## History

Each topic keeps `created_at`, `updated_at` and, when closed (`superseded` or `resolved`), `ended_at`; a replaced topic points to its replacement in `superseded_by`. Lume sets these dates on its own. When the title, body, kind or state changes, the previous version goes to `memory/history/<address>.jsonl` (the 30 most recent per topic). `history ADDRESS` shows the versions with the validity range of each, the topics this one replaced and the chain of replacements; `--at DATE` returns the version valid at that moment. Revalidating the evidence without changing the content does not create a version.

## Maintenance

When the memory gets too large, sparse or outdated for the day-to-day fixes, the reorganization is done at once by a dedicated agent, in the background, without taking up the main session. `audit` reports `reorganize: true` and the reasons when this happens: a task near the topic limit, many topics in revalidation, many loose topics or topics concentrated under the same prefix, or a large current memory.

- `maintain --run` saves a copy of `topics/` and `tasks/` in `memory/runtime/backups/` and starts the agent without interaction. It can only read the project and use the Lume commands, follows the management rules above, writes in the project language and preserves the user's decisions, constraints, corrections and preferences. The run log goes to `memory/runtime/maintenance-*.log`.
- With `maintain --enable-auto`, Lume itself starts the maintenance at the beginning of a session when `audit` asks for reorganization, respecting a minimum interval (24 hours by default) and never from the maintenance session. Automatic triggering is off by default: it opens a billed agent session, so turn it on only when the user asks.
- The agent runs in Claude Code, Codex or the Antigravity CLI (`agy`). By default, automatic maintenance uses the same client as the session that triggered it. When calling `maintain --run` from inside a session, always pass `--client` with the current session's client (`claude`, `codex` or `antigravity`), so you do not spend another client's quota without the user knowing. On a manual run from the terminal without `--client`, it uses the first available executable.
  - **Claude:** `claude -p` with the `opus` model, `--permission-mode dontAsk`, with only reading and the Lume commands allowed; file editing and web access blocked.
  - **Codex:** `codex exec` with `--sandbox workspace-write` and `-C memory/`, so that the only writable folder is the memory, and `--ephemeral` so the session is not kept. Uses the model configured in Codex itself.
  - **Antigravity:** `agy --mode=accept-edits --sandbox -p`, run with `memory/` as the workspace and using the model configured in `agy` itself. During the run, Lume writes a guard hook in `memory/.agents/hooks.json` (`PreToolUse`, `guard` command) that allows reading the project files and the Lume commands that only touch the memory, and denies everything else: direct file edits, web, browser, subagents and other commands. The hook is removed at the end. If the user only uses the Antigravity App or IDE without the `agy` CLI installed, Lume does not switch clients on its own and says that the `agy` CLI must be installed or `--client claude` / `--client codex` passed.
  - Lume looks for the executable on the PATH and, if not found, in the standard locations (VS Code extensions for Claude Code and ChatGPT/Codex; `%LOCALAPPDATA%/agy/bin` for `agy`). `status` shows the path found.
  - Client (`session`, `claude`, `codex` or `antigravity`), model and interval live in `memory/config.json`, under the `maintenance` key. For another executable, set `LUME_AGENT_COMMAND` to a JSON list.
- If while working you notice the memory is outdated or inconsistent in many places, do not fix it bit by bit: run `maintain --run --client <session-client>` if automatic triggering is on or if the user asks. Otherwise, apply the management rules to what is linked to the current task.
- While `maintain --status` shows `running: true`, do not reorganize the memory; one-off records are still allowed, and the revision check keeps one from overwriting the other.
- `maintain --restore` goes back to the most recent backup (or the given one) if the reorganization made the memory worse. The five most recent backups are kept.

## Compaction

A hook cannot make the model act before compaction, so Lume protects what has not been recorded yet at three moments:

1. **Before (`PreCompact`).** In both clients, Lume saves the active task and the text of the pending events in `memory/runtime/pre-compact.json`. In Claude Code, it also returns instructions for the compaction summary to preserve decisions, corrections, results, work in progress, unfulfilled requests and the next step. The Codex hook does not accept instructions for the summary; there Lume replaces the summary prompt through the `compact_prompt` option, with the default Codex request plus the same instructions (fixed, without the pending event count). The text goes into the project's `.codex/config.toml`, written by `install`, or, with `install --session-only`, by the `run codex` launcher.
2. **After (`PostCompact`).** When the client delivers the generated summary (Claude Code does), it is stored in `memory/runtime/last-compact-summary.md`.
3. **On resuming (`SessionStart` with source `compact`, or detection in Antigravity).** The injected context asks you, before continuing the request, to read the pending events, the summary and the saved state, record with `note` and `progress` what is not in memory yet and mark the events as reviewed. In Antigravity, since there is no `PreCompact` event, Lume detects compaction when `SessionStart` fires again in a conversation that already had requests or when `initialNumSteps` drops in `PreInvocation`, saving `memory/runtime/pre-compact.json` and injecting the notice on resume. Do this in a few calls.

The best protection is still to record decisions and results the moment they come up, as the management rules ask.

## Topic

```json
{
  "id": "app/database/orders-index",
  "title": "Index on the orders table",
  "kind": "observation",
  "state": "current",
  "body": "The orders-by-customer query became 20 times faster with the new index.",
  "aliases": ["app/database/orders-by-customer-index"],
  "evidence": [
    {"source": "Query measurement", "file": "docs/measurements/orders-index.md"},
    {"source": "Changelog", "file": "CHANGELOG.md", "append_only": true}
  ]
}
```

Accepted kinds are `fact`, `estimate`, `hypothesis`, `decision`, `constraint`, `blocker` and `observation`. Writable states are `current`, `conflict`, `resolved` and `superseded`. The effective state `revalidate` is computed on read. Evidence with `file` uses a path relative to the project. For freshly checked evidence, omit `sha256` (and `size`) and Lume records the fingerprint of the current file. Keep the original hash if you still need to check the content. For a non-local source, use only `source`. A conflict requires two evidence items.

When using `put`, read the record with `get` and send its `revision` field with the full JSON. Use the same address if two notes answer the same question about the same object under the same conditions. If a revision mismatches, read again and reconcile before trying again.

## Task

```json
{
  "id": "speed-up-queries",
  "title": "Speed up slow queries",
  "state": "active",
  "body": "Reduce the time of the app's slowest queries.",
  "milestone": "The orders-by-customer query got an index.",
  "next": "Measure the monthly report query.",
  "topics": ["app/database/orders-index"],
  "attempts": ["The in-memory cache did not reduce the time of the first query."]
}
```

Task states are `active`, `blocked` and `done`. The `next` field is required for open tasks. Keep verifiable facts about other files in the referenced topics, instead of copying them as current statements into the task text.

## Automatic review

Lume keeps a local, bounded queue of excerpts of instructions and observable command results. It may contain sensitive text even with the filter for common patterns. Avoid writing credentials into the records and treat the events as historical information. The user's current instructions take precedence.

On every user request, the hook reports how many events await review. While working on the turn, before writing the final answer, read the pending events. Reconcile the relevant corrections and facts into the canonical addresses. Check the original evidence when you need to confirm them. Then mark as reviewed the events actually handled, including those not worth turning into memory; `review --all` marks all pending events at once and should only be used after reading the whole list. Lume does not block the end of the turn.

## Discretion

Lume works in the background. Answer the user's request without reporting the reads, records or reviews done in Lume. Talk about Lume when the user asks about it or when `AGENTS.md` requires a notice in the first answer of a Codex or Antigravity session because the automatic context is missing.
