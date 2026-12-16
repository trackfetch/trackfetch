from pathlib import Path

import requests
from mutagen.id3 import SYLT, USLT

from ..config_pkg.constants import (
    DEFAULT_LYRICS_TYPE,
    DEFAULT_MATCH_THRESHOLD,
    DEFAULT_TITLE_THRESHOLD,
    LRC_TIMESTAMP_RE,
    LRCLIB_SEARCH_URL,
    LYRICS_LANGUAGE,
    LYRICS_TIMEOUT,
    M4A_LYRICS_KEY,
    M4A_SYNCED_LYRICS_KEY,
    OPUS_LYRICS_KEY,
    OPUS_SYNCED_LYRICS_KEY,
    USER_AGENT,
)
from ..core.matching import score_metadata
from ..errors import ProviderError
from ..providers.search import query_variants
from ..scoring import DEFAULT_LYRICS_SCORING


def lrc_fraction_to_ms(fraction: str) -> int:
    if not fraction:
        return 0

    return int(fraction.ljust(3, "0")[:3])


def parse_synced_lyrics(text: str):
    """Parse LRC text into (line, timestamp_ms) pairs."""
    entries = []

    for line in (text or "").splitlines():
        timestamps = LRC_TIMESTAMP_RE.findall(line)

        if not timestamps:
            # metadata tags like [ar:Artist] have no timestamp
            continue

        lyric = LRC_TIMESTAMP_RE.sub("", line).strip()

        if not lyric:
            continue

        for minutes, seconds, fraction in timestamps:
            timestamp = (
                int(minutes) * 60_000
                + int(seconds) * 1000
                + lrc_fraction_to_ms(fraction)
            )
            entries.append((lyric, timestamp))

    entries.sort(key=lambda entry: entry[1])

    return entries


def select_lyrics(results, artist: str, title: str, duration=None, scoring=DEFAULT_LYRICS_SCORING):
    """Pick the best LRCLIB result, preferring synced lyrics on ties."""
    best = None

    for item in results or []:
        if not isinstance(item, dict) or item.get("instrumental"):
            continue

        candidate = {
            "title": item.get("trackName") or "",
            "artist": item.get("artistName") or "",
        }
        scored = score_metadata(
            artist,
            title,
            candidate,
            DEFAULT_MATCH_THRESHOLD,
            DEFAULT_TITLE_THRESHOLD,
        )

        if scored is None:
            continue

        score = scored["score"]
        item_duration = item.get("duration")

        if duration is not None and item_duration is not None:
            try:
                difference = abs(float(item_duration) - float(duration))

            except (TypeError, ValueError):
                difference = None

            if difference is not None:
                if difference <= scoring.close_duration_limit:
                    score += scoring.close_duration_bonus

                elif difference <= scoring.near_duration_limit:
                    score += scoring.near_duration_bonus

        plain = (item.get("plainLyrics") or "").strip()
        synced = (item.get("syncedLyrics") or "").strip()
        synced_entries = parse_synced_lyrics(synced)

        if not plain and synced_entries:
            # some sources only return timed lyrics; strip timestamps for plain text
            plain = "\n".join(line for line, _ in synced_entries)

        if not plain and not synced_entries:
            continue

        lyrics = {
            "plain": plain or None,
            "synced": synced or None,
            "score": score,
        }

        if best is None or lyrics["score"] > best["score"]:
            best = lyrics

        elif lyrics["score"] == best["score"]:
            if lyrics["synced"] and not best["synced"]:
                best = lyrics

    return best


def _lyrics_request(session, params, headers, timeout):
    """Run one LRCLIB search and return its result list."""
    try:
        if session is not None:
            response = session.get(
                LRCLIB_SEARCH_URL,
                params=params,
                headers=headers,
                timeout=timeout,
            )
        else:
            response = requests.get(
                LRCLIB_SEARCH_URL,
                params=params,
                headers=headers,
                timeout=timeout,
            )

    except requests.RequestException as error:
        raise ProviderError(f"lyrics request failed: {error}") from error

    status = getattr(response, "status_code", 200)

    if status == 404:
        return []

    if status >= 400:
        raise ProviderError(f"lyrics source returned HTTP {status}")

    try:
        results = response.json()

    except (TypeError, ValueError) as error:
        raise ProviderError("lyrics source returned invalid JSON") from error

    if isinstance(results, dict):
        results = results.get("data") or []

    return results


def lyrics_queries(artist: str, title: str):
    """Return LRCLIB search params, most specific first; relaxed variants follow."""
    attempts = []

    def add(params):
        if params and params not in attempts:
            attempts.append(params)

    add({"track_name": title} if title else None)

    for variant in query_variants(artist, title):
        add({"q": variant})

    return attempts


