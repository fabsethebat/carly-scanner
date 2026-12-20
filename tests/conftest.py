import pytest

from carly_scanner.core.session import Session
from carly_scanner.core.transport.mock_elm import MockElm


class RealLikeMock(MockElm):
    """Mock that *claims* to be real hardware, to prove the guard's real-mode rules."""

    is_real = True
    name = "fake-real"


@pytest.fixture
def real_like_mock() -> RealLikeMock:
    """A fresh :class:`RealLikeMock`. Use this fixture instead of importing the
    class: ``tests`` is not a package, so ``from tests.conftest import ...``
    only works under ``python -m pytest``, not plain ``pytest``."""
    return RealLikeMock()


@pytest.fixture
def mock() -> MockElm:
    return MockElm()


@pytest.fixture
async def session(mock: MockElm):
    s = Session(mock)
    await s.connect()
    yield s
    await s.close()
