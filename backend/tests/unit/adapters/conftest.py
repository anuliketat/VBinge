import json
from pathlib import Path

import pytest

from tests.unit.adapters.test_gate_and_payloads import entry

FIX = Path(__file__).parents[2] / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


@pytest.fixture
def gate_entry():
    return entry()
