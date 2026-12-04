"""Universities the product supports, whether or not their handbooks have been ingested yet.

Used so a question mentioning "UOG" is recognised and answered honestly ("no UOG handbook yet")
instead of being silently searched against another university. Add a line here to support a new one.
"""

KNOWN_UNIVERSITIES: dict[str, str] = {
    "nust": "National University of Sciences and Technology",
    "uog": "University of Gujrat",
}
