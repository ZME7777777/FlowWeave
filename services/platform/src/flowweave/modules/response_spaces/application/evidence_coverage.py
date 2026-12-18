"""Validate delivered evidence ranges before advancing an evaluation watermark."""

from collections.abc import Sequence

from flowweave.shared.errors import DomainError


def contiguous_coverage(
    *, current_version: int, target_version: int, delivered_ranges: Sequence[tuple[int, int]]
) -> int:
    """Ranges are server-recorded inclusive versions, never model assertions."""
    if (
        type(current_version) is not int
        or type(target_version) is not int
        or current_version < 0
        or target_version < current_version
    ):
        raise DomainError("RESPONSE_EVIDENCE_COVERAGE_INVALID", "证据范围无效", 422)
    checked = []
    for start, end in delivered_ranges:
        if type(start) is not int or type(end) is not int or start < 1 or end < start:
            raise DomainError("RESPONSE_EVIDENCE_COVERAGE_INVALID", "证据交付范围无效", 422)
        checked.append((start, end))
    covered = current_version
    for start, end in sorted(checked):
        if start > covered + 1:
            break
        covered = max(covered, min(end, target_version))
        if covered == target_version:
            break
    return covered
