"""Shared fixtures."""
import pytest
import synth

from drl import paths


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    """The synthetic map and its release l10n, with drl.paths pointed at them for one test module."""
    saved = paths.settings()
    try:
        yield synth.make(tmp_path_factory.mktemp("release"))
    finally:
        paths.reset()
        paths.configure(**saved)
