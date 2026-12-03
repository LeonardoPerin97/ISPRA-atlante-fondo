"""Stable codes for review stages and the contribution state machine."""

BLOCKS_SUBMISSION = "submission_blocking"
BLOCKS_PUBLICATION = "publication_blocking"
EDITORIAL_REVIEW = "editorial_review"
EDITORIAL_ISSUES = frozenset({
    "unknown_parameter", "duplicate_review_required",
    "duplicate_field_choices_required", "file_duplicate_review_required",
})

EDITABLE_STATES = frozenset({"draft", "returned", "pending"})
ORIGIN_STATES = {
    "checked": EDITABLE_STATES,
    "clarified": {"returned"},
    "withdrawn": {"pending"},
    "returned": {"pending"},
    "rejected": {"pending"},
    "submitted": {"draft", "returned"},
    "existing": EDITABLE_STATES,
    "published": EDITABLE_STATES,
}
TARGET_STATES = {
    "withdrawn": "draft",
    "submitted": "pending",
    "returned": "returned",
    "rejected": "rejected",
    "existing": "existing",
    "published": "published",
}


def review_stage(codes, admin):
    if not codes:
        return ""
    if admin:
        return BLOCKS_PUBLICATION
    if any(code not in EDITORIAL_ISSUES for code in codes):
        return BLOCKS_SUBMISSION
    return EDITORIAL_REVIEW


def can_send(result):
    return bool(result.rows) and all(issue.code in EDITORIAL_ISSUES for issue in result.errors)


def next_state(state, action, *, catalogue_changed=True):
    if state not in ORIGIN_STATES[action]:
        raise ValueError(f"Transizione del contributo non ammessa: {state} / {action}")
    if action == "published" and not catalogue_changed:
        return "unchanged"
    return TARGET_STATES.get(action, state)
