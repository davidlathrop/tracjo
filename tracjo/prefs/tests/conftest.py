from pathlib import Path

import pytest


@pytest.fixture
def test_templates(settings):
    """Make the templates of this directory available."""
    templates = [dict(engine) for engine in settings.TEMPLATES]
    templates[0]["DIRS"] = [
        *templates[0]["DIRS"],
        Path(__file__).resolve().parent / "templates",
    ]
    settings.TEMPLATES = templates
