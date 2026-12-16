# SPDX-License-Identifier: GPL-3.0-or-later
from ..core.matching import select_best_metadata

MIN_TITLE_TOKENS = 2
MAX_RELAXED_QUERIES = 5


def query_variants(artist: str, title: str):
    """Return free-text query variants, most specific first."""
    artist = " ".join((artist or "").split())
    title = " ".join((title or "").split())
    variants = []

    def add(value):
        value = " ".join((value or "").split())

        if value and value not in variants:
            variants.append(value)

    add(f"{artist} {title}")
    add(f"{title} {artist}")
    add(title)

    words = title.split()

    for end in range(len(words) - 1, MIN_TITLE_TOKENS - 1, -1):
        add(" ".join(words[:end]))

    return variants[:MAX_RELAXED_QUERIES]


def has_match(candidates, artist: str, title: str, config):
    return (
        select_best_metadata(
            candidates,
            artist,
            title,
            config.match_threshold,
            config.title_threshold,
        )
        is not None
    )


def candidate_key(candidate: dict):
    return (
        candidate.get("source"),
        candidate.get("source_id"),
        candidate.get("artist"),
        candidate.get("title"),
    )


def search_variants(fetch, artist: str, title: str, config, strict_query=None):
    """Try strict then relaxed queries, returning collected candidates if none match."""
    collected = []
    seen = set()

    def consider(query):
        candidates = fetch(query)

        for candidate in candidates or []:
            if not isinstance(candidate, dict):
                continue

            key = candidate_key(candidate)

            if key in seen:
                continue

            seen.add(key)
            collected.append(candidate)

        if candidates and has_match(candidates, artist, title, config):
            return candidates

        return None

    if strict_query:
        matched = consider(strict_query)

        if matched is not None:
            return matched

    for query in query_variants(artist, title):
        matched = consider(query)

        if matched is not None:
            return matched

    return collected
