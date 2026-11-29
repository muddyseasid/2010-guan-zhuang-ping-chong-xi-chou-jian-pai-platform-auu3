from copy import deepcopy
import pytest
from glass_rinse.workbench import Workbench


@pytest.fixture(scope='session')
def bench():
    return Workbench.fixture()


@pytest.fixture
def sample(bench):
    return deepcopy(bench.payload['tickets'][205])
