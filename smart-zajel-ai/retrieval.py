import json
import math
import re
from collections import Counter
from pathlib import Path

from course_config import TOPICS

INDEX = json.loads(Path(__file__).with_name("course.json").read_text(encoding="utf-8"))
DOCUMENTS = INDEX["documents"]
COURSE = INDEX["passages"]
BY_ID = {passage["id"]: passage for passage in COURSE}

WORD = re.compile(r"[^\W_]+(?:-[^\W_]+)*", re.UNICODE)
STOP = set("""a about an and another are as at can could define describe detail details difference
do does example explain find for from give help how i in is it learn like me mean meaning more
of on or please show simpler teach term tell that the their this to understand use want was what
when where which why will with works would you your
ما ماذا شو ايش كيف اشرح تشرح أفهم ممكن هو هي يعني الفرق بين في من عن و مع لي على هل لماذا بدي""".split())
DEFINITION_QUESTION = re.compile(
    r"\b(?:what (?:is|are)|define|meaning of)\b|شو يعني|ما (?:هو|هي|معنى)", re.I
)
LABEL = re.compile(r"^(?:[•–-]\s*)?([^:\n]{2,36}):", re.MULTILINE)
ALIASES = {
    "recursion": "recursion recursive recursively recur recrusion recusrion recusion recursoin استدعاء التعاود العودية الريكيرجن",
    "anchor": "anchor termination stopping",
    "structure": "structure structures struct structs record records",
    "node": "node nodes عقدة العقدة العقد نود",
    "list": "list lists الليست ليست القائمة قائمة قوائم القوائم",
    "linked": "linked مرتبطة المرتبطة مترابطة المترابطة",
    "pointer": "pointer pointers مؤشر المؤشر مؤشرات",
    "traverse": "traverse traverses traversing traversal iterate اجتياز المرور",
    "insert": "insert inserts insertion inserting add إضافة ادراج إدراج",
    "delete": "delete deletes deletion deleting remove removal erase حذف الحذف",
    "search": "search searching searches finding lookup بحث البحث",
    "print": "print printing prints display output طباعة اطبع",
    "constructor": "constructor constructors",
    "complexity": "complexity asymptotic تعقيد التعقيد",
    "big-o": "big-o بيغ-او",
    "doubly": "doubly double مزدوجة",
    "circular": "circular دائرية",
    "iterator": "iterator iterators المكرر مكرر",
    "fibonacci": "fibonacci fibnum فيبوناتشي فيبوناشي",
    "factorial": "factorial recfact مضروب العاملي عاملي",
    "hanoi": "hanoi هانوي",
    "array": "array arrays مصفوفة المصفوفة",
    "head": "head رأس الراس الرأس",
}
NORMAL = {alias: key for key, aliases in ALIASES.items() for alias in aliases.split()}
PHRASES = (
    (r"\bbig\s+o\b|بيغ\s+أ?و|البيغ\s+أ?و", "big-o"),
    (r"حالة التوقف|الحالة الأساسية|شرط التوقف", "base case"),
    (r"القوائم? (?:ال)?(?:مرتبطة|مترابطة)|(?:ال)?لينكد\s+(?:ال)?ليست|linked-lists?", "linked list"),
    (r"الاستدعاء الذاتي|استدعاء ذاتي|الريكيرجن|الاستدعاء العودي", "recursion"),
)


def words(value):
    value = value.lower()
    for pattern, replacement in PHRASES:
        value = re.sub(pattern, replacement, value)
    return [NORMAL.get(word, word) for word in WORD.findall(value)
            if word not in STOP and len(word) > 1 and not word.isdecimal()]


def passage_terms(passage):
    return Counter(words(passage["text"]) + words(passage["heading"]) * 2)


TERMS = {passage["id"]: passage_terms(passage) for passage in COURSE}
DOCUMENT_FREQUENCY = Counter(word for counts in TERMS.values() for word in counts)
AVERAGE_LENGTH = sum(sum(counts.values()) for counts in TERMS.values()) / len(TERMS)


def score(query, counts):
    length_factor = 0.3 + 0.7 * sum(counts.values()) / AVERAGE_LENGTH
    return sum(
        math.log1p((len(TERMS) - DOCUMENT_FREQUENCY[word] + 0.5) /
                   (DOCUMENT_FREQUENCY[word] + 0.5))
        * counts[word] * 2.2 / (counts[word] + 1.2 * length_factor)
        for word in query if counts[word]
    )


def definition_bonus(query, passage):
    heading = set(words(passage["heading"]))
    if query == heading:
        return 4
    labels = [set(words(label)) for label in LABEL.findall(passage["text"])]
    if any(label and label <= query and (query - label) <= heading for label in labels):
        return 4
    body = passage["text"].partition("\n")[2].lower()
    if heading & query and re.search(r"\b(?:defined as|refers to|written f|collection of)\b", body):
        return 3
    return 0


def retrieve(message, db, document=None):
    query = set(words(message))
    ranked = []
    for passage in COURSE:
        if document and passage["document_id"] != document:
            continue
        counts = TERMS[passage["id"]]
        relevance = score(query, counts)
        if relevance:
            relevance *= len(query & counts.keys()) / len(query)
            if DEFINITION_QUESTION.search(message):
                relevance += definition_bonus(query, passage)
            ranked.append((query == set(words(passage["heading"])), relevance, passage))
    for row in db.execute("SELECT * FROM clarification ORDER BY id DESC"):
        if row["topic"] not in TOPICS:
            continue
        label, keywords = TOPICS[row["topic"]]
        overlap = query & set(words(keywords))
        required_matches = min(2, len(query))
        if overlap and len(overlap) >= required_matches:
            item = {
                "id": f"C{row['id']}", "title": f"Instructor clarification · {label}",
                "heading": label, "text": row["text"],
            }
            ranked.append((query == set(words(label)), score(query, passage_terms(item)) + 3, item))
    # A broad topic lookup should reach the slide named for the topic first.
    ranked.sort(key=lambda match: match[:2], reverse=True)

    # Do not cite two fragments of the same physical page as separate sources.
    unique = []
    seen = set()
    for _, _, passage in ranked:
        key = (passage["document_id"], passage["page"]) if "page" in passage else passage["id"]
        if key not in seen:
            unique.append(passage)
            seen.add(key)
        if len(unique) == 3:
            break
    return unique
