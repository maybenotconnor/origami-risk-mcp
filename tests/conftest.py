import logging

import httpx2
import pytest
from fake_origami import BASE, LOGIN, FakeOrigami
from fastmcp import Client

from origami_risk_mcp.origami import Origami
from origami_risk_mcp.server import create_server


@pytest.fixture
def fake():
    return FakeOrigami()


@pytest.fixture
def origami(fake):
    client = Origami(f"http://fake{BASE}", *LOGIN.values())
    client._http = httpx2.AsyncClient(transport=httpx2.ASGITransport(fake.app), base_url=f"http://fake{BASE}")
    return client


@pytest.fixture
async def client(origami):
    async with Client(create_server(origami)) as c:
        yield c


@pytest.fixture
def lines(caplog):
    """The tool-call log lines."""
    caplog.set_level(logging.INFO, logger="origami_risk_mcp")
    return lambda: [r.message for r in caplog.records if r.name == "origami_risk_mcp"]
