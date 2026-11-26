import pytest

from tracjo.core.testing import isolated_state


@pytest.fixture(autouse=True)
def _tracjo_isolated_state():
    with isolated_state():
        yield
