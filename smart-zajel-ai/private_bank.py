# Server-only reference and curated student-facing hint actions.
PROBLEM = {
    "id": "linked-list-count-v1",
    "title": "Protected exercise · Count matching nodes",
    "statement": (
        "Write a recursive C++ function that returns how many nodes in a "
        "singly linked list have data equal to a target value. Do not use loops "
        "or modify the list."
    ),
    "reference": (
        "int countMatches(const Node* head, int target) { "
        "if (head == nullptr) return 0; "
        "return (head->data == target) + countMatches(head->next, target); }"
    ),
}

HINTS = {
    "base": (1, "What input would tell your function that there are no nodes left to inspect?"),
    "base_alternative": (1, "Picture a list with zero nodes. What would the pointer for that list contain?"),
    "base_repair": (1, "Trace the function on an empty list. What must you check before reading any fields of the current node?"),
    "base_value": (1, "On an empty list, how many nodes could match the target? Compare that with the value your stopping branch returns."),
    "progress": (2, "After inspecting one node, which part of the list remains for the next call?"),
    "progress_repair": (2, "Compare the pointer passed to the next call with the current pointer. Would the next call inspect a different node?"),
    "combine": (3, "Suppose the next call has already reported the count for the remaining list. How should inspecting the current node affect that count?"),
    "hold": (1, "Share your next step or show what your function does on an empty list so we can work through it."),
}
