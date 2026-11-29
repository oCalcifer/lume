"""Busca com ordenação por relevância (SQLite FTS5 em memória, sem dependências externas).

O índice é montado a cada consulta a partir dos arquivos de memory/topics, então nunca fica
desatualizado. Acentos e maiúsculas são ignorados. Títulos e aliases pesam mais que o texto.
"""

import re
import sqlite3
import unicodedata

from .records import repository, view_topic

WORD = re.compile(r"[0-9a-zà-öø-ÿ]+", re.IGNORECASE)
# Palavras frequentes que não ajudam a achar um assunto (português e inglês).
STOPWORDS = set("""
a o e as os um uma uns umas de da do das dos em no na nos nas por pelo pela pelos pelas para pra pro
com sem sob sobre entre ate que qual quais quem onde quando como porque porquê pois se ser sao era foi
sera estar esta estao estava ter tem tinha vai vou vamos ir isso isto esse essa esses essas este estes
aquele aquela aquilo ele ela eles elas eu voce voces nos meu minha seu sua nosso nossa dele dela mais
menos muito muita muitos muitas pouco tambem ja ainda so agora entao aqui ali la sim nao nem mas ou
fazer faz fez feito ver vê olha tipo coisa coisas beleza bom boa ok tá ta né ne ai aí the and for with
this that what how why when where which are was were have has had you your our their from into about
""".split())
WEIGHTS = (5.0, 3.0, 1.0)  # título, aliases, texto
SOUND_WEIGHT = 1.5         # coincidência só pelo som (erro de transcrição de voz)
RRF = 60                   # constante da combinação por posição (Reciprocal Rank Fusion)
# Limites de similaridade vêm do perfil do modelo instalado (semantic.thresholds()):
# alone: entrar na busca sem palavra em comum; strong: injetar só pelo sentido;
# support: mínimo para injetar um resultado que veio por palavras.


def fold(text):
    """Minúsculas e sem acentos, para comparar palavras."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


SOUND_RULES = (  # ordem importa; aplicadas a palavras já sem acento e em minúsculas
    (r"ph", "f"), (r"th", "t"), (r"ch", "x"), (r"sh", "x"), (r"lh", "l"), (r"nh", "n"),
    (r"qu", "k"), (r"gu(?=[ei])", "g"), (r"c(?=[ei])", "s"), (r"c", "k"), (r"ss", "s"), (r"sc(?=[ei])", "s"),
    (r"z", "s"), (r"w", "v"), (r"y", "i"), (r"h", ""),
    (r"ei", "e"), (r"ou", "o"),     # ditongos que a fala reduz: traseira ~ trasera
    (r"[mn](?=[^aeiou]|$)", ""),    # nasal antes de consoante ou no fim: fans ~ fãs, fonte ~ fote
    (r"(.)\1+", r"\1"),             # letras repetidas
    (r"(?<=..)(?:[aeo]s?|s)$", ""),  # uma terminação de gênero ou plural: relatórios ~ relatório
)


def sound(word):
    """Chave de som aproximada (português e inglês), para tolerar erros de transcrição de voz."""
    key = word
    for pattern, replacement in SOUND_RULES:
        key = re.sub(pattern, replacement, key)
    return key or word


def stem(word):
    """Começo da palavra usado na busca, para casar plural e gênero (relatórios ~ relatório)."""
    # Corta até 3 letras do fim de palavras longas: organizações ~ organização, relatórios ~ relatório.
    return word[:max(5, len(word) - 3)] if len(word) >= 7 else word


def terms(text, limit=24):
    """Palavras significativas do texto, na ordem, sem repetição."""
    seen = []
    for word in WORD.findall(fold(text)):
        if len(word) >= 3 and word not in STOPWORDS and word not in seen:
            seen.append(word)
    return seen[:limit]


def rank(storage, query, limit=10, min_terms=1, include_closed=False, semantic=True):
    """Assuntos ordenados por relevância para a consulta: palavra e, se disponível, sentido.

    `min_terms` exige que um resultado só por palavra contenha pelo menos esse número de palavras
    da consulta. Com a busca por sentido instalada, as duas listas são combinadas por posição (RRF),
    e um assunto parecido no sentido entra mesmo sem palavra em comum (similaridade >= limite alone do perfil).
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


def relevant_context(storage, prompt, exclude=(), limit=3, excerpt=260):
    """Trechos dos assuntos mais relevantes para o pedido, para injetar no contexto do turno.

    Critério para entrar: sem busca por sentido, coincidir em 2 palavras (3 em pedidos longos);
    com ela, ou ser bem parecido no sentido, ou coincidir nas palavras sem ser distante no sentido.
    """
    words = terms(prompt)
    if len(words) < 2:
        return None
    needed = 2 if len(words) < 8 else 3
    from . import semantic as meaning

    limits = meaning.thresholds()
    rows = []
    for row in rank(storage, prompt, limit=limit + len(exclude) + 3, min_terms=needed):
        if row["id"] in set(exclude):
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
        body = " ".join(row["body"].split())
        text = body if len(body) <= excerpt else body[:excerpt].rsplit(" ", 1)[0] + " [...]"
        flag = "" if row["state"] == "current" else f" [{row['state']}: confira a evidência]"
        lines.append(f"- {row['id']} ({row['title']}){flag}: {text}")
    return lines
