"""Sunshine's configuration file, read and edited the way Sunshine reads it.

One owner for ``sunshine.conf``: the start of sharing, the server settings and
the credentials all go through it. An edit changes only the lines of the
options it sets; comments, blank lines and options it does not know stay.

Sunshine's own rules (``config.cpp``): ``#`` starts a comment anywhere in a
line, the first of two equal options wins, and a value that starts with ``[``
goes on to its matching ``]``, on as many lines as it needs. Without that
bracket Sunshine ignores the option and everything after it.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
import errno
import logging
from pathlib import Path
import re
from typing import NamedTuple

from big_remote_play.utils.secure_io import secure_write_text

_log = logging.getLogger("big-remoteplay")

# Options in which older Big Remote Play versions kept Sunshine's password.
LEGACY_SECRET_KEYS = {"sunshine_password", "credentials"}
_NO_SECRETS = dict.fromkeys(LEGACY_SECRET_KEYS)

_COMMENT = re.compile(r"#[^\n]*")
_LINE = re.compile(r"[^\n]*\n|[^\n]+")


class _Entry(NamedTuple):
    text: str  # the whole lines, as they are in the file
    key: str = ""  # empty: a comment, a blank line or one Sunshine skips
    value: str = ""
    comment: str = ""  # after the value, on its line
    unclosed: bool = False


def _list_end(text: str, start: int) -> int:
    """The position after the bracket that closes the list opened at ``start``, or -1."""
    depth = 0
    for position in range(start, len(text)):
        depth += {"[": 1, "]": -1}.get(text[position], 0)
        if depth == 0:
            return position + 1
    return -1


def _entries(text: str) -> Iterator[_Entry]:
    position = 0
    while line := _LINE.match(text, position):
        code, hash_sign, comment = line.group().partition("#")
        name, equals, value = code.partition("=")
        start, position = position, line.end()
        if not equals or not name.strip():
            yield _Entry(line.group())
            continue
        if not value.lstrip().startswith("["):
            yield _Entry(line.group(), name.strip(), value.strip(), (hash_sign + comment).rstrip("\n"))
            continue
        opening = text.index("[", start + len(name))
        end = _list_end(text, opening)
        if end < 0:
            yield _Entry(line.group(), name.strip(), unclosed=True)
            continue
        position = _LINE.match(text, end - 1).end()  # type: ignore[union-attr]  # the bracket itself is there
        yield _Entry(text[start:position], name.strip(), _COMMENT.sub("", text[opening:end]).strip())


def read(path: Path, errors: str = "strict") -> str:
    """The file's text, ``""`` when there is none; an ``OSError`` when it cannot be read or is not UTF-8."""
    try:
        return path.read_text(encoding="utf-8", errors=errors)
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError as error:
        raise OSError(errno.EILSEQ, "not UTF-8 text", str(path)) from error


def values(text: str) -> dict[str, str]:
    """Each option Sunshine would find in ``text``."""
    found: dict[str, str] = {}
    for entry in _entries(text):
        if entry.key and not entry.unclosed:
            found.setdefault(entry.key, entry.value)
    return found


def edit(text: str, changes: Mapping[str, str | None]) -> str:
    """``text`` with the options of ``changes`` set, or removed where the value is ``None``."""
    written: set[str] = set()
    lines: list[str] = []
    for entry in _entries(text):
        if entry.key not in changes:
            # An unclosed list would hide every option after it from Sunshine.
            lines.append(f"# {entry.text}" if entry.unclosed else entry.text)
            continue
        value = changes[entry.key]
        if value is None or entry.key in written:
            continue
        written.add(entry.key)
        if value == entry.value and not entry.unclosed:
            lines.append(entry.text)
        else:
            lines.append(" ".join(part for part in (entry.key, "=", value, entry.comment) if part) + "\n")
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines += [f"{key} = {value}".rstrip() + "\n" for key, value in changes.items() if value is not None and key not in written]
    return "".join(lines)


def update(path: Path, changes: Mapping[str, str | None]) -> None:
    """Change the options of ``changes`` in the file; the text it had stays in ``<name>.previous``.

    An ``OSError`` means nothing was changed: a file that cannot be read is never written over.
    """
    previous = read(path)
    text = edit(previous, changes)
    if text != previous and previous:
        secure_write_text(f"{path}.previous", edit(previous, _NO_SECRETS))
    if text != previous or not path.exists():
        secure_write_text(str(path), text)
    remove_copied_secrets(path)


def remove_copied_secrets(path: Path) -> None:
    """Take a password of an older version out of the file's ``.previous`` copy."""
    copy = Path(f"{path}.previous")
    try:
        text = read(copy)
        if (clean := edit(text, _NO_SECRETS)) != text:
            secure_write_text(str(copy), clean)
    except OSError as error:
        _log.warning("The copy of Sunshine's older settings was not checked for a password: %s", error)


__all__ = ["LEGACY_SECRET_KEYS", "edit", "read", "remove_copied_secrets", "update", "values"]
