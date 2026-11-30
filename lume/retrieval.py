"""Relevance-ranked search (in-memory SQLite FTS5, no external dependencies).

The index is built on every query from the files in memory/topics, so it is never out of date.
Accents and case are ignored. Titles and aliases weigh more than the body.
"""

import re
import sqlite3
import unicodedata

from .records import repository, view_topic

WORD = re.compile(r"[0-9a-zà-öø-ÿ]+", re.IGNORECASE)
# Frequent words that do not help find a topic (Portuguese and English).
STOPWORDS = set("""
a o e as os um uma uns umas de da do das dos em no na nos nas por pelo pela pelos pelas para pra pro
com sem sob sobre entre ate que qual quais quem onde quando como porque porquê pois se ser sao era foi
sera estar esta estao estava ter tem tinha vai vou vamos ir isso isto esse essa esses essas este estes
aquele aquela aquilo ele ela eles elas eu voce voces nos meu minha seu sua nosso nossa dele dela mais
menos muito muita muitos muitas pouco tambem ja ainda so agora entao aqui ali la sim nao nem mas ou
fazer faz fez feito ver vê olha tipo coisa coisas beleza bom boa ok tá ta né ne ai aí the and for with
this that what how why when where which are was were have has had you your our their from into about
the its they them their theirs she her hers his him she yes not but then than there here does did done
can could would should will shall may might must just also only very more most less some any all each
other such own same too again out over under after before between through during without within okay
please thanks thank let make get got use using want need like see look thing things also been being
""".split())
WEIGHTS = (5.0, 3.0, 1.0)  # title, aliases, body
SOUND_WEIGHT = 1.5         # match by sound only (voice transcription error)
RRF = 60                   # rank fusion constant (Reciprocal Rank Fusion)
# Similarity thresholds come from the installed model profile (semantic.thresholds()):
# alone: enter the search with no word in common; strong: inject by meaning alone;
# support: minimum to inject a result that came from words.


