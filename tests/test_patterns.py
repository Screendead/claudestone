"""Every pattern-book entry's proving spec still passes on redsim and its key block still does
the jobs the entry claims. Skipped when the simulator's Python module is not built."""

import pytest

from redstone import causes

try:
    causes._simrig()
except SystemExit:
    pytest.skip(causes.BUILD_HINT, allow_module_level=True)

from scripts import patterns  # noqa: E402


def test_book_holds():
    assert len(patterns.entries()) >= 9
    assert patterns.check() == []
