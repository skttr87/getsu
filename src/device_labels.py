"""
Display labels for microphones: the title, the device kind, and the subtitle.

Windows endpoint names look like "<endpoint word> (<device name>)", for example
"Microphone (Realtek(R) Audio)" or "Headset (HUAWEI FreeBuds SE 4 ANC)". The part inside the
outer parentheses is shown as the title. The kind is the one devices.classify_device() returns
(bus enumerator and endpoint form factor reported by Windows; no device names or vendor IDs).
"""
import re
from typing import Dict, Optional, Tuple

from src.devices import DeviceKind, kind_label

# Windows numbers a repeated endpoint: "2- MPOW Wireless Gaming Headset". The number is not part of the name.
_ORDINAL_RE = re.compile(r"^\s*\d+\s*-\s*")


def _last_group(text: str) -> Optional[Tuple[int, int]]:
    """
    Positions (index of "(", index of the closing ")") of the last top-level bracket group of text.
    Brackets are matched from the end, so a nested group such as "(R)" inside the last group stays inside it.
    Returns None when the text does not end with ")" or the brackets are unbalanced.
    """
    text = text.rstrip()
    if not text.endswith(")"):
        return None
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        char = text[index]
        if char == ")":
            depth += 1
        elif char == "(":
            depth -= 1
            if depth == 0:
                return index, len(text) - 1
    return None


def split_name(full: str) -> Dict[str, str]:
    """
    Split a Windows endpoint name into the device name (title) and the text before it (prefix).
    The title is the content of the LAST top-level bracket group: "Mic in at front panel (Pink) (Realtek(R) Audio)"
    gives title "Realtek(R) Audio" and prefix "Mic in at front panel (Pink)". A name without a usable group (no
    brackets, unbalanced brackets, empty group, or no text before the group) is returned whole as the title.
    """
    span = _last_group(full or "")
    if span is not None:
        start, end = span
        title = full[start + 1:end].strip()
        prefix = full[:start].strip()
        if title and prefix:
            return {"title": title, "prefix": prefix}
    return {"title": full, "prefix": ""}


def strip_ordinal(title: str) -> str:
    """Title without a leading "<number>-" prefix and the spaces around it. A title that is only a number stays as it is."""
    stripped = _ORDINAL_RE.sub("", title, count=1).strip()
    return stripped or title.strip()


def display_titles(full_names) -> Dict[str, str]:
    """
    Display title for each detected microphone (full Windows endpoint name -> title shown in the UI).
    The "<number>-" prefix is dropped, unless two of the given microphones would then show the same title:
    those keep their numbers so they can be told apart. Only the shown title changes; identity and the
    hover text still use the full name.
    """
    names = list(full_names)
    base = {name: split_name(name)["title"] for name in names}
    plain = {name: strip_ordinal(base[name]) for name in names}
    counts: Dict[str, int] = {}
    for title in plain.values():
        counts[title] = counts.get(title, 0) + 1
    return {name: (base[name] if counts[plain[name]] > 1 else plain[name]) for name in names}


def base_subtitle(name: str, kind: str) -> str:
    """Type label for a microphone. For an unknown type the endpoint word ("Line In") is more useful than a generic label."""
    if kind == DeviceKind.OTHER:
        return split_name(name)["prefix"] or kind_label(DeviceKind.OTHER, is_input=True)
    return kind_label(kind, is_input=True)


def subtitle(name: str, kind: str, all_entries: Dict[str, str]) -> str:
    """
    Subtitle for one microphone. The endpoint word is added only when another entry would show the
    same title with the same type label, so duplicates can be told apart.

    all_entries maps every detected full name to its kind (DeviceKind value).
    """
    title = split_name(name)["title"]
    base = base_subtitle(name, kind)
    prefix = split_name(name)["prefix"]
    clash = any(
        other != name
        and split_name(other)["title"] == title
        and base_subtitle(other, other_kind) == base
        for other, other_kind in all_entries.items()
    )
    return f"{base}, {prefix}" if (clash and prefix) else base
