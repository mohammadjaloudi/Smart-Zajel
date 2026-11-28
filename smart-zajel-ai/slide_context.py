"""Select PDF passages and attach original pages when a visual is requested."""

import base64
import io
import re
from functools import lru_cache
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from course_config import DOCUMENTS
from lecture_code import find_code_example
from retrieval import COURSE, DOCUMENTS as INDEXED_DOCUMENTS, retrieve, words

ROOT = Path(__file__).with_name("slides")
PAGE_QUERY = re.compile(r"\b(?:pdf\s+)?(?:page|p\.)\s*#?\s*(\d{1,3})\b|صفحة\s*(\d{1,3})", re.I)
CHAPTER_QUERY = re.compile(r"\b(?:ch(?:apter)?\.?\s*)0?([12])\b|(?:الشابتر|الفصل)\s*([12])", re.I)
VISUAL_QUERY = re.compile(r"\b(?:diagram|figure|drawing|illustration|arrow|arrows|graph|table)\b|رسم|الصورة|الشكل|الجدول", re.I)
CODE_FOLLOW_UP = re.compile(
    r"(?:(?:please|and|now)\s+)*(?:(?:can|could|would) you\s+)?"
    r"(?:(?:show|give|write|send)\s+(?:me\s+)?)?(?:(?:just|only)\s+)?(?:the\s+)?(?:full\s+)?(?:c\+\+\s+)?"
    r"(?:source\s+)?code(?:\s+(?:example|for (?:it|this|that)))?(?:\s+please)?"
    r"|(?:write|show) it in c\+\+"
    r"|c\+\+(?: example)?|(?:implement|code) (?:it|this|that)(?: in c\+\+)?"
    r"|(?:(?:هات|اكتب|ورجيني|أعطني)\s+)?(?:ال)?كود(?:\s+المثال)?",
    re.I,
)
OTHER_FOLLOW_UP = re.compile(
    r"(?:(?:can|could|would) you\s+)?(?:(?:show|give) me\s+)?(?:another|one more) example"
    r"|(?:(?:can|could|would) you\s+)?(?:explain|show) (?:it|that|this)(?: code)?(?: again| more| in more detail)?"
    r"|(?:(?:explain|what does) )?line\s+\d+(?: of (?:the|that) code)?(?: do)?"
    r"|(?:more detail|simpler|why|how)|وضح أكثر|مثال ثاني|اشرحها|ليش هيك|اشرح السطر\s+\d+",
    re.I,
)
CODE_INTENT = re.compile(r"\b(?:code|implement|implementation)\b|c\+\+|كود|شيفرة", re.I)
CODE_ANALYSIS = re.compile(
    r"^\s*(?:(?:can|could|would) you\s+)?(?:explain|analy[sz]e|debug|trace|walk me through|what does|اشرح)\b", re.I
)
CODE_REQUEST_WORDS = set(
    "code source implementation implement write produce generate provide using sample full complete runnable "
    "program can could would also some cpp snippet function into just only "
    "كود الكود شيفرة الشيفرة اكتب هات أعطني ورجيني برمج".split()
)
COURSE_ROUTES = ("fast", "lecture_sources")
PAGE_COUNTS = {document["id"]: document["pages"] for document in INDEXED_DOCUMENTS}


def code_follow_up(message):
    return bool(CODE_FOLLOW_UP.fullmatch(message.strip(" \t\n.?!،؟")))


def code_request(message):
    return code_follow_up(message) or (
        bool(CODE_INTENT.search(message)) and not CODE_ANALYSIS.search(message)
    )


def code_topic_words(message):
    message = PAGE_QUERY.sub("", CHAPTER_QUERY.sub("", message))
    return set(words(message)) - CODE_REQUEST_WORDS


def is_follow_up(message):
    return code_follow_up(message) or bool(OTHER_FOLLOW_UP.fullmatch(message.strip(" \t\n.?!،؟")))


def topic_question(message, history):
    if not is_follow_up(message):
        return message
    for turn in reversed(history):
        if turn["route"] not in COURSE_ROUTES:
            if is_follow_up(turn["question"]):
                continue
            if turn["route"] == "out_of_scope" and code_follow_up(message) and code_request(turn["question"]):
                return turn["topic_question"] or turn["question"]
            break
        if turn.get("topic_question"):
            return turn["topic_question"]
        if not is_follow_up(turn["question"]):
            return turn["question"]
    return None


def select_sources(message, topic, history, document, db):
    chapter = CHAPTER_QUERY.search(message) or CHAPTER_QUERY.search(topic)
    if not document and chapter:
        document = f"ch0{chapter.group(1) or chapter.group(2)}"
    if not document and topic != message and history:
        document = next((turn["document"] for turn in reversed(history)
                         if turn["route"] in COURSE_ROUTES and turn["document"]), None)
    page = PAGE_QUERY.search(message) or PAGE_QUERY.search(topic)
    if page:
        page_number = int(page.group(1) or page.group(2))
        prior_document = history[-1]["document"] if history else None
        scope = [document or prior_document] if document or prior_document else list(DOCUMENTS)
        sources = [page_source(key, page_number) for key in scope if 1 <= page_number <= PAGE_COUNTS[key]]
        example = None
        if code_request(message) and len(sources) == 1:
            selected = sources[0]
            passages = [part for part in COURSE if part["document_id"] == selected["document_id"]
                        and part["page"] == page_number]
            example = find_code_example(code_topic_words(topic), passages, explicit_page=True)
        return sources, bool(sources), example
    if code_request(message):
        query = code_topic_words(topic)
        passages = COURSE if not document else [part for part in COURSE if part["document_id"] == document]
        example = find_code_example(query, passages)
        reference = retrieve("What is " + " ".join(sorted(query)), db, document) if example is None else []
        return reference, False, example
    if topic != message and history and "```cpp\n" in history[-1]["reply"]:
        passages = COURSE if not document else [part for part in COURSE if part["document_id"] == document]
        prior_example = find_code_example(code_topic_words(topic), passages)
        if prior_example:
            return prior_example[1], False, None
    return retrieve(topic, db, document), bool(VISUAL_QUERY.search(topic)), None


def page_source(document, page):
    matches = [part for part in COURSE if part["document_id"] == document and part["page"] == page]
    metadata = DOCUMENTS[document]
    return {
        "id": f"{document}-page-{page}", "document_id": document, "page": page,
        "heading": " / ".join(part["heading"] for part in matches) or metadata["title"],
        "title": f"{metadata['title']} · PDF p. {page}",
        "url": f"/api/slides/{document}#page={page}",
        "text": "\n\n".join(part["text"] for part in matches),
    }


@lru_cache(maxsize=24)
def _page_base64(document, page):
    with (ROOT / DOCUMENTS[document]["filename"]).open("rb") as pdf:
        writer = PdfWriter()
        writer.add_page(PdfReader(pdf).pages[page - 1])
        buffer = io.BytesIO()
        writer.write(buffer)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def visual_inputs(sources):
    return [
        {
            "type": "input_file",
            "filename": f"{source['id']}.pdf",
            "file_data": f"data:application/pdf;base64,{_page_base64(source['document_id'], source['page'])}",
        }
        for source in sources if "page" in source
    ]


def context_passages(sources):
    # A citation links to a physical page. Include all of its indexed fragments
    # even when just one of them earned the retrieval rank.
    return [
        {
            "id": source["id"], "title": source["title"], "heading": source["heading"],
            "text": page_source(source["document_id"], source["page"])["text"] if "page" in source else source["text"],
        }
        for source in sources
    ]
