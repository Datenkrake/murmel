"""Corrections to offer for a word selected in the learn window (learn.py).

Most personal first: the words already taught (Names and terms), the words
of the dictation history, the selection joined into one word (the model
likes to split compounds and names: "Daten Krake"), then the spelling
dictionary in the sentence's language (spell.py).
"""
import collections
import difflib
import re

import spell

LIMIT = 5


def _close(word, pool, n=3, cutoff=0.72):
    """Entries of pool that look like word, spaces and case aside."""
    flat = {re.sub(r"\s+", "", w).lower(): w for w in pool}
    hits = difflib.get_close_matches(re.sub(r"\s+", "", word).lower(), list(flat), n=n, cutoff=cutoff)
    return [flat[h] for h in hits]


def history_words(entries, min_count=2):
    """Words dictated at least min_count times (from history.load), most often first."""
    counts = collections.Counter(w for e in entries for w in re.findall(r"[^\W\d_][\w\-]+", e.get("text", "")))
    return [w for w, c in counts.most_common() if c >= min_count]


def joined(selected):
    """Two words as one: the model likes to split compounds and names."""
    parts = selected.split()
    if len(parts) != 2:
        return []
    one = "".join(parts)
    return [one[0].upper() + one[1:].lower(), "-".join(parts)]


def suggestions(selected, sentence, terms=(), history=(), limit=LIMIT):
    """Up to limit corrections for selected, the most likely first."""
    selected = selected.strip(" .,;:!?…")
    if not selected:
        return []
    out = []
    out += _close(selected, terms)
    out += joined(selected)
    out += _close(selected, history, cutoff=0.8)
    lang = spell.language_of(sentence) if len(selected.split()) <= 2 else None
    if lang:
        probe = selected if " " not in selected else "".join(selected.split())
        if not spell.known(lang, probe):
            def like(w):
                return difflib.SequenceMatcher(None, probe.lower(), w.lower()).ratio()
            found = [w for w in spell.suggest(lang, probe, n=10) if like(w) >= 0.6 and not w.startswith("-")]
            out += sorted(found, key=like, reverse=True)
    seen, unique = {selected.lower()}, []
    for s in out:
        if s and s.lower() not in seen:
            seen.add(s.lower())
            unique.append(s)
    return unique[:limit]
