# src/kpicalculator/calculators/annual_energy.py
"""Select an asset's time series and integrate it to an annual total."""

from ..adapters.common_model import Asset, TimeSeries
from ..common.constants import SECONDS_PER_YEAR


def first_matching_field(asset: Asset, fields: tuple[str, ...]) -> str | None:
    """Find the first of the given field names that the asset has a time series for.

    Args:
        asset: Asset whose time series are searched
        fields: Field names in priority order

    Returns:
        The first matching field name, or None if the asset has none of them
    """
    return next((name for name in fields if name in asset.time_series), None)


def annualized_total(time_series: TimeSeries) -> float | None:
    """Integrate a rate time series and scale the result to one year.

    Args:
        time_series: Rates per second, such as power in W or gas flow in normal
            m3/s, with a time step in seconds

    Returns:
        Total per year, such as energy in J or gas volume in normal m3, or None if
        the series has a non-positive duration
    """
    duration = time_series.time_step * len(time_series.values)
    if duration <= 0:
        return None
    total = sum(time_series.values) * time_series.time_step
    return total * SECONDS_PER_YEAR / duration
