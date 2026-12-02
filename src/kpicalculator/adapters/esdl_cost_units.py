# src/kpicalculator/adapters/esdl_cost_units.py
"""Convert ESDL cost values and their units to the units the cost calculator accepts.

The rules follow MESIDO 0.1.23 where its rejection covers a format that would otherwise
be calculated wrongly. pyESDL ``convert_to_unit`` is not used for costs: 26.10.4 turns
1 EUR/GJ into 2.78e-7 EUR/MWh.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType

from esdl import esdl  # type: ignore[import-untyped]

# One factor for every literal of esdl.MultiplierEnum.
MULTIPLIER_FACTORS: MappingProxyType[str, float] = MappingProxyType(
    {
        "NONE": 1.0,
        "ATTO": 1e-18,
        "FEMTO": 1e-15,
        "PICO": 1e-12,
        "NANO": 1e-9,
        "MICRO": 1e-6,
        "MILLI": 1e-3,
        "CENTI": 1e-2,
        "DECI": 1e-1,
        "DEKA": 1e1,
        "HECTO": 1e2,
        "KILO": 1e3,
        "MEGA": 1e6,
        "GIGA": 1e9,
        "TERA": 1e12,
        "TERRA": 1e12,
        "PETA": 1e15,
        "EXA": 1e18,
    }
)

_UNIT_ATTRIBUTES: tuple[str, ...] = (
    "unit",
    "multiplier",
    "perUnit",
    "perMultiplier",
    "perTimeUnit",
)

# Variable prices per Wh that keep their value and unit when there is no euro prefix
_UNCONVERTED_ENERGY_UNITS: MappingProxyType[str, str] = MappingProxyType(
    {"KILO": "EUR/kWh", "MEGA": "EUR/MWh"}
)


class CostKind(Enum):
    """Kind of ESDL cost, which decides the units that can be converted."""

    INVESTMENT = "investment"
    INSTALLATION = "installation"
    FIXED = "fixed"
    VARIABLE = "variable"


@dataclass(frozen=True)
class CostConversion:
    """Result of converting one ESDL cost.

    A rejected cost has ``value`` 0.0, the reason in ``rejection`` and a ``unit`` that
    the cost calculator does not accept.
    """

    value: float
    unit: str
    rejection: str | None = None
    # perMultiplier that was set without a perUnit and therefore not applied
    ignored_per_multiplier: str | None = None


def _reject(reason: str) -> CostConversion:
    """Build the result for a cost that cannot be converted."""
    return CostConversion(0.0, f"rejected ESDL unit ({reason})", rejection=reason)


def convert_cost(
    value: float,
    unit_spec: esdl.AbstractQuantityAndUnit | None,
    kind: CostKind,
    *,
    length: float,
    power: float,
    volume: float,
) -> CostConversion:
    """Convert an ESDL cost value according to its unit.

    Investment, installation and fixed costs per metre, watt or m3 are multiplied by
    the matching size. Variable prices per unit of energy or gas volume stay prices,
    because the calculator applies them to a time series.

    Args:
        value: Cost value from ESDL.
        unit_spec: Unit of the value, or None, which means a flat amount in EUR.
        kind: Which kind of cost the value is.
        length: Length in m that costs per metre are sized by.
        power: Power in W that costs per watt are sized by.
        volume: Volume in m3 that investment, installation and fixed costs per m3
            are sized by.

    Returns:
        The converted value and unit, or a rejection.
    """
    if unit_spec is None:
        return CostConversion(float(value), "EUR")
    if isinstance(unit_spec, esdl.QuantityAndUnitReference):
        if unit_spec.reference is None:
            return _reject("the unit reference is missing")
        unit_spec = unit_spec.reference
    # pyESDL 26.10.4 loads an enum value that it does not know as None
    for attribute in _UNIT_ATTRIBUTES:
        if getattr(unit_spec, attribute) is None:
            return _reject(f"the value of {attribute} is not a known ESDL value")

    unit = unit_spec.unit.name
    if unit not in ("EURO", "PERCENT", "NONE"):
        return _reject(f"unit {unit} is not supported")
    per_time = unit_spec.perTimeUnit.name
    if per_time not in ("NONE", "YEAR"):
        return _reject(f"per time unit {per_time} is not supported")

    per_unit = unit_spec.perUnit.name
    per_multiplier = unit_spec.perMultiplier.name
    ignored = per_multiplier if per_unit == "NONE" and per_multiplier != "NONE" else None
    if unit == "PERCENT":
        return CostConversion(float(value), "% OF CAPEX", ignored_per_multiplier=ignored)

    euro_factor = MULTIPLIER_FACTORS[unit_spec.multiplier.name]
    if per_unit == "NONE":
        return CostConversion(
            value * euro_factor, _amount_unit(per_time), ignored_per_multiplier=ignored
        )

    if kind is CostKind.VARIABLE:
        return _convert_variable_price(value, unit_spec)
    return _convert_sized_cost(value, unit_spec, kind, length=length, power=power, volume=volume)


def _amount_unit(per_time: str) -> str:
    """Return the unit of an amount that is per year or per no time unit."""
    return "EUR/yr" if per_time == "YEAR" else "EUR"


def _convert_sized_cost(
    value: float,
    unit_spec: esdl.QuantityAndUnitType,
    kind: CostKind,
    *,
    length: float,
    power: float,
    volume: float,
) -> CostConversion:
    """Convert an investment, installation or fixed cost per unit of size to an amount.

    Args:
        value: Cost per unit of size from ESDL.
        unit_spec: Unit with a perUnit, in euros and per no time unit or per year.
        kind: Which kind of cost the value is.
        length: Length in m that costs per metre are sized by.
        power: Power in W that costs per watt are sized by.
        volume: Volume in m3 that costs per m3 are sized by.

    Returns:
        The sized amount, or a rejection.
    """
    per_unit = unit_spec.perUnit.name
    sizes = {
        "METRE": ("length", length),
        "WATT": ("power", power),
        "CUBIC_METRE": ("volume", volume),
    }
    if per_unit not in sizes:
        return _reject(f"{kind.value} cost per {per_unit} is not supported")
    size_name, size = sizes[per_unit]
    if size <= 0:
        return _reject(f"a cost per {per_unit} needs a {size_name} above 0, got {size}")
    euro_value = value * MULTIPLIER_FACTORS[unit_spec.multiplier.name]
    return CostConversion(
        euro_value * size / MULTIPLIER_FACTORS[unit_spec.perMultiplier.name],
        _amount_unit(unit_spec.perTimeUnit.name),
    )


def _convert_variable_price(value: float, unit_spec: esdl.QuantityAndUnitType) -> CostConversion:
    """Convert a variable price per unit of energy or of gas volume.

    Args:
        value: Price from ESDL.
        unit_spec: Unit with a perUnit, in euros and per no time unit or per year.

    Returns:
        The converted price, or a rejection.
    """
    per_unit = unit_spec.perUnit.name
    per_time = unit_spec.perTimeUnit.name
    multiplier = unit_spec.multiplier.name
    per_multiplier = unit_spec.perMultiplier.name
    # The price in EUR per one perUnit without a prefix
    base_price = value * MULTIPLIER_FACTORS[multiplier] / MULTIPLIER_FACTORS[per_multiplier]

    if per_time == "NONE" and per_unit == "WATTHOUR":
        if multiplier == "NONE" and per_multiplier in _UNCONVERTED_ENERGY_UNITS:
            return CostConversion(float(value), _UNCONVERTED_ENERGY_UNITS[per_multiplier])
        return CostConversion(base_price * MULTIPLIER_FACTORS["MEGA"], "EUR/MWh")
    if per_time == "NONE" and per_unit == "CUBIC_METRE":
        # gas_consumption is in normal m3/s (simulator-core 0.9.1)
        return CostConversion(base_price, "EUR/Nm3")
    per_time_text = "" if per_time == "NONE" else f" per {per_time}"
    return _reject(f"variable cost per {per_unit}{per_time_text} is not supported")
