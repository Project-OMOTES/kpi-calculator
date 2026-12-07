"""Unit tests for ESDL cost extraction functionality."""

import unittest
from pathlib import Path
from unittest.mock import MagicMock

# Get the absolute path to the test directory
TEST_DIR = Path(__file__).parent
DATA_DIR = TEST_DIR / "data"

from esdl import esdl  # noqa: E402
from esdl.esdl_handler import EnergySystemHandler  # noqa: E402

from kpicalculator.adapters.esdl_adapter import EsdlAdapter  # noqa: E402


class TestEsdlCostExtraction(unittest.TestCase):
    """Test ESDL cost extraction from costInformation elements."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        self.adapter = EsdlAdapter()
        # Load test ESDL file
        esdl_file = DATA_DIR / "Unit_test_ESDL.esdl"
        esh = EnergySystemHandler()
        self.es = esh.load_file(str(esdl_file))

    def test_consumer_with_eur_costs(self) -> None:
        """
        Test cost extraction from GenericConsumer with EUR units.

        This test verifies extraction of installation and investment costs.
        """
        # Find the GenericConsumer asset (name contains 'a524')
        consumer = None
        for element in self.es.eAllContents():
            if isinstance(element, esdl.GenericConsumer) and "a524" in element.name:
                consumer = element
                break

        self.assertIsNotNone(consumer, "GenericConsumer not found in test ESDL")

        # Extract costs
        costs = self.adapter._extract_costs_from_esdl(consumer)

        # Verify extracted costs
        self.assertIn("installation_cost", costs)
        self.assertAlmostEqual(costs["installation_cost"], 100.0, places=2)

        self.assertIn("investment_cost", costs)
        self.assertAlmostEqual(costs["investment_cost"], 1000.0, places=2)

        # Verify unit strings are stored
        self.assertIn("installation_cost_unit", costs)
        self.assertEqual(costs["installation_cost_unit"], "EUR")

        self.assertIn("investment_cost_unit", costs)
        self.assertEqual(costs["investment_cost_unit"], "EUR")

    def test_gas_heater_with_kwh_units(self) -> None:
        """Test cost extraction from GasHeater with EUR/kWh units."""
        # Find the GasHeater asset (name contains '743b')
        gas_heater = None
        for element in self.es.eAllContents():
            if isinstance(element, esdl.GasHeater) and "743b" in element.name:
                gas_heater = element
                break

        self.assertIsNotNone(gas_heater, "GasHeater not found in test ESDL")

        # Extract costs
        costs = self.adapter._extract_costs_from_esdl(gas_heater)

        # Verify EUR/kWh unit costs (stored as-is for later application to time series)
        self.assertIn("variable_operational_cost", costs)
        self.assertAlmostEqual(costs["variable_operational_cost"], 0.1, places=2)

        self.assertIn("variable_maintenance_cost", costs)
        self.assertAlmostEqual(costs["variable_maintenance_cost"], 0.2, places=2)

        # Verify unit strings
        self.assertIn("variable_operational_cost_unit", costs)
        # Unit should be EUR/kWh (simplified from EUR/WATTHOUR with KILO multiplier)
        self.assertEqual(costs["variable_operational_cost_unit"], "EUR/kWh")

    def test_pipe_with_length_units(self) -> None:
        """Test cost extraction from Pipe with EUR/m and EUR/km units."""
        # Find the Pipe asset (name contains 'a259')
        pipe = None
        for element in self.es.eAllContents():
            if isinstance(element, esdl.Pipe) and "a259" in element.name:
                pipe = element
                break

        self.assertIsNotNone(pipe, "Pipe not found in test ESDL")
        self.assertEqual(pipe.length, 1000.0, "Pipe length should be 1000m")

        # Extract costs
        costs = self.adapter._extract_costs_from_esdl(pipe)

        # Verify EUR/m cost (100 EUR/m * 1000m = 100000 EUR)
        self.assertIn("investment_cost", costs)
        self.assertAlmostEqual(costs["investment_cost"], 100000.0, places=2)

        # Verify EUR/km cost (0.1 EUR/km * 1 km = 0.1 EUR)
        self.assertIn("installation_cost", costs)
        self.assertAlmostEqual(costs["installation_cost"], 0.1, places=6)

    def test_geothermal_with_power_units(self) -> None:
        """Test cost extraction from GeothermalSource with EUR/MW units."""
        # Find the GeothermalSource asset (name contains 'b230')
        geothermal = None
        for element in self.es.eAllContents():
            if isinstance(element, esdl.GeothermalSource) and "b230" in element.name:
                geothermal = element
                break

        self.assertIsNotNone(geothermal, "GeothermalSource not found in test ESDL")
        self.assertEqual(geothermal.power, 30.0, "GeothermalSource power should be 30W")

        # Extract costs
        costs = self.adapter._extract_costs_from_esdl(geothermal)

        # Verify EUR/MW cost (power is 30W = 0.00003 MW)
        # investment: 1000 EUR/MW * 0.00003 MW = 0.03 EUR
        self.assertIn("investment_cost", costs)
        self.assertAlmostEqual(costs["investment_cost"], 0.03, places=4)

        # installation: 20 EUR/MW * 0.00003 MW = 0.0006 EUR
        self.assertIn("installation_cost", costs)
        self.assertAlmostEqual(costs["installation_cost"], 0.0006, places=6)

    def test_producer_with_annual_costs(self) -> None:
        """Test cost extraction from GenericProducer with EUR/yr (annual) units."""
        # Find the GenericProducer asset (name contains 'b986')
        producer = None
        for element in self.es.eAllContents():
            if isinstance(element, esdl.GenericProducer) and "b986" in element.name:
                producer = element
                break

        self.assertIsNotNone(producer, "GenericProducer not found in test ESDL")

        # Extract costs
        costs = self.adapter._extract_costs_from_esdl(producer)

        # Verify EUR/yr cost (stored as-is as annual cost)
        self.assertIn("fixed_maintenance_cost", costs)
        self.assertAlmostEqual(costs["fixed_maintenance_cost"], 300.0, places=2)

        # Verify unit string
        self.assertIn("fixed_maintenance_cost_unit", costs)
        self.assertEqual(costs["fixed_maintenance_cost_unit"], "EUR/yr")

    def test_producer_with_mwh_units(self) -> None:
        """Test cost extraction from GenericProducer with EUR/MWh units."""
        # Find the GenericProducer asset (name contains 'b986')
        producer = None
        for element in self.es.eAllContents():
            if isinstance(element, esdl.GenericProducer) and "b986" in element.name:
                producer = element
                break

        self.assertIsNotNone(producer, "GenericProducer not found in test ESDL")

        # Extract costs
        costs = self.adapter._extract_costs_from_esdl(producer)

        # Verify EUR/MWh cost (stored as-is for later application to time series)
        self.assertIn("variable_maintenance_cost", costs)
        self.assertAlmostEqual(costs["variable_maintenance_cost"], 3.0, places=2)

        # Verify unit string is EUR/MWh (simplified from EUR/WATTHOUR with MEGA multiplier)
        self.assertIn("variable_maintenance_cost_unit", costs)
        self.assertEqual(costs["variable_maintenance_cost_unit"], "EUR/MWh")

    def test_no_cost_info_returns_empty_dict(self) -> None:
        """Test that extraction returns empty dict when asset has no costInformation."""
        # Create a mock asset without costInformation
        mock_asset = MagicMock(spec=esdl.Asset)
        mock_asset.costInformation = None

        costs = self.adapter._extract_costs_from_esdl(mock_asset)

        self.assertEqual(costs, {})


class TestDiscountRateExtraction(unittest.TestCase):
    """Test the per-asset discount rate on real pyESDL objects."""

    def setUp(self) -> None:
        self.adapter = EsdlAdapter()

    @staticmethod
    def _asset_with_rate(
        value: float, unit: esdl.UnitEnum | None = esdl.UnitEnum.PERCENT
    ) -> esdl.GenericProducer:
        rate = esdl.SingleValue(value=value)
        if unit is not None:
            rate.profileQuantityAndUnit = esdl.QuantityAndUnitType(
                physicalQuantity=esdl.PhysicalQuantityEnum.COST, unit=unit
            )
        return esdl.GenericProducer(
            name="producer", costInformation=esdl.CostInformation(discountRate=rate)
        )

    def test_percent_single_value_is_read(self) -> None:
        costs = self.adapter._extract_costs_from_esdl(self._asset_with_rate(5.0))
        self.assertEqual(costs["discount_rate"], 5.0)

    def test_single_value_without_unit_is_read_as_percent(self) -> None:
        costs = self.adapter._extract_costs_from_esdl(self._asset_with_rate(5.0, unit=None))
        self.assertEqual(costs["discount_rate"], 5.0)

    def test_other_unit_is_skipped_with_warning(self) -> None:
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(
                self._asset_with_rate(5.0, esdl.UnitEnum.EURO)
            )
        self.assertNotIn("discount_rate", costs)
        self.assertIn("only an annual percentage", logs.output[0])

    def _asset_with_percent_fields(self, **fields: object) -> esdl.GenericProducer:
        asset = self._asset_with_rate(5.0)
        for name, value in fields.items():
            setattr(asset.costInformation.discountRate.profileQuantityAndUnit, name, value)
        return asset

    def test_percent_per_year_is_read(self) -> None:
        asset = self._asset_with_percent_fields(perTimeUnit=esdl.TimeUnitEnum.YEAR)
        self.assertEqual(self.adapter._extract_costs_from_esdl(asset)["discount_rate"], 5.0)

    def test_non_annual_or_scaled_percent_is_skipped_with_warning(self) -> None:
        cases = {
            "perTimeUnit=MONTH": {"perTimeUnit": esdl.TimeUnitEnum.MONTH},
            "perUnit=WATT": {"perUnit": esdl.UnitEnum.WATT},
            "multiplier=KILO": {"multiplier": esdl.MultiplierEnum.KILO},
            "perMultiplier=MEGA": {"perMultiplier": esdl.MultiplierEnum.MEGA},
        }
        for expected, fields in cases.items():
            with self.subTest(expected), self.assertLogs(self.adapter.logger, "WARNING") as logs:
                costs = self.adapter._extract_costs_from_esdl(
                    self._asset_with_percent_fields(**fields)
                )
                self.assertNotIn("discount_rate", costs)
                self.assertIn(expected, logs.output[0])

    def test_unit_reference_to_monthly_percent_is_skipped_with_warning(self) -> None:
        asset = self._asset_with_rate(5.0, unit=None)
        unit = esdl.QuantityAndUnitType(
            unit=esdl.UnitEnum.PERCENT, perTimeUnit=esdl.TimeUnitEnum.MONTH
        )
        asset.costInformation.discountRate.profileQuantityAndUnit = esdl.QuantityAndUnitReference(
            reference=unit
        )
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(asset)
        self.assertNotIn("discount_rate", costs)
        self.assertIn("perTimeUnit=MONTH", logs.output[0])

    def test_rate_outside_percent_range_is_skipped_with_warning(self) -> None:
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(self._asset_with_rate(150.0))
        self.assertNotIn("discount_rate", costs)
        self.assertIn("outside [0, 100]", logs.output[0])

    def test_nan_rate_is_skipped_with_warning(self) -> None:
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(self._asset_with_rate(float("nan")))
        self.assertNotIn("discount_rate", costs)
        self.assertIn("outside [0, 100]", logs.output[0])

    def test_ratio_like_rate_is_kept_with_warning(self) -> None:
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(self._asset_with_rate(0.05))
        self.assertEqual(costs["discount_rate"], 0.05)
        self.assertIn("looks like a ratio", logs.output[0])

    def test_unit_reference_is_followed(self) -> None:
        asset = self._asset_with_rate(5.0, unit=None)
        unit = esdl.QuantityAndUnitType(unit=esdl.UnitEnum.EURO)
        asset.costInformation.discountRate.profileQuantityAndUnit = esdl.QuantityAndUnitReference(
            reference=unit
        )
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(asset)
        self.assertNotIn("discount_rate", costs)
        self.assertIn("only an annual percentage", logs.output[0])

    def test_unit_reference_to_percent_is_read(self) -> None:
        asset = self._asset_with_rate(5.0, unit=None)
        unit = esdl.QuantityAndUnitType(unit=esdl.UnitEnum.PERCENT)
        asset.costInformation.discountRate.profileQuantityAndUnit = esdl.QuantityAndUnitReference(
            reference=unit
        )
        self.assertEqual(self.adapter._extract_costs_from_esdl(asset)["discount_rate"], 5.0)

    def test_profile_that_is_not_a_single_value_is_skipped_with_warning(self) -> None:
        asset = esdl.GenericProducer(
            name="producer",
            costInformation=esdl.CostInformation(discountRate=esdl.InfluxDBProfile()),
        )
        with self.assertLogs(self.adapter.logger, level="WARNING") as logs:
            costs = self.adapter._extract_costs_from_esdl(asset)
        self.assertNotIn("discount_rate", costs)
        self.assertIn("SingleValue only", logs.output[0])

    def test_missing_discount_rate_is_not_set(self) -> None:
        asset = esdl.GenericProducer(name="producer", costInformation=esdl.CostInformation())
        self.assertNotIn("discount_rate", self.adapter._extract_costs_from_esdl(asset))


if __name__ == "__main__":
    unittest.main()
