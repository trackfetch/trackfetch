import re
import unicodedata

from unidecode import unidecode

from ...core.matching import normalize, similarity
from ...scoring import DEFAULT_SOUNDCLOUD_SCORING
from .search import normalize_title_text

# version markers only match if the requested title also has them
VERSION_MARKERS = (
    "remix",
    "rmx",
    "bootleg",
    "mashup",
    "cover",
    "karaoke",
    "instrumental",
    "nightcore",
    "sped up",
    "slowed",
    "reverb",
    "live",
    "concert",
    "acoustic",
    "piano version",
    "8d audio",
)

def _transliterate(text) -> str:
    """Latin-script form with Unidecode's apostrophes removed."""
    return unidecode(text or "").replace("'", "")


def _cross_script_similarity(a: str, b: str) -> float:
    return max(
        similarity(a, b),
        similarity(_transliterate(a), _transliterate(b)),
    )


def _contains_artist(artist: str, text: str) -> bool:
    if not artist or not text:
        return False

    forms = zip(
        (artist, _transliterate(artist)),
        (text, _transliterate(text)),
        strict=False,
    )

    for artist_form, text_form in forms:
        normalized_artist = normalize(artist_form)
        normalized_text = normalize(text_form)

        if normalized_artist and normalized_artist in normalized_text:
            return True

    return False


def _title_variants(candidate):
    """Plausible song-title forms, stripping an ``Artist - `` prefix."""
    raw = candidate.get("raw_title") or candidate.get("title") or ""
    track = candidate.get("title") or ""
    variants = []

    for value in (track, raw):
        value = normalize_title_text(value)

        if value and value not in variants:
            variants.append(value)

        if " - " in value:
            remainder = value.split(" - ", 1)[1].strip()

            if remainder and remainder not in variants:
                variants.append(remainder)

        if " – " in value:
            remainder = value.split(" – ", 1)[1].strip()

            if remainder and remainder not in variants:
                variants.append(remainder)

    return variants


def _candidate_artist_names(candidate):
    names = []

    for name in [candidate.get("artist"), *(candidate.get("artists") or [])]:
        if name and name not in names:
            names.append(name)

    uploader = candidate.get("uploader")

    if uploader and uploader not in names:
        names.append(uploader)

    # ``Artist - Track`` carries artist evidence in the title prefix
    raw = candidate.get("raw_title") or candidate.get("title") or ""

    for separator in (" - ", " – "):
        if separator in raw:
            prefix = raw.split(separator, 1)[0].strip()

            if prefix and prefix not in names:
                names.append(prefix)

            break

    return names


def _tokens(text):
    return normalize(text).split()


def _strip_artist_prefix(tokens, artist):
    """Drop leading artist tokens, in either script."""
    artist_tokens = set(_tokens(artist)) | set(_tokens(_transliterate(artist)))

    if not artist_tokens:
        return tokens

    index = 0

    while index < len(tokens) and tokens[index] in artist_tokens:
        index += 1

    return tokens[index:]


def _contiguous_index(haystack, needle):
    if not needle or len(needle) > len(haystack):
        return None

    for start in range(len(haystack) - len(needle) + 1):
        if haystack[start:start + len(needle)] == needle:
            return start

    return None


def _fuzzy_window(needle, haystack, scoring=DEFAULT_SOUNDCLOUD_SCORING):
    """Best same-length window by similarity, as ``(index, score)`` or None."""
    threshold = scoring.fuzzy_window_threshold

    if not needle or not haystack or len(needle) > len(haystack):
        return None

    best = None

    for start in range(len(haystack) - len(needle) + 1):
        window = " ".join(haystack[start:start + len(needle)])
        score = similarity(" ".join(needle), window)

        if score >= threshold and (best is None or score > best[1]):
            best = (start, score)

    return best


