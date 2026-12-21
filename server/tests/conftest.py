"""No server test runs the gitleaks on this machine or fetches one, unless it names a stand-in."""
import pytest


@pytest.fixture(autouse=True)
def _no_gitleaks(monkeypatch):
    monkeypatch.setenv("COMMONTRACES_GITLEAKS", "off")
