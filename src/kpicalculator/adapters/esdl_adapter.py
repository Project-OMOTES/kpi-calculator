# src/kpicalculator/adapters/esdl_adapter.py
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd  # type: ignore[import-untyped]
from esdl import esdl  # type: ignore[import-untyped]
from esdl.esdl_handler import EnergySystemHandler  # type: ignore[import-untyped]

from ..common.constants import (
    COMPOSITE_KEY_SEPARATOR,
    DEFAULT_TECHNICAL_LIFETIME_YEARS,
    MOD_SUFFIX_LENGTH,
    OPTIMAL_TOPOLOGY_SUFFIX,
    OPTIMAL_TOPOLOGY_SUFFIX_LENGTH,
)
from ..exceptions import SecurityError, ValidationError
from ..security.credential_manager import CredentialManager
from ..security.input_validator import InputValidator
from .base_adapter import BaseAdapter, ValidationResult
from .common_model import (
    EMISSION_SERIES_FIELDS,
    Asset,
    AssetType,
    ConversionKind,
    EnergySystem,
    TimeSeries,
)
from .database_time_series_loader import DatabaseTimeSeriesLoader
from .esdl_cost_units import CostKind, convert_cost
from .time_series_manager import TimeSeriesManager

# costInformation fields that are reported but not added to any cost
_COMBINED_COST_FIELDS: tuple[str, ...] = (
    "fixedOperationalAndMaintenanceCosts",
    "variableOperationalAndMaintenanceCosts",
)


def _get_nonzero_cost(
    cost_info: esdl.CostInformation, esdl_field: str
) -> esdl.GenericProfile | None:
    """Return the cost element of a costInformation field if it has a non-zero value."""
    cost_element = getattr(cost_info, esdl_field, None)
    if cost_element and getattr(cost_element, "value", None):
        return cost_element
    return None


