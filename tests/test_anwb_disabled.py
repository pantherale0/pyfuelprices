"""Regression tests for disabling the unreliable ANWB feed."""

import asyncio
from unittest.mock import Mock

from pyfuelprices import FuelPrices
from pyfuelprices.const import PROP_AREA_LAT, PROP_AREA_LONG, PROP_AREA_RADIUS
from pyfuelprices.sources.mapping import COUNTRY_MAP, SOURCE_MAP


def test_anwb_is_not_enabled_or_offered_for_setup():
    """Keep the provider ID without advertising it as usable."""
    _, enabled, available_for_setup, auto_country_mapping = SOURCE_MAP["anwbonderweg"]
    assert (enabled, available_for_setup, auto_country_mapping) == (0, 0, 0)
    assert all("anwbonderweg" not in providers for providers in COUNTRY_MAP.values())
    assert "directlease" in COUNTRY_MAP["NL"]


def test_existing_anwb_configuration_does_not_fetch_prices():
    """An explicitly configured ANWB source must not issue requests."""
    session = Mock(closed=False)
    fuel_prices = FuelPrices.create(
        client_session=session,
        configuration={
            "providers": {"anwbonderweg": {}},
            "areas": [{PROP_AREA_LAT: 52.37, PROP_AREA_LONG: 4.9, PROP_AREA_RADIUS: 5.0}],
        },
    )

    asyncio.run(fuel_prices.update(force=True))

    assert not fuel_prices.configured_sources
    assert not session.mock_calls
