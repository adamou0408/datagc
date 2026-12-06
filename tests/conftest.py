import pytest

from datagc.config import Config
from datagc.core import Service
from datagc.lists import ListStore
from fakes import Clock, FakeSource


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def source():
    return FakeSource()


@pytest.fixture
def config(tmp_path):
    # Background：管理者把 /data 與 /var/log 設為允許範圍
    return Config(allowed_folders=("/data", "/var/log"), state_dir=tmp_path / "state")


@pytest.fixture
def service(config, source, clock):
    return Service(config=config, source=source, store=ListStore(config.state_dir, clock), clock=clock)
