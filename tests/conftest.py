"""Pipeline tests check signal DETECTION, so they run with the owner hold off.
The real config keeps signals.hold = true (see test_signal_hold_is_on_until_the_owner_approves)."""
import copy

import pytest

from engine import run as R


@pytest.fixture(autouse=True)
def _signals_not_held(monkeypatch):
    real = R.load

    def no_hold(*a, **k):
        cfg = copy.deepcopy(real(*a, **k))
        cfg["rules"]["signals"]["hold"] = False
        return cfg
    monkeypatch.setattr(R, "load", no_hold)