def _align_variant(variant, title, artist):
    """Title tokens in a variant as ``(expected, variant_tokens, ratio, start)`` or None."""
    expected = _tokens(title)

    if not expected:
        return None

    variant_tokens = _strip_artist_prefix(_tokens(variant), artist)
    # latin form catches a latin-only upload of a cyrillic title, and the reverse
    expected_latin = _tokens(_transliterate(title))
    variant_latin = _strip_artist_prefix(
        _tokens(_transliterate(variant)),
        artist,
    )

    if not variant_tokens and not variant_latin:
        return None

    ratio = _cross_script_similarity(title, variant)
    start = _contiguous_index(variant_tokens, expected)

    if start is None and expected_latin:
        latin_start = _contiguous_index(variant_latin, expected_latin)

        if latin_start is not None:
            start = latin_start
            expected = expected_latin
            variant_tokens = variant_latin

    if start is None:
        # transliteration varies ("горбачёв" -> "gorbachiov" vs "gorbachev")
        fuzzy = _fuzzy_window(expected_latin, variant_latin)

        if fuzzy is not None:
            start, score = fuzzy
            expected = expected_latin
            variant_tokens = variant_latin
            ratio = max(ratio, score)

    return expected, variant_tokens, ratio, start


def _out_of_order_score(expected, variant_tokens, ratio, scoring):
    expected = set(expected)
    variant_set = set(variant_tokens)
    overlap = len(expected & variant_set)

    if overlap == 0:
        return 0.0

    recall = overlap / len(expected)
    precision = overlap / len(variant_set)
    f1 = (
        2 * recall * precision / (recall + precision)
        if recall + precision
        else 0.0
    )
    return max(ratio, f1) * scoring.ordered_words_discount


def _aligned_score(start, expected, variant_tokens, title, ratio, scoring):
    if start > 0:
        # words before the title: "another song" is not "song"
        return ratio * scoring.leading_words_penalty

    trailing = len(variant_tokens) - (start + len(expected))

    if trailing > scoring.trailing_words_limit:
        return ratio * scoring.trailing_words_penalty

    # upload suffixes ("- Kissvk.com", "[HQ]") drag down raw similarity;
    # compare just the matched prefix
    prefix = " ".join(variant_tokens[start:start + len(expected)])
    return max(ratio, _cross_script_similarity(title, prefix))


def _title_variant_score(variant, title, artist, scoring=DEFAULT_SOUNDCLOUD_SCORING):
    aligned = _align_variant(variant, title, artist)

    if aligned is None:
        return 0.0

    expected, variant_tokens, ratio, start = aligned

    if start is None and _transliterate(title) != title:
        # latin upload of a cyrillic title has no shared tokens, but high
        # transliterated similarity still counts
        if ratio >= scoring.latin_similarity_floor:
            return ratio

    if start is None:
        return _out_of_order_score(expected, variant_tokens, ratio, scoring)

    return _aligned_score(start, expected, variant_tokens, title, ratio, scoring)


def _title_score(candidate, title, artist="", scoring=DEFAULT_SOUNDCLOUD_SCORING):
    variants = _title_variants(candidate)

    if not variants:
        return 0.0

    return max(
        _title_variant_score(variant, title, artist, scoring)
        for variant in variants
    )


def _version_markers(text):
    """Version markers in raw text; light normalization keeps ``(live)`` visible."""
    text = unicodedata.normalize("NFC", text or "").lower()
    text = text.replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    normalized = f" {text} "
    found = set()

    for marker in VERSION_MARKERS:
        if f" {marker} " in normalized:
            found.add(marker)

    return found


def is_version_mismatch(candidate, title):
    """Whether the upload is an unrequested remix, cover, live take, etc."""
    candidate_text = " ".join(
        [
            candidate.get("raw_title") or "",
            candidate.get("title") or "",
        ]
    )
    requested = _version_markers(title or "")
    present = _version_markers(candidate_text)

    return bool(present - requested)
