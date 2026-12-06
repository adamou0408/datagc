import pytest

from datagc.config import Config
from datagc.core import Service
from fakes import Clock, FakeSource


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def source():
    return FakeSource()


@pytest.fixture
def config():
    # Background：管理者把 /data 與 /var/log 設為允許範圍
    return Config(allowed_folders=("/data", "/var/log"))


@pytest.fixture
def service(config, source, clock):
    return Service(config=config, source=source, clock=clock)
