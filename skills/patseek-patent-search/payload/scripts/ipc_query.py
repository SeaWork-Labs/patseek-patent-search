"""Accept compact and spaced IPC inputs without rewriting the query language."""

import re


_FIELD = re.compile(r"([A-Z][A-Z0-9_]*)\s*[:=]", re.IGNORECASE)
_CODE = r"[A-HY]\d{2}[A-Z]?(?:\s*\d+(?:\s*/\s*\d+)?)?"
_ATOM = rf"(?:{_CODE}|\"\s*{_CODE}\s*\"|'\s*{_CODE}\s*')"
_IPC_VALUE = re.compile(rf"\s*{_ATOM}(?:\s+OR\s+{_ATOM})*\s*", re.IGNORECASE)
_BARE_CODE = re.compile(rf"{_CODE}(?=$|[\s)])", re.IGNORECASE)
_GROUP_CODE = re.compile(
    r"([A-HY]\d{2}[A-Z])\s*(\d+)(?:\s*/\s*(\d+))?",
    re.IGNORECASE,
)


def _quoted_end(text: str, start: int) -> int | None:
    quote = text[start]
    cursor = start + 1
    while cursor < len(text):
        if text[cursor] == "\\":
            cursor += 2
        elif text[cursor] == quote:
            return cursor + 1
        else:
            cursor += 1
    return None


def _parenthesized_end(text: str, start: int) -> int | None:
    depth = 0
    cursor = start
    while cursor < len(text):
        character = text[cursor]
        if character in "\"'":
            end = _quoted_end(text, cursor)
            if end is None:
                return None
            cursor = end
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return cursor + 1
        cursor += 1
    return None


def _normalize_value(value: str) -> str | None:
    # Only known code/OR lists are changed. Preserve unsupported expressions,
    # wildcards and prose so this adapter does not introduce new semantics.
    if not _IPC_VALUE.fullmatch(value):
        return None

    def spaced_code(match: re.Match) -> str:
        subclass, main_group, subgroup = match.groups()
        code = f"{subclass.upper()} {main_group}"
        if subgroup is not None:
            code += f"/{subgroup}"
        return code

    return _GROUP_CODE.sub(spaced_code, value)


def normalize_ipc_query(query: str) -> str:
    """Use the spaced IPC form required by the current CN and World indexes.

    Keep boolean operators, field scopes and literal text. NOT is a logical
    scope and can contain an IPC clause; all other non-IPC fields are opaque.
    No search, validation error or retry is introduced by normalization.
    """
    replacements: list[tuple[int, int, str]] = []
    cursor = 0
    while cursor < len(query):
        character = query[cursor]
        if character in "\"'":
            end = _quoted_end(query, cursor)
            if end is None:
                break
            cursor = end
            continue

        boundary = cursor == 0 or query[cursor - 1].isspace() or query[cursor - 1] in "()"
        field = _FIELD.match(query, cursor) if boundary else None
        if field is None:
            cursor += 1
            continue
        name = field.group(1).upper()
        field_start = cursor
        cursor = field.end()
        if name == "NOT":
            continue

        while cursor < len(query) and query[cursor].isspace():
            cursor += 1
        if cursor == len(query):
            break
        start = cursor
        if query[start] == "(":
            end = _parenthesized_end(query, start)
            if end is None:
                break
            value_start, value_end = start + 1, end - 1
        elif query[start] in "\"'":
            end = _quoted_end(query, start)
            if end is None:
                break
            value_start, value_end = start, end
        else:
            code = _BARE_CODE.match(query, start) if name == "IPC" else None
            end = code.end() if code else start
            if code is None:
                while end < len(query) and not query[end].isspace() and query[end] not in "()":
                    end += 1
            value_start, value_end = start, end
        if name == "IPC":
            value = query[value_start:value_end]
            normalized = _normalize_value(value)
            if normalized is not None:
                normalized = normalized.strip()
                if normalized[0] in "\"'" and _quoted_end(normalized, 0) == len(normalized):
                    normalized = normalized[1:-1].strip()
                # Bare spaced codes and IPC:(...) lose their field scope in
                # the legacy parser. Use its existing, reliable IPC=(...) form.
                clause = f"IPC=({normalized})"
                if clause != query[field_start:end]:
                    replacements.append((field_start, end, clause))
        cursor = max(end, start + 1)

    if not replacements:
        return query
    parts = []
    previous = 0
    for start, end, value in replacements:
        parts.extend((query[previous:start], value))
        previous = end
    parts.append(query[previous:])
    return "".join(parts)
