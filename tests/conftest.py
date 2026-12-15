import secrets
import subprocess
from pathlib import Path

import pytest

from three_ds_mcp import Console
from three_ds_mcp.protocol import ROLES
from three_ds_mcp.simulator import Simulator

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def build():
    subprocess.run(["make", "sim"], check=True, cwd=ROOT)


@pytest.fixture
def sim(tmp_path):
    with Simulator(
        tmp_path / "sd", keys={role: secrets.token_bytes(16) for role in ROLES}
    ) as instance:
        yield instance


@pytest.fixture
def client(sim, tmp_path):
    with Console("127.0.0.1", sim.keys["admin"], sim.port, workspace=tmp_path) as c:
        yield c
