"""Bounded YAML data profile for bank records and Yaksh's block-style dumps.

Only string-keyed block mappings, sequences, scalar lists and plain, quoted or
block scalars are data. No tag resolution, object constructors, aliases, merge
keys or implicit date conversions. Unsupported syntax fails the entire import.
"""
import json
import math
import re

MAX_TEXT = 2 * 1024 * 1024
MAX_QUESTIONS = 200
_KEY = re.compile(r'([a-zA-Z_][\w-]*):(?:\s+|$)')
_NUMBER = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?', re.ASCII)
_INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]')


_SPACE = re.compile(r'\s*')
_QUOTED = re.compile(r"'(?:[^']|'')*'")
_FLOW_END = re.compile(r'[,\]]|\s#')
_COMMENT = re.compile(r'\s#')


def _inline(text, start=0, depth=0):
    """Keep one cursor per flow sequence, never copy the remaining input."""
    if depth > 12 or start >= len(text):
        raise ValueError
    if text[start] == '[':
        items, pos = [], _SPACE.match(text, start + 1).end()
        while not text.startswith(']', pos):
            if len(items) >= MAX_QUESTIONS:
                raise ValueError
            item, pos = _inline(text, pos, depth + 1)
            items.append(item)
            pos = _SPACE.match(text, pos).end()
            if text.startswith(',', pos):
                pos = _SPACE.match(text, pos + 1).end()
            elif not text.startswith(']', pos):
                raise ValueError
        return items, pos + 1
    if text[start] == '"':
        value, pos = json.JSONDecoder().raw_decode(text, start)
        if _INVALID.search(value):
            raise ValueError
        return value, pos
    if text[start] == "'":
        match = _QUOTED.match(text, start)
        if not match:
            raise ValueError
        return match[0][1:-1].replace("''", "'"), match.end()
    if text[start] in '!&*#%{}|>@`],':
        raise ValueError
    end = (_FLOW_END if depth else _COMMENT).search(text, start)
    pos = end.start() if end else len(text)
    value = text[start:pos].strip()
    if not value or ': ' in value or value.endswith(':') or value.lower() in ('.nan', '.inf', '+.inf', '-.inf'):
        raise ValueError
    if value.lower() in ('true', 'false'):
        return value.lower() == 'true', pos
    if value.lower() in ('null', '~'):
        return None, pos
    if _NUMBER.fullmatch(value):
        if len(value) > 100:
            raise ValueError
        number = float(value) if any(c in value for c in '.Ee') else int(value)
        if not math.isfinite(number):
            raise ValueError
        return number, pos
    return value, pos


def _list_item(line):
    return line == '-' or line.startswith('- ')


class _Document:
    def __init__(self, lines):
        self.lines = lines
        self.index = 0

    def peek(self):
        while self.index < len(self.lines):
            line = self.lines[self.index]
            body = line.lstrip(' ')
            if body and not body.startswith('#'):
                if body.startswith('\t'):
                    raise ValueError
                return len(line) - len(body), body.rstrip()
            self.index += 1
        return -1, ''

    def literal(self, parent, marker):
        content = []
        indent = None
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.strip():
                level = len(line) - len(line.lstrip(' '))
                if level <= parent:
                    break
                if indent is None:
                    indent = level
                if level < indent:
                    raise ValueError
                content.append(line[indent:])
            else:
                content.append(line[indent:] if indent else '')
            self.index += 1
        if marker.startswith('>'):
            parts = []
            previous = None
            for i, line in enumerate(content):
                if not line:
                    continue
                normal = not line.startswith((' ', '\t'))
                if previous is None:
                    parts.append('\n' * i)
                elif normal and not content[previous].startswith((' ', '\t')):
                    parts.append('\n' * (i - previous - 1) if i - previous > 1 else ' ')
                else:
                    parts.append('\n' * (i - previous))
                parts.append(line)
                previous = i
            parts.append('\n' * (len(content) - (previous or 0)))
            value = ''.join(parts)
        else:
            value = ''.join(s + '\n' for s in content)
        if marker.endswith('+'):
            return value
        return value.rstrip('\n') + ('\n' if value.strip('\n') and not marker.endswith('-') else '')

    def block(self, indent, depth=0):
        if depth > 12 or indent < 0:
            raise ValueError
        sequence = _list_item(self.peek()[1])
        result = [] if sequence else {}
        while True:
            level, line = self.peek()
            if level < indent or (level == indent and _list_item(line) != sequence):
                break
            if level != indent:
                raise ValueError
            if sequence:
                raw = line[1:].lstrip(' ')
                if _list_item(raw) or _KEY.match(raw):
                    inner = indent + len(line) - len(raw)
                    self.lines[self.index] = ' ' * inner + raw
                    result.append(self.block(inner, depth + 1))
                    continue
            else:
                match = _KEY.match(line)
                if not match or match[1] in result:
                    raise ValueError
                key = match[1]
                raw = line[match.end():]
            self.index += 1
            if not raw or raw.startswith('#'):
                inner, body = self.peek()
                nested = inner > indent or (inner == indent and not sequence and _list_item(body))
                value = self.block(inner, depth + 1) if nested else None
            elif re.fullmatch(r'[|>][+\-]?(?:\s+#.*)?', raw):
                value = self.literal(indent, raw.split()[0])
            else:
                value, pos = _inline(raw)
                rest = raw[pos:]
                if rest.strip() and not rest.lstrip().startswith('#'):
                    raise ValueError
            if sequence:
                result.append(value)
            else:
                result[key] = value
        return result


def load_questions(data):
    if not 0 < len(data) <= MAX_TEXT:
        raise ValueError
    source = data.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    if _INVALID.search(source) or source.count('\n') > 60000:
        raise ValueError
    rows = []

    def finish(lines):
        doc = _Document(lines)
        record = doc.block(doc.peek()[0])
        if doc.peek()[0] >= 0:
            raise ValueError
        rows.extend(record if isinstance(record, list) else [record])
        if len(rows) > MAX_QUESTIONS or any(not isinstance(row, dict) for row in rows):
            raise ValueError

    lines, started, ended = [], False, False
    for line in source.removesuffix('\n').split('\n'):
        if re.fullmatch(r'---(?:\s+#.*)?', line.rstrip()):
            if started:
                finish(lines)
            lines, started, ended = [], True, False
        elif re.fullmatch(r'\.\.\.(?:\s+#.*)?', line.rstrip()):
            finish(lines)
            lines, started, ended = [], False, True
        elif started or line.strip() and not line.lstrip().startswith('#'):
            if ended:
                raise ValueError
            started = True
            lines.append(line)
    if started:
        finish(lines)
    if not rows:
        raise ValueError
    return rows


def dump_questions(rows):
    """Emit one YAML document per record. Strings stay strings even if numeric."""
    def emit(value, level):
        entries = value.items() if isinstance(value, dict) else ((None, item) for item in value)
        for key, item in entries:
            prefix = ' ' * level + (key + ':' if key is not None else '-')
            if isinstance(item, (dict, list)) and item:
                yield prefix
                yield from emit(item, level + 2)
            else:
                scalar = json.dumps(item, ensure_ascii=False, allow_nan=False)
                yield prefix + ' ' + scalar.replace('\u2028', r'\u2028').replace('\u2029', r'\u2029')

    return ''.join('---\n' + '\n'.join(emit(row, 0)) + '\n' for row in rows).encode()
