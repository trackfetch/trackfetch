# SPDX-License-Identifier: GPL-3.0-or-later
def milliseconds_to_seconds(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)

    except (TypeError, ValueError):
        return None

    if number < 0:
        return None

    return int(round(number / 1000))


def seconds(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None

    try:
        number = float(value)

    except (TypeError, ValueError):
        return None

    if number < 0:
        return None

    return int(round(number))