class EsdlAdapter(BaseAdapter):
    """Adapter for loading energy system data from ESDL files with database support.

    Supports both XML time series files (for testing) and database profiles
    (InfluxDBProfile and PostgreSQL DataTableProfile, for production) following the MESIDO
    pattern.
    """

    def __init__(
        self,
        credential_manager: CredentialManager | None = None,
        *,
        allow_passwordless_database: bool = False,
    ):
        """Initialize the ESDL adapter.

        Args:
            credential_manager: Optional credential manager for InfluxDB access. PostgreSQL
                DataTableProfiles take their login from pyESDL's ``Credentials`` registry.
            allow_passwordless_database: Read PostgreSQL DataTableProfiles without a complete
                registered login instead of failing closed (see ``DatabaseTimeSeriesLoader``).
        """
        super().__init__()
        self.database_loader = DatabaseTimeSeriesLoader(
            credential_manager, allow_passwordless_database=allow_passwordless_database
        )
        # Session-level warning tracking to prevent log spam
        self._logged_warnings: set[str] = set()
        self._legacy_asset_count = 0
        self.time_series_manager = TimeSeriesManager(
            credential_manager, allow_passwordless_database=allow_passwordless_database
        )
        self.logger = logging.getLogger(__name__)

    def load_data(  # type: ignore[override]  # narrows source: Any → str | Path intentionally
        self,
        source: str | Path,
        time_series_file: str | None = None,
        timeseries_dataframes: dict[str, pd.DataFrame] | None = None,
        use_database_profiles: bool = True,
    ) -> EnergySystem:
        """Load energy system data from an ESDL file.

        Costs are extracted from ESDL costInformation elements.

        Args:
            source: Path to the ESDL file (str or Path).
            time_series_file: Optional XML time series file path (testing only).
            timeseries_dataframes: Optional dict mapping asset IDs to pandas DataFrames
                with time-indexed energy/power data. When provided, takes precedence
                over database loading and time_series_file.
            use_database_profiles: Whether to load database profiles (InfluxDB, DataTable).

        Returns:
            EnergySystem object with costs from ESDL costInformation.

        Raises:
            TypeError: If source is not a str or Path.
        """
        if not isinstance(source, (str, Path)):
            raise TypeError(f"EsdlAdapter only supports file paths, got {type(source).__name__}")

        esdl_file = str(source)

        # Validate inputs with security checks
        validation_result = self.validate_source(esdl_file)
        if not validation_result.is_valid:
            raise ValueError(f"Invalid ESDL file: {validation_result.errors}")

        # Secure file path validation
        try:
            secure_esdl_path = InputValidator.validate_file_path(
                esdl_file, allowed_extensions=[".esdl"], must_exist=True
            )
            esdl_file = str(secure_esdl_path)
        except (ValidationError, SecurityError) as e:
            raise ValidationError(f"ESDL file security validation failed: {e}") from e

        # Load ESDL file
        esh = EnergySystemHandler()
        es = esh.load_file(esdl_file)

        # Derive model name from file path
        model_name = Path(esdl_file).stem
        if OPTIMAL_TOPOLOGY_SUFFIX in model_name[-20:]:
            model_name = model_name[:-OPTIMAL_TOPOLOGY_SUFFIX_LENGTH]
        if "mod" in model_name[-4:]:
            model_name = model_name[:-MOD_SUFFIX_LENGTH]

        return self._process_energy_system(
            es=es,
            model_name=model_name,
            source_metadata={"esdl_file": esdl_file},
            time_series_file=time_series_file,
            timeseries_dataframes=timeseries_dataframes,
            use_database_profiles=use_database_profiles,
        )

    def load_from_string(
        self,
        esdl_string: str,
        timeseries_dataframes: dict[str, pd.DataFrame] | None = None,
        use_database_profiles: bool = False,
    ) -> EnergySystem:
        """Load energy system data from ESDL XML string content.

        This method allows loading ESDL data directly from a string without
        needing a file. Useful for integration with systems that provide
        ESDL content in memory (e.g., simulator_worker).

        Costs are extracted from ESDL costInformation elements.

        Note:
            The default `use_database_profiles=False` reflects the typical use case
            for string loading: in-memory workflows where time series data is provided
            via `timeseries_dataframes` rather than fetched from a database.

        Args:
            esdl_string: ESDL XML content as a string
            timeseries_dataframes: Optional dict mapping asset IDs to pandas DataFrames
                with time-indexed energy/power data.
            use_database_profiles: Whether to load database profiles (default False
                for in-memory workflows)

        Returns:
            EnergySystem object with costs from ESDL costInformation

        Raises:
            ValidationError: If esdl_string is empty or cannot be parsed
        """
        # Validate input
        if not esdl_string or not esdl_string.strip():
            raise ValidationError("ESDL string content cannot be empty")

        es = self._parse_esdl_string(esdl_string)

        # Use energy system name if available, otherwise default
        model_name = es.name if es.name else "esdl_from_string"

        return self._process_energy_system(
            es=es,
            model_name=model_name,
            source_metadata={"esdl_source": "string"},
            time_series_file=None,
            timeseries_dataframes=timeseries_dataframes,
            use_database_profiles=use_database_profiles,
        )

    def load_from_esdl_object(
        self,
        es: esdl.EnergySystem,
        timeseries_dataframes: dict[str, pd.DataFrame] | None = None,
        use_database_profiles: bool = False,
    ) -> EnergySystem:
        """Load from an already-parsed PyESDL EnergySystem object.

        Prefer this over ``load_from_string()`` when the caller has already parsed
        the ESDL XML — for example, when the object must be inspected before loading
        (e.g. port→asset resolution in ``SimulatorAdapter``).  Use
        ``load_from_string()`` when only the raw XML string is available.

        Avoids a second ``EnergySystemHandler.load_from_string()`` call when the
        caller has already parsed the ESDL (e.g. ``SimulatorAdapter``).

        Args:
            es: Parsed PyESDL EnergySystem.
            timeseries_dataframes: Optional asset-id-keyed DataFrames.
            use_database_profiles: Whether to load database profiles (InfluxDB, DataTable).

        Returns:
            EnergySystem with costs extracted from the ESDL object.
        """
        model_name = es.name if es.name else "esdl_from_object"
        return self._process_energy_system(
            es=es,
            model_name=model_name,
            source_metadata={"esdl_source": "object"},
            time_series_file=None,
            timeseries_dataframes=timeseries_dataframes,
            use_database_profiles=use_database_profiles,
        )

    def _process_energy_system(
        self,
        es: esdl.EnergySystem,
        model_name: str,
        source_metadata: dict[str, str],
        time_series_file: str | None,
        timeseries_dataframes: dict[str, pd.DataFrame] | None,
        use_database_profiles: bool,
    ) -> EnergySystem:
        """Process a loaded ESDL EnergySystem into our internal EnergySystem model.

        This is the shared processing logic used by both load_data() and load_from_string().

        Args:
            es: The pyesdl EnergySystem object
            model_name: Name for the energy system
            source_metadata: Metadata about the source (file path or "string")
            time_series_file: Optional XML time series file path
            timeseries_dataframes: Optional dict of asset ID to DataFrame mappings
            use_database_profiles: Whether to load database profiles

        Returns:
            EnergySystem object with processed assets and costs
        """
        time_series_dict = self._load_time_series(
            es, time_series_file, timeseries_dataframes, use_database_profiles
        )

        energy_system = EnergySystem(
            name=model_name,
            assets=[],
            unit_conversion=self.unit_conversions or {},
            source_metadata=source_metadata,
            esdl_energy_system=es,
        )

        self._populate_assets(es, time_series_dict, energy_system)
        self._log_session_summary()
        self._check_energy_system(energy_system)

        return energy_system

    def _load_time_series(
        self,
        es: esdl.EnergySystem,
        time_series_file: str | None,
        timeseries_dataframes: dict[str, pd.DataFrame] | None,
        use_database_profiles: bool,
    ) -> dict[str, TimeSeries]:
        """Load time series from available sources in priority order."""
        source_priority = ["dataframes"]
        if use_database_profiles:
            source_priority.append("database")
        if time_series_file:
            source_priority.append("xml")
        source_priority.append("empty")

        time_series_dict, ts_validation = self.time_series_manager.load_time_series(
            es,
            timeseries_dataframes=timeseries_dataframes,
            xml_file=time_series_file,
            source_priority=source_priority,
        )

        if not ts_validation.is_valid:
            for error in ts_validation.errors:
                self.logger.error(f"Time series loading error: {error}")
        for warning in ts_validation.warnings:
            self.logger.warning(f"Time series loading warning: {warning}")

        return time_series_dict

    def _populate_assets(
        self,
        es: esdl.EnergySystem,
        time_series_dict: dict[str, TimeSeries],
        energy_system: EnergySystem,
    ) -> None:
        """Iterate ESDL contents and add supported assets to the energy system."""
        for esdl_element in es.eAllContents():
            if not isinstance(esdl_element, esdl.Asset):
                continue
            if isinstance(esdl_element, esdl.Joint):
                continue
            if (
                hasattr(esdl_element, "state")
                and esdl_element.state
                and esdl_element.state.value != 0
            ):
                continue

            asset = self._create_asset_from_esdl(esdl_element, time_series_dict)
            if asset:
                energy_system.assets.append(asset)

    def _check_energy_system(self, energy_system: EnergySystem) -> None:
        """Validate the populated energy system, raising on structural errors."""
        validation = self._validate_energy_system(energy_system)
        for warning in validation.warnings:
            self.logger.warning("Energy system validation: %s", warning)
        if not validation.is_valid:
            for error in validation.errors:
                self.logger.error("Energy system validation error: %s", error)
            raise ValidationError(
                f"Energy system failed structural validation: {validation.errors}"
            )

    def validate_source(self, source: str) -> ValidationResult:  # type: ignore[override]
        """Validate ESDL file path and basic structure.

        Args:
            source: Path to ESDL file as a string (Path objects are normalised to str
                by ``load_data`` before this method is called).

        Returns:
            ValidationResult indicating if source is valid
        """
        errors: list[str] = []
        warnings: list[str] = []

        if not isinstance(source, str):
            errors.append("ESDL source must be a file path string")
            return ValidationResult(False, errors, warnings)

        file_path = Path(source)

        if not file_path.exists():
            errors.append(f"ESDL file does not exist: {source}")
        elif not file_path.is_file():
            errors.append(f"ESDL path is not a file: {source}")
        elif file_path.suffix.lower() != ".esdl":
            warnings.append(f"File does not have .esdl extension: {source}")

        return ValidationResult(len(errors) == 0, errors, warnings)

    def get_supported_source_type(self) -> str:
        """Return identifier for ESDL adapter."""
        return "esdl"

    def get_supported_parameters(self) -> list[str]:
        """Return list of supported optional parameters."""
        return [
            "time_series_file",
            "timeseries_dataframes",
            "use_database_profiles",
        ]

    def _create_asset_from_esdl(
        self,
        esdl_element: esdl.Asset,
        time_series_dict: dict[str, TimeSeries],
    ) -> Asset | None:
        """Create an Asset object from an ESDL element.

        Args:
            esdl_element: ESDL element
            time_series_dict: Time series dictionary

        Returns:
            Asset object or None if the element is not supported
        """
        # Get asset type
        asset_type = self._get_asset_type(esdl_element)
        if not asset_type:
            return None

        # Get asset properties
        asset_dict = {
            "id": esdl_element.id,
            "name": esdl_element.name,
            "asset_type": asset_type,
            "length": self._get_length(esdl_element),
            "power": self._get_power(esdl_element),
            "cop": self._get_cop(esdl_element),
            "volume": self._get_volume(esdl_element),
            "technical_lifetime": self._get_tech_lifetime(esdl_element),
            "aggregation_count": self._get_aggregation_count(esdl_element),
            "emission_factor": self._get_emission_factor(esdl_element),
            "conversion_kind": self._get_conversion_kind(esdl_element),
        }

        # Extract costs from ESDL costInformation (production)
        costs_from_esdl = self._extract_costs_from_esdl(esdl_element)
        asset_dict.update(costs_from_esdl)

        # Get time series data - priority to database profiles
        time_series_data = {}

        # Priority 1: Database time series (production)
        # Check for any time series with composite keys (asset_id|field_name)
        for composite_key, ts_data in time_series_dict.items():
            if COMPOSITE_KEY_SEPARATOR in composite_key:
                asset_id, field_name = composite_key.split(COMPOSITE_KEY_SEPARATOR, 1)
                if asset_id == esdl_element.id:
                    # Use InfluxDBProfile.field / DataTableProfile.columnName as the time series key
                    time_series_data[field_name] = ts_data
                    self.logger.debug(
                        f"Using database profile for asset {esdl_element.id} "
                        f"parameter '{field_name}'"
                    )

        # Fallback: check for direct asset_id key (legacy single-parameter systems)
        if not time_series_data and esdl_element.id in time_series_dict:
            # For legacy systems that don't specify parameter names, we cannot arbitrarily
            # assign parameter types. Log a warning once per session and track count.
            self._legacy_asset_count += 1
            warning_key = "legacy_time_series_without_parameters"

            if warning_key not in self._logged_warnings:
                self.logger.warning(
                    f"Found assets with time series data but no parameter information. "
                    f"Use InfluxDBProfile.field, DataTableProfile.columnName or XML parameterId "
                    f"for proper parameter mapping. "
                    f"(First occurrence: asset {esdl_element.id})"
                )
                self._logged_warnings.add(warning_key)
            # Don't add arbitrary mappings - let the system work without time series for this asset

        if time_series_data:
            asset_dict["time_series"] = time_series_data

        # Validate asset properties for security and data integrity
        try:
            validated_asset_dict = InputValidator.validate_asset_properties(asset_dict)
            return Asset(**validated_asset_dict)
        except (ValidationError, SecurityError) as e:
            self.logger.warning(f"Asset validation failed for {esdl_element.id}: {e}")
            # Return None to skip invalid assets rather than failing completely
            return None

    def _get_asset_type(self, esdl_element: esdl.Asset) -> AssetType | None:
        """Get the asset type from an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            AssetType enum value or None if the element is not supported
        """
        if isinstance(esdl_element, esdl.GeothermalSource):
            return AssetType.GEOTHERMAL
        if isinstance(esdl_element, esdl.Producer):
            return AssetType.PRODUCER
        if isinstance(esdl_element, esdl.Consumer):
            return AssetType.CONSUMER
        if isinstance(esdl_element, esdl.Storage):
            return AssetType.STORAGE
        if isinstance(esdl_element, esdl.Conversion):
            return AssetType.CONVERSION
        if isinstance(esdl_element, esdl.Pipe):
            return AssetType.PIPE
        if isinstance(esdl_element, esdl.Pump):
            return AssetType.PUMP
        if isinstance(esdl_element, esdl.Transport):
            return AssetType.TRANSPORT
        return None

    def _get_conversion_kind(self, esdl_element: esdl.Asset) -> ConversionKind | None:
        """Get the conversion kind of an ESDL element.

        A heat pump with exactly one OutPort is classified as air-to-water. Only
        OutPorts are counted, so additional InPorts do not change the classification.
        """
        if isinstance(esdl_element, esdl.GasHeater):
            return ConversionKind.GAS_HEATER
        if isinstance(esdl_element, esdl.ElectricBoiler):
            return ConversionKind.ELECTRIC_BOILER
        if isinstance(esdl_element, esdl.HeatPump):
            out_ports = sum(isinstance(port, esdl.OutPort) for port in esdl_element.port)
            if out_ports == 1:
                return ConversionKind.AIR_WATER_HEAT_PUMP
            return ConversionKind.HEAT_PUMP
        if isinstance(esdl_element, esdl.CHP):
            return ConversionKind.CHP
        return None

    def _get_length(self, esdl_element: esdl.Asset) -> float:
        """Get the length of an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            Length in meters or 0.0 if not applicable
        """
        if isinstance(esdl_element, esdl.Pipe):
            return float(esdl_element.length) if esdl_element.length is not None else 0.0
        return 0.0

    def _get_power(self, esdl_element: esdl.Asset) -> float:
        """Get the power of an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            Power in watts or 0.0 if not applicable
        """
        if isinstance(esdl_element, esdl.Producer | esdl.Consumer | esdl.Conversion):
            # HybridHeatPump and ProductionPlant have no power attribute
            return float(getattr(esdl_element, "power", None) or 0.0)
        return 0.0

    def _get_cop(self, esdl_element: esdl.Asset) -> float:
        """Get the COP of an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            COP or 0.0 if not applicable
        """
        if isinstance(esdl_element, esdl.GeothermalSource):
            if esdl_element.COP is None:
                return 0.0
            return float(esdl_element.COP)
        return 0.0

    def _get_cost_length(self, esdl_element: esdl.Asset) -> float:
        """Get the length in m of a pipe or electricity cable, otherwise 0.0."""
        if isinstance(esdl_element, esdl.ElectricityCable):
            return float(esdl_element.length or 0.0)
        return self._get_length(esdl_element)

    def _get_cost_power(self, esdl_element: esdl.Asset) -> float:
        """Get the power that costs per watt are sized by.

        An ATES is sized by ``maxDischargeRate``, with no fallback to another
        attribute, and a heat exchanger by ``capacity``. Returns 0.0 if not set or not
        applicable.
        """
        if isinstance(esdl_element, esdl.ATES):
            return float(esdl_element.maxDischargeRate or 0.0)
        if isinstance(esdl_element, esdl.HeatExchange):
            return float(esdl_element.capacity or 0.0)
        return self._get_power(esdl_element)

    def _get_volume(self, esdl_element: esdl.Asset) -> float:
        """Get the volume of an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            Volume in cubic meters or 0.0 if not applicable
        """
        if isinstance(esdl_element, esdl.Storage):
            # Battery has no volume attribute
            return float(getattr(esdl_element, "volume", None) or 0.0)
        return 0.0

    def _get_tech_lifetime(self, esdl_element: esdl.Asset) -> float:
        """Get the technical lifetime of an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            Technical lifetime in years
        """
        if esdl_element.technicalLifetime is None:
            return DEFAULT_TECHNICAL_LIFETIME_YEARS
        if esdl_element.technicalLifetime == 0.0:
            logging.info(f"Technical life time not set or zero for asset {esdl_element.name}")
            return DEFAULT_TECHNICAL_LIFETIME_YEARS
        return float(esdl_element.technicalLifetime)

    def _get_aggregation_count(self, esdl_element: esdl.Asset) -> int:
        """Get the aggregation count of an ESDL element.

        Args:
            esdl_element: ESDL element

        Returns:
            Aggregation count or 0 if not applicable
        """
        if esdl_element.aggregationCount:
            return int(esdl_element.aggregationCount)
        return 0

    def _get_emission_factor(self, esdl_element: esdl.Asset) -> float:
        """Get the emission factor of an ESDL element.

        Only the first port that has a carrier is read. If that carrier is an
        ``EnergyCarrier``, its emission factor is returned. Any other carrier type
        (``HeatCommodity`` and the other ``Commodity`` types, whose ``emission``
        attribute is not read) gives ``0.0`` and a DEBUG message. For a producer,
        geothermal source, consumer or conversion asset a WARNING is also logged when
        a later port has an ``EnergyCarrier`` with a non-zero factor.

        Args:
            esdl_element: ESDL element

        Returns:
            Emission factor in kg/J (converted from ESDL kg/GJ via division by 1e9),
            or 0.0 if the first carrier is not an ``EnergyCarrier`` or no port has a
            carrier.
        """
        # Uses ESDL carrier emission factors (in kg/GJ)
        # Converts to kg/J for use in emission calculations
        # TODO: Implement dynamic unit conversion based on ESDL emissionUnit specifications
        # (pending frontend team discussion)
        for port in esdl_element.port:
            if port.carrier is not None:
                if isinstance(port.carrier, esdl.EnergyCarrier):
                    return float(port.carrier.emission) / 1e9  # kg/GJ → kg/J
                # Treat as zero-emission with a debug log so callers can detect the gap.
                self.logger.debug(
                    "Carrier '%s' on asset '%s' is not an EnergyCarrier (type: %s). "
                    "Emission factor set to 0.0.",
                    getattr(port.carrier, "name", "<unnamed>"),
                    esdl_element.name,
                    type(port.carrier).__name__,
                )
                self._warn_unused_emitting_carrier(esdl_element)
                return 0.0
        return 0.0

    def _warn_unused_emitting_carrier(self, esdl_element: esdl.Asset) -> None:
        """Warn when port order hides an emitting carrier of an asset with emissions.

        Called when the asset's first carrier is not an ``EnergyCarrier``, so any
        ``EnergyCarrier`` found here is on a later port.
        """
        if self._get_asset_type(esdl_element) not in EMISSION_SERIES_FIELDS:
            return
        for port in esdl_element.port:
            carrier = port.carrier
            if isinstance(carrier, esdl.EnergyCarrier) and carrier.emission:
                self.logger.warning(
                    "Emission factor of asset '%s' is 0.0 because its first carrier is "
                    "not an EnergyCarrier. The non-zero emission factor of carrier '%s' "
                    "on a later port is not used.",
                    esdl_element.name,
                    carrier.name,
                )
                return

    def _extract_costs_from_esdl(self, esdl_asset: esdl.Asset) -> dict[str, float | str | None]:
        """Extract cost information from ESDL costInformation element.

        Uses standard PyEcore attribute access to extract cost data from ESDL schema.
        Units are converted by ``esdl_cost_units.convert_cost``. A cost with a unit
        that cannot be converted is left out of the returned dict and logged as a
        WARNING. The combined operational-and-maintenance fields are not added to any
        cost.

        Args:
            esdl_asset: ESDL asset element

        Returns:
            Dictionary with cost fields and units, or empty dict if no costInformation
        """
        costs: dict[str, float | str | None] = {}

        # Check if asset has costInformation
        if not (hasattr(esdl_asset, "costInformation") and esdl_asset.costInformation):
            return costs

        cost_info = esdl_asset.costInformation

        # Per-asset discount rate in percent (e.g. 5 for 5%)
        discount_rate = self._read_discount_rate(esdl_asset.name, cost_info)
        if discount_rate is not None:
            costs["discount_rate"] = discount_rate

        # Mapping of ESDL cost fields to cost kind and asset dict key
        cost_mappings = {
            "investmentCosts": (CostKind.INVESTMENT, "investment_cost"),
            "installationCosts": (CostKind.INSTALLATION, "installation_cost"),
            "fixedOperationalCosts": (CostKind.FIXED, "fixed_operational_cost"),
            "variableOperationalCosts": (CostKind.VARIABLE, "variable_operational_cost"),
            "fixedMaintenanceCosts": (CostKind.FIXED, "fixed_maintenance_cost"),
            "variableMaintenanceCosts": (CostKind.VARIABLE, "variable_maintenance_cost"),
        }

        # Extract each cost type
        for esdl_field, (kind, cost_key) in cost_mappings.items():
            cost_element = _get_nonzero_cost(cost_info, esdl_field)
            if cost_element is not None:
                converted = self._convert_cost(esdl_asset, esdl_field, cost_element, kind)
                if converted is not None:
                    costs[cost_key], costs[f"{cost_key}_unit"] = converted

        self._warn_combined_cost_fields(esdl_asset, cost_info)
        return costs

    @staticmethod
    def _unsupported_percent_fields(unit_spec: esdl.QuantityAndUnitType) -> list[str]:
        """Return the unit fields that stop a value being a plain annual percentage."""
        unsupported = []
        # pyESDL loads an enum value that it does not know as None
        for attribute, accepted in (
            ("unit", (esdl.UnitEnum.PERCENT,)),
            ("perUnit", (esdl.UnitEnum.NONE,)),
            ("multiplier", (esdl.MultiplierEnum.NONE,)),
            ("perMultiplier", (esdl.MultiplierEnum.NONE,)),
            ("perTimeUnit", (esdl.TimeUnitEnum.NONE, esdl.TimeUnitEnum.YEAR)),
        ):
            value = getattr(unit_spec, attribute)
            if value not in accepted:
                unsupported.append(f"{attribute}={'unknown' if value is None else value.name}")
        return unsupported

    def _read_discount_rate(self, asset_name: str, cost_info: esdl.CostInformation) -> float | None:
        """Return the discount rate in percent, or None if unset or unusable."""
        profile = getattr(cost_info, "discountRate", None)
        if profile is None:
            return None
        if not isinstance(profile, esdl.SingleValue):
            self.logger.warning(
                "Asset '%s': discountRate of type %s is not supported (SingleValue only).",
                asset_name,
                type(profile).__name__,
            )
            return None
        unit_spec = profile.profileQuantityAndUnit
        if isinstance(unit_spec, esdl.QuantityAndUnitReference):
            if unit_spec.reference is None:
                self.logger.warning(
                    "Asset '%s': discountRate skipped, its unit reference is missing; "
                    "the default rate is used.",
                    asset_name,
                )
                return None
            unit_spec = unit_spec.reference
        # A missing profileQuantityAndUnit is read as plain PERCENT. Otherwise only an annual
        # percentage is accepted: no perUnit or multipliers, and perTimeUnit NONE or YEAR.
        if unit_spec is not None:
            unsupported = self._unsupported_percent_fields(unit_spec)
            if unsupported:
                self.logger.warning(
                    "Asset '%s': discountRate skipped, only an annual percentage is supported "
                    "(found %s); the default rate is used.",
                    asset_name,
                    ", ".join(unsupported),
                )
                return None
        rate = float(profile.value)
        if not 0 <= rate <= 100:
            self.logger.warning(
                "Asset '%s': discountRate=%s is outside [0, 100] and is skipped.",
                asset_name,
                rate,
            )
            return None
        if 0 < rate < 1:
            self.logger.warning(
                "Asset '%s': discountRate=%s looks like a ratio, not a percentage; kept as is.",
                asset_name,
                rate,
            )
        return rate

    def _convert_cost(
        self,
        esdl_asset: esdl.Asset,
        esdl_field: str,
        cost_element: esdl.GenericProfile,
        kind: CostKind,
    ) -> tuple[float, str] | None:
        """Convert one cost of an asset and log what is rejected or ignored.

        Args:
            esdl_asset: Asset that the cost belongs to
            esdl_field: Name of the costInformation field, used in warnings
            cost_element: Cost element with a non-zero value
            kind: Kind of the cost

        Returns:
            The converted value and its unit, or None when the cost is rejected
        """
        conversion = convert_cost(
            cost_element.value,
            getattr(cost_element, "profileQuantityAndUnit", None),
            kind,
            length=self._get_cost_length(esdl_asset),
            power=self._get_cost_power(esdl_asset),
            volume=self._get_volume(esdl_asset),
        )
        if conversion.rejection:
            self.logger.warning(
                "Cost in %s of asset '%s' ignored: %s.",
                esdl_field,
                esdl_asset.name,
                conversion.rejection,
            )
            return None
        if conversion.ignored_per_multiplier:
            self.logger.warning(
                "Cost in %s of asset '%s' has perMultiplier %s without a perUnit. "
                "The perMultiplier is ignored.",
                esdl_field,
                esdl_asset.name,
                conversion.ignored_per_multiplier,
            )
        return conversion.value, conversion.unit

    def _warn_combined_cost_fields(
        self, esdl_asset: esdl.Asset, cost_info: esdl.CostInformation
    ) -> None:
        """Warn about non-zero combined operational-and-maintenance costs."""
        for esdl_field in _COMBINED_COST_FIELDS:
            if _get_nonzero_cost(cost_info, esdl_field) is not None:
                self.logger.warning(
                    "Cost in %s of asset '%s' is not included. Only the separate "
                    "operational and maintenance cost fields are added.",
                    esdl_field,
                    esdl_asset.name,
                )

    def _log_session_summary(self) -> None:
        """Log summary of session warnings to provide context without spam."""
        if self._legacy_asset_count > 0:
            self.logger.info(
                f"Session summary: {self._legacy_asset_count} assets had time series data "
                f"without parameter information. Consider upgrading to InfluxDBProfile "
                f"or DataTableProfile with field/column names for proper parameter mapping."
            )
