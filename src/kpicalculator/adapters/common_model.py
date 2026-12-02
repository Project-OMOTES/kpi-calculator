# src/kpicalculator/adapters/common_model.py
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from esdl import esdl

from ..common.constants import (
    CONVERSION_FIELDS,
    DEFAULT_TECHNICAL_LIFETIME_YEARS,
    EMISSION_CONSUMER_FIELDS,
    PRODUCTION_FIELDS,
)


class AssetType(Enum):
    PRODUCER = "Producer"
    CONSUMER = "Consumer"
    STORAGE = "Storage"
    TRANSPORT = "Transport"
    CONVERSION = "Conversion"
    PIPE = "Pipe"
    PUMP = "Pump"
    GEOTHERMAL = "GeothermalSource"


# Time series that emissions are calculated from, in priority order. Asset types without
# an entry have no emission series.
EMISSION_SERIES_FIELDS: MappingProxyType[AssetType, tuple[str, ...]] = MappingProxyType(
    {
        AssetType.PRODUCER: PRODUCTION_FIELDS,
        AssetType.GEOTHERMAL: PRODUCTION_FIELDS,
        AssetType.CONSUMER: EMISSION_CONSUMER_FIELDS,
        AssetType.CONVERSION: CONVERSION_FIELDS,
    }
)


class ConversionKind(Enum):
    """Conversion assets that are classified more precisely than ``AssetType.CONVERSION``."""

    GAS_HEATER = "GasHeater"
    ELECTRIC_BOILER = "ElectricBoiler"
    AIR_WATER_HEAT_PUMP = "AirWaterHeatPump"  # HeatPump with exactly one OutPort
    HEAT_PUMP = "HeatPump"  # any other HeatPump
    CHP = "CHP"


class CostBasis(Enum):
    """Quantity from a time series that variable cost prices are applied to."""

    SUPPLIED_HEAT = "supplied heat"
    ELECTRICITY = "electricity used"
    GAS_VOLUME = "gas volume used"
    NONE = "none"


_SOURCE_ASSET_TYPES = (AssetType.PRODUCER, AssetType.GEOTHERMAL)
_PRODUCTION_KINDS = (
    ConversionKind.GAS_HEATER,
    ConversionKind.ELECTRIC_BOILER,
    ConversionKind.AIR_WATER_HEAT_PUMP,
)
_ELECTRICITY_COST_KINDS = (
    ConversionKind.ELECTRIC_BOILER,
    ConversionKind.AIR_WATER_HEAT_PUMP,
    ConversionKind.HEAT_PUMP,
)


@dataclass
class TimeSeries:
    time_step: float
    values: list[float]


@dataclass
class Asset:
    id: str
    name: str
    asset_type: AssetType

    # Physical properties
    power: float = 0.0  # W
    length: float = 0.0  # m (for pipes)
    volume: float = 0.0  # m³ (for storage)
    cop: float = 0.0  # Coefficient of performance

    # Cost properties
    investment_cost: float = 0.0
    investment_cost_unit: str = "EUR"
    installation_cost: float = 0.0
    installation_cost_unit: str = "EUR"
    fixed_operational_cost: float = 0.0
    fixed_operational_cost_unit: str = "EUR/yr"
    variable_operational_cost: float = 0.0
    variable_operational_cost_unit: str = "EUR/MWh"
    fixed_maintenance_cost: float = 0.0
    fixed_maintenance_cost_unit: str = "EUR/yr"
    variable_maintenance_cost: float = 0.0
    variable_maintenance_cost_unit: str = "EUR/MWh"

    # Lifecycle properties
    # discount_rate is None when not set in ESDL costInformation; calculate_eac
    # then falls back to its discount_rate parameter.
    technical_lifetime: float = DEFAULT_TECHNICAL_LIFETIME_YEARS  # years
    discount_rate: float | None = None  # %
    emission_factor: float = 0.0  # kg/J (converted from ESDL kg/GJ by adapter)

    # Aggregation
    aggregation_count: int = 1

    # Time series data
    time_series: dict[str, TimeSeries] = field(default_factory=dict)

    # Set by EsdlAdapter for the conversion assets listed in ConversionKind
    conversion_kind: ConversionKind | None = None

    @property
    def counts_as_production(self) -> bool:
        """Whether the asset counts towards energy production and gets a per-asset LCOE.

        Returns:
            True for producers, geothermal sources, gas heaters, electric boilers
            and air-to-water heat pumps.
        """
        return self.asset_type in _SOURCE_ASSET_TYPES or self.conversion_kind in _PRODUCTION_KINDS

    @property
    def cost_basis(self) -> CostBasis:
        """Quantity that variable costs per unit of energy or gas volume are applied to.

        Returns:
            The cost basis, or ``CostBasis.NONE`` when a time-series price is not
            supported for the asset, as for consumers.
        """
        if self.conversion_kind in _ELECTRICITY_COST_KINDS:
            return CostBasis.ELECTRICITY
        if self.conversion_kind == ConversionKind.GAS_HEATER:
            return CostBasis.GAS_VOLUME
        if self.asset_type in _SOURCE_ASSET_TYPES or self.conversion_kind == ConversionKind.CHP:
            return CostBasis.SUPPLIED_HEAT
        return CostBasis.NONE


@dataclass
class EnergySystem:
    name: str
    assets: list[Asset]
    unit_conversion: dict[str, float] = field(default_factory=dict)
    source_metadata: dict[str, str] = field(default_factory=dict)
    # Original PyESDL object retained for ESDL export without re-reading from disk.
    # Set by EsdlAdapter for both file-loaded and string-loaded systems.
    # The exporter prefers this over source_metadata['esdl_file'] — if set, the
    # file path is never accessed.  The exporter clears and rewrites KPIs in
    # place, so this object is mutated on each export call.
    esdl_energy_system: esdl.EnergySystem | None = field(default=None, repr=False, compare=False)
