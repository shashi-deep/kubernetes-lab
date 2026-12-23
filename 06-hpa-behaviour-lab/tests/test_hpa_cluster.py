"""The simulator against the real HPA controller. About four minutes."""

import pytest
from replay import compare

pytestmark = pytest.mark.cluster


def test_simulator_matches_the_controller_at_every_sync():
    results = compare()
    total = right = 0
    for name, counts in results.items():
        pairs = list(zip(counts["real"], counts["simulated"], strict=True))
        same = sum(a == b for a, b in pairs)
        total, right = total + len(pairs), right + same
        print(f"{name}: {same} of {len(pairs)} syncs match")
        for kind, values in counts.items():
            print(f"  {kind:<10}{' '.join(f'{n:>2}' for n in values)}")
    print(f"{right} of {total} decisions match")
    assert right == total
