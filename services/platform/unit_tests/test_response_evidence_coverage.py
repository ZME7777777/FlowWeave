import pytest

from flowweave.modules.response_spaces.application.evidence_coverage import contiguous_coverage
from flowweave.shared.errors import DomainError


@pytest.mark.parametrize(
    "current,target,ranges,expected",
    [
        (0, 5, [(1, 2), (3, 5)], 5),
        (0, 5, [(1, 2), (4, 5)], 2),
        (0, 5, [(4, 5)], 0),
        (2, 5, [(3, 5)], 5),
        (0, 5, [(3, 5), (1, 3)], 5),
        (0, 5, [(1, 20)], 5),
        (3, 3, [], 3),
        (2, 5, [(1, 1), (3, 4)], 4),
    ],
)
def test_only_contiguous_delivered_evidence_is_reviewable(current, target, ranges, expected):
    assert (
        contiguous_coverage(current_version=current, target_version=target, delivered_ranges=ranges)
        == expected
    )


@pytest.mark.parametrize(
    "current,target,ranges",
    [
        (-1, 3, []),
        (4, 3, []),
        (False, 3, []),
        (0, True, []),
        (0, 3, [(0, 1)]),
        (0, 3, [(3, 2)]),
        (0, 3, [(True, 3)]),
    ],
)
def test_invalid_watermarks_are_rejected(current, target, ranges):
    with pytest.raises(DomainError):
        contiguous_coverage(current_version=current, target_version=target, delivered_ranges=ranges)
