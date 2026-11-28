COURSE_ID = "10636210"
COURSE_NAME = "Data Structures"
INSTRUCTOR = "Dr. Ashraf Armoush"
DOCUMENTS = {
    "ch01": {
        "title": "Chapter 1 · Introduction",
        "filename": "Ch_01_Introduction.pdf",
    },
    "ch02": {
        "title": "Chapter 2 · Linked Lists",
        "filename": "Ch_02_Linked Lists(2).pdf",
    },
}

# Chapter 1, PDF page 18 names this technique as a possible solution without teaching it.
MENTION_ONLY_TOPIC = r"\b(?:d\.?\s*p|dynamic[\s-]+programming)\b|(?:ال)?برمجة\s+(?:ال)?ديناميكية"

# Introductory explanations tied to the pages of each bundled chapter.
RECURSION_OVERVIEWS = {
    "ch01": (
        (15, 16),
        "**Recursion** solves a problem by reducing it to smaller versions of the same problem.\n\n"
        "- The **base case** (anchor) gives an answer directly and stops the recursive calls.\n"
        "- The **general case** calls the function again with a smaller input.\n\n"
        "In the slides’ factorial example, `factorial(0)` returns 1. "
        "For positive `n`, `factorial(n)` returns `n * factorial(n - 1)`. "
        "For example, `factorial(3)` works down to `factorial(0)` and returns 6.",
        "**الاستدعاء الذاتي (Recursion)** يحل المسألة بتقسيمها إلى نسخ أصغر من المسألة نفسها.\n\n"
        "- **الحالة الأساسية (Base case)** تعطي النتيجة مباشرةً وتوقف الاستدعاءات.\n"
        "- **الحالة العامة (General case)** تستدعي الدالة مرة أخرى بقيمة أصغر.\n\n"
        "في مثال المضروب في الشرائح، تُرجع `factorial(0)` القيمة 1. وعندما تكون `n` موجبة، "
        "تُرجع `factorial(n)` ناتج `n * factorial(n - 1)`. "
        "مثلًا، تصل `factorial(3)` إلى `factorial(0)` ثم تُرجع 6.",
    ),
    "ch02": (
        (29,),
        "**Recursion** is when a function calls itself on a smaller part of the problem. "
        "In the slides’ `print_list` example, the smaller problem is printing the rest of the list.\n\n"
        "- **Base case (anchor)**. A null pointer means there are no nodes left to print, so the function returns.\n"
        "- **Recursive step**. Print the current node, then call `print_list(head->next)`.",
        "**الاستدعاء الذاتي (Recursion)** يعني أن الدالة تستدعي نفسها لحل جزء أصغر من المسألة. "
        "في مثال `print_list` في الشرائح، هذا الجزء هو طباعة بقية القائمة المرتبطة.\n\n"
        "- **الحالة الأساسية (Base case)**. إذا كان المؤشر فارغًا، تنتهي الدالة.\n"
        "- **خطوة الاستدعاء الذاتي**. اطبع العقدة الحالية ثم استدعِ `print_list(head->next)`.",
    ),
}

LECTURE_OVERVIEWS = {
    "recursion": RECURSION_OVERVIEWS,
    "linked list": {
        "ch02": (
            (4,),
            "A **linked list** is a chain of **nodes**. Each node stores data and, "
            "except for the last node, a link to the next node. The `head` pointer gives "
            "the address of the first node.\n\n"
            "For `head → 7 → 9`, `head` points to the node holding 7, and that node’s "
            "`next` points to the node holding 9. To reach a later node, follow the links in order.",
            "**القائمة المرتبطة (Linked list)** هي سلسلة من **العُقَد**. تخزّن كل عقدة بيانات، "
            "وتحتوي كل عقدة عدا الأخيرة على رابط إلى العقدة التالية. يشير المؤشر `head` "
            "إلى العقدة الأولى.\n\n"
            "في المثال `head → 7 → 9`، يشير `head` إلى العقدة التي تحمل 7، ويشير `next` فيها "
            "إلى العقدة التي تحمل 9. للوصول إلى عقدة لاحقة، اتبع الروابط بالترتيب.",
        ),
    },
}

TOPICS = {
    "structures": ("Structures", "struct record nested declaration structure"),
    "complexity": ("Algorithm analysis", "big-o complexity asymptotic worst case"),
    "recursion": ("Recursion", "recursion recursive anchor base case fibonacci hanoi"),
    "termination": ("Recursion stopping condition", "anchor stopping condition termination base case null empty recursive"),
    "progress": ("Linked-list recursion", "recursive recursion next pointer traverse traversal"),
    "linked_lists": ("Linked lists", "linked list node head next link pointer"),
    "list_updates": ("Insertion and deletion", "insertion deletion insert delete add remove node"),
    "iterators": ("Iterators", "iterator begin end sentinel stl std::list"),
}
