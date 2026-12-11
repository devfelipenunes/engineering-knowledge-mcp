from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Passage:
    text: str
    locator: str
    line_start: int
    line_end: int


def _split_long_block(lines: list[tuple[int, str]], max_chars: int) -> list[list[tuple[int, str]]]:
    result: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    size = 0
    for line_number, line in lines:
        if current and size + len(line) + 1 > max_chars:
            result.append(current)
            current = []
            size = 0
        if len(line) > max_chars:
            start = 0
            while start < len(line):
                end = min(start + max_chars, len(line))
                if end < len(line):
                    boundary = line.rfind(" ", start + max_chars // 2, end)
                    if boundary > start:
                        end = boundary
                part = line[start:end].strip()
                if current:
                    result.append(current)
                    current = []
                    size = 0
                result.append([(line_number, part.strip())])
                start = end
                while start < len(line) and line[start].isspace():
                    start += 1
            continue
        current.append((line_number, line))
        size += len(line) + 1
    if current:
        result.append(current)
    return result


def chunk_markdown(content: str, max_chars: int = 1_400) -> list[Passage]:
    """Split by headings, paragraphs, and table rows while retaining source line locators."""
    lines = content.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    heading_stack: list[tuple[int, str]] = []
    passages: list[Passage] = []
    block: list[tuple[int, str]] = []
    block_kind = "text"

    def flush() -> None:
        nonlocal block
        if not block:
            return
        pieces = _split_long_block(block, max_chars)
        for piece_index, piece in enumerate(pieces, start=1):
            start, end = piece[0][0], piece[-1][0]
            body = "\n".join(line for _, line in piece).strip()
            if not body:
                continue
            section = " > ".join(title for _, title in heading_stack)
            # Keep a table's column names with each passage if its rows span chunks.
            if block_kind == "table" and len(pieces) > 1 and piece is not pieces[0]:
                header = "\n".join(line for _, line in pieces[0][:2])
                body = f"{header}\n{body}"
            rendered = f"{section}\n{body}" if section and not body.startswith(section) else body
            locator = f"lines={start}-{end}"
            if len(pieces) > 1:
                locator += f";part={piece_index}"
            if section:
                locator += f";section={section[:180]}"
            passages.append(Passage(rendered, locator, start, end))
        block = []

    for line_number, line in enumerate(lines, start=1):
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        is_table = line.lstrip().startswith("|")
        if heading:
            flush()
            level = len(heading.group(1))
            title = heading.group(2).strip()
            heading_stack = [(depth, name) for depth, name in heading_stack if depth < level]
            heading_stack.append((level, title))
            block_kind = "text"
            block = [(line_number, line)]
            flush()
            continue
        if not line.strip():
            flush()
            continue
        next_kind = "table" if is_table else "text"
        if block and next_kind != block_kind:
            flush()
        block_kind = next_kind
        block.append((line_number, line))
    flush()
    return passages
