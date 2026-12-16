import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from forensibot import synth  # noqa: E402
from forensibot.agent import Agent  # noqa: E402
from forensibot.config import Settings  # noqa: E402
from fake_model import FakeModel  # noqa: E402


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    root = tmp_path_factory.mktemp("samples")
    synth.write_all_samples(root, seed=42)
    return root


@pytest.fixture()
def settings(tmp_path):
    return Settings(output_dir=tmp_path / "out", api_key="test-not-a-real-key")


@pytest.fixture()
def make_agent(settings):
    def make(mode="good"):
        model = FakeModel(mode)
        return Agent(settings, client_factory=lambda: model), model
    return make
