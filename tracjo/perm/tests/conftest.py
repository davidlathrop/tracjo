import pytest

from tracjo.core.components import Component, registry
from tracjo.perm.api import IPermissionRequestor, PermissionSystem


@pytest.fixture
def requestor():
    """A component defining the TEST_* actions used throughout Trac's own
    permission tests. The other components defining actions are disabled,
    so that the tests see exactly these."""

    class TestPermissionRequestor(Component, IPermissionRequestor):
        def get_permission_actions(self):
            return [
                "TEST_CREATE",
                "TEST_DELETE",
                "TEST_MODIFY",
                ("TEST_ADMIN", ["TEST_CREATE", "TEST_DELETE", "TEST_MODIFY"]),
            ]

    for cls in registry.implementations(IPermissionRequestor):
        if cls not in (PermissionSystem, TestPermissionRequestor):
            registry.disable_component(cls)
    registry.enable_component(TestPermissionRequestor)
    return TestPermissionRequestor
