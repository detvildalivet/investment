from dataclasses import FrozenInstanceError
from datetime import date

import pytest

from investment.models import Result


def test_result_is_immutable():
    r = Result("005930", "삼성전자", 700, "scored", [], {}, date(2026, 12, 26))
    with pytest.raises(FrozenInstanceError):
        r.score = 1000
