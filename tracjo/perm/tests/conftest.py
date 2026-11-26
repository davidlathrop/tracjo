import pytest

from tracjo.core.components import Component, registry
from tracjo.perm.api import IPermissionRequestor


@pytest.fixture
def requestor():
    """A component defining the TEST_* actions used throughout Trac's own
    permission tests."""

    class TestPermissionRequestor(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return [
                "TEST_CREATE",
                "TEST_DELETE",
                "TEST_MODIFY",
                ("TEST_ADMIN", ["TEST_CREATE", "TEST_DELETE", "TEST_MODIFY"]),
            ]

    registry.enable_component(TestPermissionRequestor)
    return TestPermissionRequestor
