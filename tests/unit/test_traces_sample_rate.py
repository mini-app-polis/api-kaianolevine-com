"""How much of the API Sentry traces: a sample of production, nothing else."""

from __future__ import annotations

import pytest

from kaianolevine_api.main import PRODUCTION_TRACES_SAMPLE_RATE, traces_sample_rate


@pytest.mark.parametrize(
    ("environment", "rate"),
    [
        ("production", PRODUCTION_TRACES_SAMPLE_RATE),
        ("Production", PRODUCTION_TRACES_SAMPLE_RATE),
        ("development", 0.0),
        ("local", 0.0),
        ("test", 0.0),
    ],
)
def test_only_production_is_traced(environment: str, rate: float) -> None:
    assert traces_sample_rate(environment) == rate


def test_production_traces_a_sample() -> None:
    assert 0 < PRODUCTION_TRACES_SAMPLE_RATE < 1
