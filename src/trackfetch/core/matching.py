# SPDX-License-Identifier: GPL-3.0-or-later
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..scoring import DEFAULT_METADATA_SCORING

NOISE_BRACKETS_RE = re.compile(
    r"[\(\[]\s*(?:"
    r"official\s+(?:music\s+)?video"
    r"|official\s+audio"
    r"|lyric\s+video"
    r"|lyrics?"
    r"|audio"
    r"|video"
    r"|visuali[sz]er"
    r"|remaster(?:ed)?"
    r"|live"
    r"|radio\s+edit"
    r"|extended\s+mix"
    r"|feat\.?\s+[^\)\]]*"
    r")\s*[\)\]]",
    re.IGNORECASE,
)
FEAT_RE = re.compile(r"\s+(?:feat\.?|featuring)\s+.*$", re.IGNORECASE)


@dataclass(frozen=True)
class ArtistThresholds:
    # candidates whose artist barely resembles the input are usually covers or
    # same-title songs by another act
    min_artist_similarity: float = 0.45


DEFAULT_ARTIST_THRESHOLDS = ArtistThresholds()

MIN_ARTIST_SIMILARITY = DEFAULT_ARTIST_THRESHOLDS.min_artist_similarity


def normalize(text: str) -> str:
    # NFC preserves unicode characters like CJK and accents.
    text = unicodedata.normalize("NFC", text).lower()
    # treat russian ё and е as the same letter.
    text = text.replace("ё", "е")
    text = NOISE_BRACKETS_RE.sub(" ", text)
    text = FEAT_RE.sub(" ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def artist_similarity(input_artist: str, candidate_artist: str) -> float:
    if not candidate_artist:
        return 0.0

    best = similarity(input_artist, candidate_artist)

    for part in re.split(r"[,;&/]| feat\.? | featuring ", candidate_artist):
        part = part.strip()

        if part:
            best = max(best, similarity(input_artist, part))

    return best


def score_metadata(
    input_artist: str,
    input_title: str,
    candidate: dict,
    match_threshold: float,
    title_threshold: float,
    scoring=DEFAULT_METADATA_SCORING,
):
    """Return a scored copy of the candidate, or None if too weak."""
    candidate_title = candidate.get("title") or ""

    if not candidate_title:
        return None

    title_score = similarity(input_title, candidate_title)

    if title_score < title_threshold:
        return None

    candidate_artist = candidate.get("artist") or ""
    artist_score = artist_similarity(
        input_artist,
        candidate_artist,
    )

    # a close title alone must not match a cover or unrelated act; require
    # some artist similarity when both sides name an artist
    if input_artist and candidate_artist:
        if artist_score < MIN_ARTIST_SIMILARITY:
            return None

    overall = title_score * scoring.title_weight + artist_score * scoring.artist_weight

    if overall < match_threshold:
        return None

    scored = dict(candidate)
    scored["score"] = overall
    scored["title_score"] = title_score
    scored["artist_score"] = artist_score

    return scored


def select_best_metadata(
    candidates,
    input_artist: str,
    input_title: str,
    match_threshold: float,
    title_threshold: float,
):
    """Pick the highest scoring candidate that passes both thresholds."""
    best = None

    for candidate in candidates or []:
        if not isinstance(candidate, dict):
            continue

        scored = score_metadata(
            input_artist,
            input_title,
            candidate,
            match_threshold,
            title_threshold,
        )
        swapped = score_metadata(
            input_title,
            input_artist,
            candidate,
            match_threshold,
            title_threshold,
        )

        for result in (scored, swapped):
            if result is None:
                continue

            if best is None or result["score"] > best["score"]:
                best = result

    return best


def fallback_metadata(artist: str, title: str) -> dict:
    return {
        "artist": artist,
        "title": title,
        "album": "",
        "album_artist": artist,
        "track_number": None,
        "release_date": None,
        "duration": None,
        "cover_url": None,
        "source": "input",
        "source_id": None,
        "score": 0.0,
    }
