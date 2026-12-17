"""Fixtures for tests that run the integration inside a real Home Assistant core."""

from __future__ import annotations

import pytest

import custom_components  # noqa: F401  # import ours before Home Assistant's test config shadows it


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load integrations from custom_components."""
    yield
