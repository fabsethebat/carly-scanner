import pytest

from carly_scanner.core.session import Session
from carly_scanner.core.transport.mock_elm import MockElm


class RealLikeMock(MockElm):
    """Mock that *claims* to be real hardware, to prove the guard's real-mode rules."""

    is_real = True
    name = "fake-real"


@pytest.fixture
def mock() -> MockElm:
    return MockElm()


@pytest.fixture
async def session(mock: MockElm):
    s = Session(mock)
    await s.connect()
    yield s
    await s.close()
