import argparse
import re
import textwrap

from . import colors

HELP_POSITION = 30

_HEADING = re.compile(r"^[A-Za-z][A-Za-z -]*:$")
_OPTION_HEADER = re.compile(r"^((?:-[^\s,]+(?:,\s*)?)+)(.*)$")
_OPTION_LINE = re.compile(r"^  (\S.*?)( {2,})(\S.*)$")
_CHOICES = re.compile(r"\{[^{}]*\}")
_DEFAULT = re.compile(r"\(default(?::[^)]*)?\)")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text):
    return _ANSI.sub("", text)


def _paint(text, role, *attrs):
    if not text:
        return text

    styles = [role, *attrs]

    if role == "dim" or "dim" in attrs:
        styles.append("dim")

    return colors.paint(text, *styles)


def _paint_defaults(text):
    parts = re.split(r"(\(default(?::[^)]*)?\))", text)
    pieces = []

    for part in parts:
        if not part:
            continue

        role = "default" if _DEFAULT.fullmatch(part) else "text"
        pieces.append(_paint(part, role))

    return "".join(pieces)


def _paint_metavar(rest):
    # keep leading whitespace outside escapes so bare spaces stay plain
    stripped = rest.lstrip()
    lead = rest[: len(rest) - len(stripped)]
    pieces = []

    for part in re.split(r"(\{[^{}]*\})", stripped):
        if not part:
            continue

        if _CHOICES.fullmatch(part):
            pieces.append(_paint(part, "choices", "bold"))

        else:
            pieces.append(_paint(part, "metavar"))

    return lead + "".join(pieces)


def _paint_header(header):
    match = _OPTION_HEADER.match(header)

    if not match:
        return _paint_metavar(header)

    flags, rest = match.groups()

    return _paint(flags, "flag", "bold") + _paint_metavar(rest)


def _paint_usage(line):
    match = re.match(r"^(\s*)(usage:)(\s+)(\S+)(.*)$", line)

    if not match:
        return _paint(line, "dim")

    indent, word, space, prog, tail = match.groups()

    return "".join(
        (
            indent,
            _paint(word, "heading", "bold"),
            space,
            _paint(prog, "prog", "bold"),
            _paint(tail, "dim"),
        )
    )


def _paint_example(line):
    match = re.match(r"^(\s*)(\S+)(.*)$", line)

    if not match:
        return line

    indent, prog, tail = match.groups()

    return (
        f"{indent}{_paint(prog, 'prog', 'bold')}"
        f"{_paint_defaults(tail)}"
    )


def _paint_option(line):
    match = _OPTION_LINE.match(line)

    if not match:
        # A flag too long for the help column: the whole line is the header.
        return f"  {_paint_header(line[2:].rstrip())}"

    header, padding, description = match.groups()

    return (
        f"  {_paint_header(header)}"
        f"{padding}{_paint_defaults(description)}"
    )


def colorize_help(text):
    if not colors.color_enabled():
        return text

    lines = []
    section = None

    for line in text.split("\n"):
        stripped = line.strip()

        if not stripped:
            lines.append(line)

        elif line.startswith("usage:"):
            lines.append(_paint_usage(line))

        elif _HEADING.match(stripped):
            section = stripped[:-1].strip().lower()
            lines.append(_paint(stripped, "heading", "bold"))

        elif section == "config" and line.startswith("  "):
            lines.append("  " + _paint(stripped, "dim"))

        elif section == "config":
            lines.append(_paint(stripped, "dim"))

        elif section == "examples":
            lines.append(_paint_example(line))

        elif line.startswith("  -"):
            lines.append(_paint_option(line))

        else:
            lines.append(_paint_defaults(line))

    return "\n".join(lines)


class TrackFetchHelpFormatter(argparse.RawDescriptionHelpFormatter):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_help_position", HELP_POSITION)
        super().__init__(*args, **kwargs)

    def _fill_text(self, text, width, indent):
        wrapped = []
        paragraph = []

        def flush():
            if paragraph:
                wrapped.extend(
                    textwrap.wrap(
                        " ".join(paragraph),
                        width=max(width, 40),
                        initial_indent=indent,
                        subsequent_indent=indent,
                    )
                )
                paragraph.clear()

        for line in text.split("\n"):
            stripped = line.strip()

            if not stripped:
                flush()
                wrapped.append("")

            elif line.startswith(" ") or stripped.endswith(":"):
                flush()
                wrapped.append(indent + line)

            else:
                paragraph.append(stripped)

        flush()

        return "\n".join(wrapped)

    def format_help(self):
        return colorize_help(super().format_help())
