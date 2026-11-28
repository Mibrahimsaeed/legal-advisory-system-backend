"""
Privacy helpers for the admin dashboard: anonymous user labels and the legal
area (topic) of a question.
"""

import hashlib
import hmac
import re

from config.settings import get_settings

# Legal areas used to group questions. Simple keyword matching for now; the
# AI pipeline can replace this with a real classifier later.
# Each pattern is matched at word boundaries ("fir" must not match "fired").
# A trailing "*" means "word starts with" (e.g. "marr*" matches marry, married, marriage).
TOPIC_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("Labour & employment", (
        "salary", "salaries", "employer*", "employee*", "employment", "labour", "labor", "fired", "dismiss*",
        "termination", "terminated", "job", "jobs", "wage*", "maternity", "gratuity", "eobi", "overtime",
    )),
    ("Family law", (
        "divorce*", "khula", "marr*", "nikah*", "custody", "maintenance", "dowry", "dower", "haq mehr", "talaq",
        "guardian*", "husband", "wife", "domestic violence", "child support",
    )),
    ("Criminal law", (
        "fir", "bail", "theft", "murder*", "ppc", "penal", "police", "arrest*", "crime*", "criminal", "fraud",
        "harass*", "cheque", "dishonour*", "489-f", "confession", "accused", "fia", "cyber*",
    )),
    ("Property law", (
        "propert*", "land", "tenant*", "rent", "landlord*", "lease", "mutation", "registry", "inherit*",
        "succession", "sale deed", "evict*", "security deposit",
    )),
    ("Constitutional rights", (
        "constitution*", "fundamental right*", "article", "writ", "high court", "supreme court",
    )),
    ("Business & tax", (
        "tax*", "fbr", "compan*", "contract*", "business*", "partnership", "ntn", "secp", "freelanc*",
    )),
]


def _topic_regex(words: tuple[str, ...]) -> re.Pattern[str]:
    parts = [re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) for w in words]
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)")


_TOPIC_PATTERNS = [(label, _topic_regex(words)) for label, words in TOPIC_KEYWORDS]
OTHER_TOPIC = "Other"

MIME_LABELS = {
    "application/pdf": "PDF",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "Word",
    "text/plain": "Text",
}


def anonymize(user_id: str) -> str:
    """Stable, non-reversible short label for a user, e.g. 'User 3f2a'."""
    digest = hmac.new(get_settings().code_key, b"user-label:" + user_id.encode(), hashlib.sha256).hexdigest()
    return "User " + digest[:4]


def classify_topic(text: str) -> str:
    lowered = text.lower()
    for label, pattern in _TOPIC_PATTERNS:
        if pattern.search(lowered):
            return label
    return OTHER_TOPIC