def fetch_lyrics(
    artist: str,
    title: str,
    runtime=None,
    timeout: float = LYRICS_TIMEOUT,
    duration=None,
):
    """Look up lyrics on LRCLIB; network or server errors raise ProviderError."""
    headers = {"User-Agent": USER_AGENT}
    session = runtime.session if runtime is not None else None
    best = None

    for params in lyrics_queries(artist, title):
        if runtime is not None:
            runtime.limiter.wait("lrclib")

        results = _lyrics_request(session, params, headers, timeout)
        selected = select_lyrics(results, artist, title, duration)

        if selected is None:
            continue

        if best is None or selected["score"] > best["score"]:
            best = selected

        elif selected["score"] == best["score"]:
            if selected.get("synced") and not best.get("synced"):
                best = selected

        if best.get("synced"):
            break

    return best


def split_lyrics(lyrics):
    """Return (plain, timed entries), deriving plain text from timed lyrics."""
    plain = (lyrics.get("plain") or "").strip()
    synced_entries = parse_synced_lyrics(lyrics.get("synced") or "")

    if not plain and synced_entries:
        plain = "\n".join(line for line, _ in synced_entries)

    return plain, synced_entries


def tag_lyrics_text(plain, lrc, lyrics_type):
    if lyrics_type == "inline" and lrc:
        return lrc

    return plain


def write_lrc_sidecar(
    audio_path,
    lyrics,
    lyrics_type=DEFAULT_LYRICS_TYPE,
):
    """Write a .lrc sidecar next to the audio in sidecar mode."""
    if lyrics_type != "sidecar":
        return None

    path = Path(audio_path).with_suffix(".lrc")
    synced = lrc_text(lyrics or {})

    if not synced:
        path.unlink(missing_ok=True)
        return None

    path.write_text(synced.rstrip() + "\n", encoding="utf-8")

    return path


def add_mp3_lyrics(audio, lyrics, lyrics_type=DEFAULT_LYRICS_TYPE):
    """Add or replace USLT/SYLT frames without touching other ID3 tags."""
    if not lyrics:
        # don't delete existing lyrics when none were found
        return

    plain, synced_entries = split_lyrics(lyrics)

    if not plain and not synced_entries:
        return

    audio.delall("USLT")
    audio.delall("SYLT")

    text = tag_lyrics_text(plain, lrc_text(lyrics), lyrics_type)

    if text:
        audio.add(
            USLT(
                encoding=1,
                lang=LYRICS_LANGUAGE,
                desc="",
                text=text,
            )
        )

    if synced_entries:
        audio.add(
            SYLT(
                encoding=1,
                lang=LYRICS_LANGUAGE,
                format=2,
                type=1,
                desc="",
                text=synced_entries,
            )
        )


def lrc_text(lyrics):
    """Return raw timed lyrics text, or None."""
    synced = (lyrics.get("synced") or "").strip()

    return synced or None


def add_m4a_lyrics(audio, lyrics, lyrics_type=DEFAULT_LYRICS_TYPE):
    """Add or replace lyrics atoms: plain text in ©lyr, LRC in SYNCEDLYRICS."""
    if not lyrics:
        # don't delete existing lyrics when none were found
        return

    plain, synced_entries = split_lyrics(lyrics)

    if not plain and not synced_entries:
        return

    for key in (M4A_LYRICS_KEY, M4A_SYNCED_LYRICS_KEY):
        if key in audio:
            del audio[key]

    synced = lrc_text(lyrics)
    text = tag_lyrics_text(plain, synced, lyrics_type)

    if text:
        audio[M4A_LYRICS_KEY] = [text]

    if synced_entries and synced:
        audio[M4A_SYNCED_LYRICS_KEY] = [synced.encode("utf-8")]


def add_opus_lyrics(audio, lyrics, lyrics_type=DEFAULT_LYRICS_TYPE):
    """Add or replace LYRICS/SYNCEDLYRICS comments in an Ogg Opus/Vorbis file."""
    if not lyrics:
        # don't delete existing lyrics when none were found
        return

    plain, synced_entries = split_lyrics(lyrics)

    if not plain and not synced_entries:
        return

    for key in (OPUS_LYRICS_KEY, OPUS_SYNCED_LYRICS_KEY):
        if key in audio:
            del audio[key]

    synced = lrc_text(lyrics)
    text = tag_lyrics_text(plain, synced, lyrics_type)

    if text:
        audio[OPUS_LYRICS_KEY] = text

    if synced_entries and synced:
        audio[OPUS_SYNCED_LYRICS_KEY] = synced
