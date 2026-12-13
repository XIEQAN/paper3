"""Structural checks only. Categories and semantic correctness require a codebook."""

from collections.abc import Iterable, Mapping


def check_span(texts: Mapping[str, str], version: str, start: int, end: int, quote: str) -> None:
    """Verify each explicit mention or evaluation against its own focal text."""
    if version not in texts:
        raise ValueError("Unknown focal text version")
    text = texts[version]
    if type(start) is not int or type(end) is not int or not (0 <= start < end <= len(text)):
        raise ValueError("Invalid half-open character span")
    if text[start:end] != quote:
        raise ValueError("Evidence does not match the specified focal text span")


def check_holdout(holdout: Iterable[str], **development: Iterable[str]) -> None:
    """Compare canonical record IDs within one event before exposing examples."""
    if isinstance(holdout, str) or any(isinstance(ids, str) for ids in development.values()):
        raise ValueError("Expected collections of IDs, not individual strings")
    frozen: set[str] = set()
    for record in holdout:
        if (
            not isinstance(record, str)
            or not record
            or record != record.strip()
            or record in frozen
        ):
            raise ValueError("Missing, non-text or duplicate holdout ID")
        frozen.add(record)
    if not frozen or not development:
        raise ValueError("Expected a frozen holdout and named development inputs")
    for name, records in development.items():
        for record in records:
            if not isinstance(record, str) or not record or record != record.strip():
                raise ValueError(f"Missing or non-text ID in {name}")
            if record in frozen:
                raise ValueError(f"Holdout overlap in {name}")