def fold(text):
    """Lowercase and without accents, to compare words."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


SOUND_RULES = (  # order matters; applied to words already lowercased and without accents
    (r"ph", "f"), (r"th", "t"), (r"ch", "x"), (r"sh", "x"), (r"lh", "l"), (r"nh", "n"),
    (r"qu", "k"), (r"gu(?=[ei])", "g"), (r"c(?=[ei])", "s"), (r"c", "k"), (r"ss", "s"), (r"sc(?=[ei])", "s"),
    (r"z", "s"), (r"w", "v"), (r"y", "i"), (r"h", ""),
    (r"ei", "e"), (r"ou", "o"),     # diphthongs that speech reduces: traseira ~ trasera
    (r"[mn](?=[^aeiou]|$)", ""),    # nasal before a consonant or at the end: fans ~ fãs, fonte ~ fote
    (r"(.)\1+", r"\1"),             # letras repetidas
    (r"(?<=..)(?:[aeo]s?|s)$", ""),  # one gender or plural ending: reports ~ report, relatórios ~ relatório
)


def sound(word):
    """Approximate sound key (Portuguese and English), to tolerate voice transcription errors."""
    key = word
    for pattern, replacement in SOUND_RULES:
        key = re.sub(pattern, replacement, key)
    return key or word


def stem(word):
    """Word prefix used in the search, to match plural and gender (relatórios ~ relatório)."""
    # Cuts up to 3 letters from the end of long words: organizations ~ organization, relatórios ~ relatório.
    return word[:max(5, len(word) - 3)] if len(word) >= 7 else word


def terms(text, limit=24):
    """Meaningful words of the text, in order, without repetition."""
    seen = []
    for word in WORD.findall(fold(text)):
        if len(word) >= 3 and word not in STOPWORDS and word not in seen:
            seen.append(word)
    return seen[:limit]


def rank(storage, query, limit=10, min_terms=1, include_closed=False, semantic=True):
    """Topics ranked by relevance to the query: words and, when available, meaning.

    `min_terms` requires a word-only result to contain at least that many query words. With meaning
    search installed, both lists are merged by rank (RRF), and a topic close in meaning enters even
    with no word in common (similarity >= the profile's alone threshold).
    """
    wanted = terms(query)
    if not wanted:
        return []
    topics = repository(storage, "topics")
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE VIRTUAL TABLE t USING fts5(id UNINDEXED, title, aliases, body, sounds, "
                           "tokenize='unicode61 remove_diacritics 2')")
        sounds_of = {}
        for address, item in topics.items():
            if not include_closed and item["state"] in {"superseded", "resolved"}:
                continue
            aliases = " ".join(alias.replace("/", " ").replace("-", " ") for alias in item.get("aliases", []))
            title = item["title"] + " " + address.replace("/", " ").replace("-", " ")
            sounds_of[address] = {sound(word) for word in WORD.findall(fold(" ".join([title, aliases, item["body"]])))}
            connection.execute("INSERT INTO t VALUES (?, ?, ?, ?, ?)", (
                address, title, aliases, item["body"], " ".join(sorted(sounds_of[address]))))
        written = [f'"{stem(word)}"*' for word in wanted]
        spoken = [f'sounds : "{sound(word)}"' for word in wanted if len(sound(word)) >= 2]
        expression = " OR ".join(written + spoken)
        rows = connection.execute(
            "SELECT id, bm25(t, 0, ?, ?, ?, ?) AS score FROM t WHERE t MATCH ? ORDER BY score LIMIT ?",
            (*WEIGHTS, SOUND_WEIGHT, expression, max(limit * 4, 40)),
        ).fetchall()
    finally:
        connection.close()

    lexical = {}
    for address, score in rows:
        item = topics[address]
        haystack = fold(" ".join([address, item["title"], *item.get("aliases", []), item["body"]]))
        matched = [word for word in wanted if stem(word) in haystack or sound(word) in sounds_of[address]]
        if len(matched) >= min(min_terms, len(wanted)):
            lexical[address] = {"score": round(-score, 3), "matched": matched}

    similar = {}
    if semantic:
        from . import semantic as meaning

        if meaning.installed():
            limits = meaning.thresholds()
            visible = {a: t for a, t in topics.items() if include_closed or a in sounds_of}
            similar = meaning.similarities(storage, visible, query) or {}

    order = sorted(lexical, key=lambda a: -lexical[a]["score"])
    by_meaning = sorted((a for a in similar if a in lexical or similar[a] >= limits["alone"]),
                        key=lambda a: -similar[a])
    fused = {}
    for position, address in enumerate(order):
        fused[address] = fused.get(address, 0.0) + 1.0 / (RRF + position)
    for position, address in enumerate(by_meaning):
        fused[address] = fused.get(address, 0.0) + 1.0 / (RRF + position)

    results = []
    for address in sorted(fused, key=lambda a: -fused[a])[:limit]:
        item = topics[address]
        view = view_topic(storage, item)
        results.append({
            "id": address, "title": item["title"], "kind": item["kind"], "state": view["effective_state"],
            "score": round(fused[address] * 1000, 2),
            "matched": lexical.get(address, {}).get("matched", []),
            "similarity": round(similar[address], 3) if address in similar else None,
            "body": item["body"],
        })
    return results


def relevant_context(storage, prompt, exclude=(), limit=3, seen=None, shown=None):
    """Summaries of the topics most relevant to the request, to inject into the turn context.

    Entry criterion: without meaning search, match 2 words (3 in long requests); with it, either be
    very close in meaning, or match the words without being distant in meaning. `seen` maps the topics
    this session already received to the digest of their body: they are skipped unless the body changed.
    The ones injected now go into `shown` the same way.
    """
    from .runtime import digest, summary

    seen = seen or {}
    words = terms(prompt)
    if len(words) < 2:
        return None
    needed = 2 if len(words) < 8 else 3
    from . import semantic as meaning

    limits = meaning.thresholds()
    rows = []
    for row in rank(storage, prompt, limit=limit + len(exclude) + 3 + min(len(seen), 12), min_terms=needed):
        if row["id"] in set(exclude) or seen.get(row["id"]) == digest(row["body"]):
            continue
        similarity = row["similarity"]
        enough_words = len(row["matched"]) >= needed
        if similarity is None:
            keep = enough_words
        else:
            keep = similarity >= limits["strong"] or (enough_words and similarity >= limits["support"])
        if keep:
            rows.append(row)
    rows = rows[:limit]
    if not rows:
        return None
    lines = []
    for row in rows:
        flag = "" if row["state"] == "current" else f" [{row['state']}: check the evidence]"
        lines.append(f"- {row['id']} ({row['title']}){flag}: {summary(row['body'])}")
        if shown is not None:
            shown[row["id"]] = digest(row["body"])
    return lines
