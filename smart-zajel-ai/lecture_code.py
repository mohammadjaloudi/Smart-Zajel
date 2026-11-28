"""Find excerptable C++ examples in the indexed lecture slides."""

import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby

from retrieval import words


CONTINUATION = re.compile(r"\s*\(cont[^)]*\)$", re.I)
BLOCK_START = re.compile(
    r"^[ \t]*(?:template[^\n;{}]+\n[ \t]*)?(?:"
    r"(?P<type>(?:typedef[ \t]+)?(?:struct|class|enum)[ \t]+\w+[^;{}\n]*)"
    r"|(?P<function>(?:[\w:<>,*&]+[ \t]+)+"
    r"(?:[\w:~]+|operator[^\s(]+)[ \t]*\([^;{}\n]*\)[ \t]*(?:const[ \t]*)?)"
    r"|(?P<control>(?:for|while|if|switch)[ \t]*\([^{}\n]*\)))\s*\{",
    re.M,
)
TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]', re.S)
STATEMENT = re.compile(
    r"(?:\#include\s*[<\"].+[>\"]|"
    r"(?:(?:using|typedef)\b|(?:[\w:]+(?:\s*<[^;]+>)?[\s*&]+)+[\w:]+\b"
    r"|[\w:]+(?:->\w+|\.\w+|\[[^]]+\])*\s*(?:[=.(]|<<))[^;]*;)"
)
BULLET = re.compile(r"^\s*(?:[•–]|\d+[.)]\s)", re.M)
PDF_COLUMNS = re.compile(r"\S[ \t]{8,}\S")
BARE_OUTPUT = re.compile(r"^[ \t]*(?!(?:else|do|try)[ \t]*$)[\w-]+[ \t]*$", re.M)
CAMEL_CASE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@dataclass
class Example:
    code: str
    sources: list
    heading: str
    label: str
    introduction: str
    completeness: int


def _brace_end(text, opening):
    depth = 0
    for token in TOKEN.finditer(text, opening, min(len(text), opening + 2400)):
        if token.group() == "{":
            depth += 1
        elif token.group() == "}":
            depth -= 1
            if not depth:
                return token.end()
    return None


def _code_line(line):
    instruction = line.split("//", 1)[0].strip()
    if not (instruction.startswith("#include") or instruction.endswith(";")):
        return False
    return bool(STATEMENT.fullmatch(instruction))


def _preceding_lines(text, start):
    for line in reversed(text[:start].splitlines(keepends=True)):
        if not _code_line(line):
            break
        start -= len(line)
    return start


@lru_cache(maxsize=256)
def _code_ranges(text):
    blocks = []
    for match in BLOCK_START.finditer(text):
        end = _brace_end(text, match.end() - 1)
        if end is None:
            continue
        start = match.start()
        brace_end = end
        if match.lastgroup == "type":
            suffix = re.match(r"[ \t]*(?:\w+[ \t]*)?;", text[end:])
            if suffix is None:
                continue
            end += suffix.end()
        code = text[start:brace_end]
        if not BULLET.search(code) and not PDF_COLUMNS.search(code) and not BARE_OUTPUT.search(code):
            blocks.append((start, end, match.lastgroup))

    accepted = []
    for start, end, kind in blocks:
        if kind == "control":
            if any(a < start < end <= b for a, b, _ in blocks):
                continue
            start = _preceding_lines(text, start)
        elif re.search(r"\bmain\s*\(", text[start:end]):
            start = _preceding_lines(text, start)
        accepted.append((start, end, 1 if kind == "control" else 2))

    # Some slides have a sequence of assignments or declarations without braces.
    offset = 0
    start = None
    statements = []
    for line in text.splitlines(keepends=True):
        if _code_line(line) and not PDF_COLUMNS.search(line) and not any(a <= offset < b for a, b, _ in accepted):
            start = offset if start is None else start
        elif start is not None:
            statements.append((start, offset, 0))
            start = None
        offset += len(line)
    if start is not None:
        statements.append((start, offset, 0))
    return statements + accepted


def _first_column(body):
    if len(PDF_COLUMNS.findall(body)) < 3:
        return body
    # PDF text extraction flattens side-by-side code in reading order per line.
    return re.sub(r"(?<=\S)[ \t]{8,}\S[^\n]*", "", body)


def _section_examples(heading, sources):
    bodies = []
    offsets = []
    cursor = 0
    for source in sources:
        title, _, rest = source["text"].partition("\n")
        body = rest if title.strip() == source["heading"].strip() else source["text"]
        body = _first_column(body)
        offsets.append(cursor)
        bodies.append(body + "\n")
        cursor += len(bodies[-1])
    text = "".join(bodies)
    ranges = list(_code_ranges(text))
    first = min((start for start, _, _ in ranges), default=0)
    introduction = text[:min(first, 400)]
    for start, end, completeness in ranges:
        code = text[start:end].strip()
        if not code or code.startswith("#include") and code.count("\n") == 0:
            continue
        start_page = bisect_right(offsets, start) - 1
        end_page = bisect_right(offsets, end - 1)
        before = text[max(offsets[start_page], start - 210):start]
        labels = list(BULLET.finditer(before))
        label = before[labels[-1].end():].partition("\n")[0] if labels else ""
        yield Example(code, sources[start_page:end_page], heading, label, introduction, completeness)


def _chapters(passages):
    groups = defaultdict(list)
    for passage in passages:
        if passage.get("document_id") and "page" in passage:
            groups[passage["document_id"]].append(passage)
    for sources in groups.values():
        for heading, continuation in groupby(sources, lambda source: CONTINUATION.sub("", source["heading"]).casefold()):
            contiguous = []
            for source in continuation:
                if contiguous and source["page"] > contiguous[-1]["page"] + 1:
                    yield heading, contiguous
                    contiguous = []
                contiguous.append(source)
            if contiguous:
                yield heading, contiguous


def find_code_example(query, passages, *, explicit_page=False):
    """Return original C++ and every source fragment spanned by the example."""
    query = set(query)
    if not query and not explicit_page:
        return None
    if query & {"java", "javascript", "python", "rust", "csharp"}:
        return None
    candidates = []
    for heading, sources in _chapters(passages):
        for example in _section_examples(heading, sources):
            heading_terms = set(words(example.heading))
            label_terms = set(words(example.label))
            code_terms = set(words(CAMEL_CASE.sub(" ", example.code))) | set(words(example.code))
            chapter, _, _ = example.sources[0]["title"].partition(" · PDF")
            earlier = set(words(example.introduction))
            evidence = heading_terms | label_terms | code_terms
            if query and (not query & evidence or not query <= evidence | earlier | set(words(chapter))):
                continue
            rank = (
                query == heading_terms,
                example.completeness,
                len(query & (heading_terms | label_terms)),
                len(query & heading_terms),
                len(query & label_terms),
                len(query & code_terms),
                not re.search(r"\bmain\s*\(", example.code),
                -len(example.code),
            )
            candidates.append((rank, example))
    if not candidates:
        return None
    _, best = max(candidates, key=lambda candidate: candidate[0])
    return best.code, best.sources
