"""Tests for ESDL cost unit conversion and the cost sizes the ESDL adapter supplies."""

from __future__ import annotations

import unittest

import pandas as pd
from esdl import esdl

from kpicalculator.adapters.common_model import AssetType, CostBasis
from kpicalculator.adapters.esdl_adapter import EsdlAdapter
from kpicalculator.adapters.esdl_cost_units import MULTIPLIER_FACTORS, CostKind, convert_cost
from kpicalculator.calculators.financial_calculator import FinancialCalculator

_ADAPTER_LOGGER = "kpicalculator.adapters.esdl_adapter"


def _spec(
    unit: str = "EURO",
    multiplier: str = "NONE",
    per_unit: str = "NONE",
    per_multiplier: str = "NONE",
    per_time: str = "NONE",
) -> esdl.QuantityAndUnitType:
    return esdl.QuantityAndUnitType(
        unit=getattr(esdl.UnitEnum, unit),
        multiplier=getattr(esdl.MultiplierEnum, multiplier),
        perUnit=getattr(esdl.UnitEnum, per_unit),
        perMultiplier=getattr(esdl.MultiplierEnum, per_multiplier),
        perTimeUnit=getattr(esdl.TimeUnitEnum, per_time),
    )


def _cost(value: float, spec: esdl.AbstractQuantityAndUnit | None) -> esdl.SingleValue:
    return esdl.SingleValue(value=value, profileQuantityAndUnit=spec)


class TestConvertCost(unittest.TestCase):
    """convert_cost() on real pyESDL unit objects."""

    def test_supported_units(self) -> None:
        inv, var, fixed = CostKind.INVESTMENT, CostKind.VARIABLE, CostKind.FIXED
        referenced = esdl.QuantityAndUnitReference(
            reference=_spec(multiplier="KILO", per_unit="WATTHOUR", per_multiplier="MEGA")
        )
        # label, value, unit spec, kind, sizes, expected value, expected unit
        # Rows that do not fit on one line break after the kind, with sizes and results below.
        # fmt: off
        cases = [
            ("no unit spec", 100.0, None, var, {}, 100.0, "EUR"),
            ("unset unit", 100.0, _spec(unit="NONE"), inv, {}, 100.0, "EUR"),
            ("percent", 2.0, _spec("PERCENT", "KILO"), fixed, {}, 2.0, "% OF CAPEX"),
            ("kEUR investment", 500.0, _spec(multiplier="KILO"), inv, {}, 500_000.0, "EUR"),
            ("per km", 0.1, _spec(per_unit="METRE", per_multiplier="KILO"), inv,
             {"length": 2_000.0}, 0.2, "EUR"),
            ("kEUR per MW", 2.0,
             _spec(multiplier="KILO", per_unit="WATT", per_multiplier="MEGA"), inv,
             {"power": 4e6}, 8_000.0, "EUR"),
            ("per MW per year", 1_000.0,
             _spec(per_unit="WATT", per_multiplier="MEGA", per_time="YEAR"), fixed,
             {"power": 4e6}, 4_000.0, "EUR/yr"),
            ("per kWh", 0.1, _spec(per_unit="WATTHOUR", per_multiplier="KILO"), var,
             {}, 0.1, "EUR/kWh"),
            ("per MWh", 50.0, _spec(per_unit="WATTHOUR", per_multiplier="MEGA"), var,
             {}, 50.0, "EUR/MWh"),
            ("per GWh", 50_000.0, _spec(per_unit="WATTHOUR", per_multiplier="GIGA"), var,
             {}, 50.0, "EUR/MWh"),
            ("per Wh", 0.00005, _spec(per_unit="WATTHOUR"), var, {}, 50.0, "EUR/MWh"),
            ("referenced kEUR per MWh", 0.05, referenced, var, {}, 50.0, "EUR/MWh"),
            ("kEUR per kWh", 0.5,
             _spec(multiplier="KILO", per_unit="WATTHOUR", per_multiplier="KILO"), var,
             {}, 500_000.0, "EUR/MWh"),
            ("kEUR gas per m3", 0.0005, _spec(multiplier="KILO", per_unit="CUBIC_METRE"), var,
             {}, 0.5, "EUR/Nm3"),
        ]
        # fmt: on

        for label, value, spec, kind, sizes, expected_value, expected_unit in cases:
            with self.subTest(label):
                result = convert_cost(
                    value, spec, kind, **{"length": 0.0, "power": 0.0, "volume": 0.0, **sizes}
                )

                self.assertAlmostEqual(result.value, expected_value, places=9)
                self.assertEqual(result.unit, expected_unit)
                self.assertIsNone(result.rejection)
                self.assertIsNone(result.ignored_per_multiplier)

    def test_per_multiplier_without_per_unit_is_ignored(self) -> None:
        """The euro prefix still applies exactly once."""
        fixed, var = CostKind.FIXED, CostKind.VARIABLE
        # label, value, spec, kind, expected value, expected unit
        # fmt: off
        cases = [
            ("flat per year", 1e6, _spec(per_multiplier="MEGA", per_time="YEAR"), fixed,
             1e6, "EUR/yr"),
            ("kEUR flat variable", 7.0, _spec(multiplier="KILO", per_multiplier="MEGA"), var,
             7_000.0, "EUR"),
            ("percent", 2.0, _spec("PERCENT", per_multiplier="MEGA"), fixed, 2.0, "% OF CAPEX"),
        ]
        # fmt: on

        for label, value, spec, kind, expected_value, expected_unit in cases:
            with self.subTest(label):
                result = convert_cost(value, spec, kind, length=0.0, power=4e6, volume=0.0)

                self.assertEqual(
                    (result.value, result.unit, result.ignored_per_multiplier),
                    (expected_value, expected_unit, "MEGA"),
                )

    def test_rejected_units(self) -> None:
        """A rejected cost is 0.0 with a unit naming the reason, also when sized."""
        inv_only, var_only, fixed_only = (
            (CostKind.INVESTMENT,),
            (CostKind.VARIABLE,),
            (CostKind.FIXED,),
        )
        month = "per time unit MONTH is not supported"
        # Sizes that would allow sizing, so these cases are rejected for their unit alone
        sizes = {"length": 10.0, "power": 10.0, "volume": 10.0}
        no_sizes = {"length": 0.0, "power": 0.0, "volume": 0.0}
        # label, spec, kinds, expected reason
        # fmt: off
        cases = [
            ("unresolved reference", esdl.QuantityAndUnitReference(), inv_only,
             "the unit reference is missing"),
            ("dollar", _spec("DOLLAR"), inv_only, "unit DOLLAR is not supported"),
            ("per month", _spec(per_time="MONTH"), tuple(CostKind), month),
            ("percent per month", _spec("PERCENT", per_time="MONTH"), fixed_only, month),
            ("variable per J", _spec(per_unit="JOULE"), var_only,
             "variable cost per JOULE is not supported"),
            ("variable per W", _spec(per_unit="WATT", per_multiplier="MEGA"), var_only,
             "variable cost per WATT is not supported"),
            ("variable per Wh per year", _spec(per_unit="WATTHOUR", per_time="YEAR"), var_only,
             "variable cost per WATTHOUR per YEAR is not supported"),
            ("variable per m3 per year", _spec(per_unit="CUBIC_METRE", per_time="YEAR"), var_only,
             "variable cost per CUBIC_METRE per YEAR is not supported"),
            ("investment per Wh", _spec(per_unit="WATTHOUR"), inv_only,
             "investment cost per WATTHOUR is not supported"),
        ]
        # fmt: on
        sized_cases = [
            (
                f"no {size}",
                _spec(per_unit=per_unit),
                (kind,),
                f"a cost per {per_unit} needs a {size} above 0, got 0.0",
                no_sizes,
            )
            for per_unit, size, kind in (
                ("METRE", "length", CostKind.INVESTMENT),
                ("WATT", "power", CostKind.INSTALLATION),
                ("CUBIC_METRE", "volume", CostKind.FIXED),
            )
        ]

        all_cases = [(*case, sizes) for case in cases] + sized_cases
        for label, spec, kinds, reason, available in all_cases:
            for kind in kinds:
                with self.subTest(label, kind=kind):
                    result = convert_cost(5.0, spec, kind, **available)

                    self.assertEqual(
                        (result.value, result.unit, result.rejection),
                        (0.0, f"rejected ESDL unit ({reason})", reason),
                    )

    def test_every_esdl_multiplier_has_its_factor(self) -> None:
        exponents = {
            "NONE": 0,
            "ATTO": -18,
            "FEMTO": -15,
            "PICO": -12,
            "NANO": -9,
            "MICRO": -6,
            "MILLI": -3,
            "CENTI": -2,
            "DECI": -1,
            "DEKA": 1,
            "HECTO": 2,
            "KILO": 3,
            "MEGA": 6,
            "GIGA": 9,
            "TERA": 12,
            "TERRA": 12,
            "PETA": 15,
            "EXA": 18,
        }

        self.assertEqual(set(exponents), {item.name for item in esdl.MultiplierEnum.eLiterals})
        self.assertEqual(
            dict(MULTIPLIER_FACTORS),
            {name: float(f"1e{exponent}") for name, exponent in exponents.items()},
        )


class TestAdapterCostSizesAndWarnings(unittest.TestCase):
    """Cost sizes and cost warnings of the ESDL adapter."""

    def setUp(self) -> None:
        self.adapter = EsdlAdapter()

    def test_cost_size_per_asset_type(self) -> None:
        """Cost sizing does not change the loaded power or length."""
        per_mw = _spec(per_unit="WATT", per_multiplier="MEGA")
        investment = ("investmentCosts", "investment_cost")
        fixed = ("fixedOperationalCosts", "fixed_operational_cost")
        # label, asset, cost fields, price, unit spec, expected cost
        cases = [
            (
                "ATES uses its discharge rate",
                esdl.ATES(maxChargeRate=6e6, maxDischargeRate=4.01e6, capacity=1e13),
                investment,
                233_359.0,
                per_mw,
                935_769.59,
            ),
            (
                "ATES fixed cost size",
                esdl.ATES(maxChargeRate=6e6, maxDischargeRate=4.01e6),
                fixed,
                12_500.0,
                per_mw,
                50_125.0,
            ),
            (
                "ATES fixed maintenance cost size",
                esdl.ATES(maxChargeRate=6e6, maxDischargeRate=4.01e6),
                ("fixedMaintenanceCosts", "fixed_maintenance_cost"),
                12_500.0,
                per_mw,
                50_125.0,
            ),
            (
                "heat exchanger uses its capacity",
                esdl.HeatExchange(capacity=10e6),
                investment,
                1_000.0,
                per_mw,
                10_000.0,
            ),
            (
                "electricity cable uses its length",
                esdl.ElectricityCable(length=237.2),
                investment,
                0.5,
                _spec(per_unit="METRE"),
                118.6,
            ),
            (
                "storage per m3 uses its volume",
                esdl.HeatStorage(volume=50.0),
                investment,
                100.0,
                _spec(per_unit="CUBIC_METRE"),
                5_000.0,
            ),
        ]

        for label, element, (esdl_field, asset_field), price, spec, expected_cost in cases:
            with self.subTest(label):
                element.id = element.name = "asset"
                element.costInformation = esdl.CostInformation(**{esdl_field: _cost(price, spec)})

                asset = self.adapter._create_asset_from_esdl(element, {})

                self.assertAlmostEqual(getattr(asset, asset_field), expected_cost, places=6)
                self.assertEqual(getattr(asset, f"{asset_field}_unit"), "EUR")
                self.assertEqual((asset.power, asset.length), (0.0, 0.0))

    def test_ates_without_discharge_rate_is_rejected_without_fallback(self) -> None:
        # Arrange
        ates = esdl.ATES(id="a", name="ates", maxChargeRate=6e6, capacity=1e13)
        ates.costInformation = esdl.CostInformation(
            investmentCosts=_cost(233_359.0, _spec(per_unit="WATT", per_multiplier="MEGA"))
        )

        # Act
        with self.assertLogs(_ADAPTER_LOGGER, level="WARNING") as cm:
            costs = self.adapter._extract_costs_from_esdl(ates)

        # Assert
        reason = "a cost per WATT needs a power above 0, got 0.0"
        self.assertEqual(costs, {})
        self.assertEqual(
            [record.getMessage() for record in cm.records],
            [f"Cost in investmentCosts of asset 'ates' ignored: {reason}."],
        )

    def test_ignored_per_multiplier_is_logged_once(self) -> None:
        # Arrange
        producer = esdl.GenericProducer(id="p", name="Producer_2", power=4e6)
        producer.costInformation = esdl.CostInformation(
            installationCosts=_cost(1e6, _spec(per_multiplier="MEGA"))
        )

        # Act
        with self.assertLogs(_ADAPTER_LOGGER, level="WARNING") as cm:
            costs = self.adapter._extract_costs_from_esdl(producer)

        # Assert
        self.assertEqual(costs, {"installation_cost": 1e6, "installation_cost_unit": "EUR"})
        self.assertEqual(
            [record.getMessage() for record in cm.records],
            [
                "Cost in installationCosts of asset 'Producer_2' has perMultiplier MEGA "
                "without a perUnit. The perMultiplier is ignored."
            ],
        )

    def test_combined_cost_fields_are_warned_about_and_not_added(self) -> None:
        # Arrange
        producer = esdl.GenericProducer(id="p", name="producer")
        producer.costInformation = esdl.CostInformation(
            fixedOperationalAndMaintenanceCosts=_cost(100.0, _spec(per_time="YEAR")),
            variableOperationalAndMaintenanceCosts=_cost(
                50.0, _spec(per_unit="WATTHOUR", per_multiplier="MEGA")
            ),
        )

        # Act
        with self.assertLogs(_ADAPTER_LOGGER, level="WARNING") as cm:
            costs = self.adapter._extract_costs_from_esdl(producer)

        # Assert
        self.assertEqual(costs, {})
        self.assertEqual(
            [record.getMessage() for record in cm.records],
            [
                f"Cost in {field} of asset 'producer' is not included. Only the separate "
                "operational and maintenance cost fields are added."
                for field in (
                    "fixedOperationalAndMaintenanceCosts",
                    "variableOperationalAndMaintenanceCosts",
                )
            ],
        )

    def test_zero_costs_are_silent(self) -> None:
        # Arrange
        producer = esdl.GenericProducer(id="p", name="producer")
        producer.costInformation = esdl.CostInformation(
            investmentCosts=_cost(0.0, _spec("DOLLAR")),
            fixedOperationalAndMaintenanceCosts=_cost(0.0, _spec()),
        )

        # Act
        with self.assertNoLogs(_ADAPTER_LOGGER, level="WARNING"):
            costs = self.adapter._extract_costs_from_esdl(producer)

        # Assert
        self.assertEqual(costs, {})

    def test_rejected_costs_add_nothing_to_npv(self) -> None:
        """An asset whose costs are all rejected is loaded and has an NPV of 0."""
        # Arrange
        producer = esdl.GenericProducer(id="p", name="producer")
        producer.costInformation = esdl.CostInformation(
            investmentCosts=_cost(500.0, _spec("DOLLAR")),
            installationCosts=_cost(500.0, _spec(per_time="MONTH")),
            fixedOperationalCosts=_cost(500.0, _spec(per_time="HOUR")),
        )
        es = esdl.EnergySystem(id="es", name="rejected")
        es.instance.append(esdl.Instance(id="i", area=esdl.Area(id="area")))
        es.instance[0].area.asset.append(producer)

        # Act
        system = self.adapter.load_from_esdl_object(es)
        npv = FinancialCalculator(system).calculate_npv(30.0)

        # Assert
        self.assertEqual(
            [
                (
                    asset.id,
                    (asset.investment_cost, asset.investment_cost_unit),
                    (asset.installation_cost, asset.installation_cost_unit),
                    (asset.fixed_operational_cost, asset.fixed_operational_cost_unit),
                )
                for asset in system.assets
            ],
            [("p", (0.0, "EUR"), (0.0, "EUR"), (0.0, "EUR/yr"))],
        )
        self.assertEqual(npv, 0.0)


def _esdl_with_asset(asset_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<esdl:EnergySystem xmlns:esdl="http://www.tno.nl/esdl" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" id="es" name="One asset">'
        f'<instance id="instance"><area id="area">{asset_xml}</area></instance>'
        "</esdl:EnergySystem>"
    )


class TestCostsFromEsdlString(unittest.TestCase):
    def test_unknown_unit_value_rejects_the_cost(self) -> None:
        """pyESDL loads an unknown enum value as None instead of failing."""
        for attribute in ("unit", "multiplier", "perUnit", "perMultiplier", "perTimeUnit"):
            with self.subTest(attribute):
                attributes = {"unit": "EURO", "perUnit": "WATT", attribute: "UNKNOWN"}
                unit_xml = " ".join(f'{name}="{value}"' for name, value in attributes.items())
                producer = (
                    '<asset xsi:type="esdl:GenericProducer" id="p" name="p" power="4000000">'
                    '<costInformation id="costs">'
                    '<investmentCosts xsi:type="esdl:SingleValue" id="cost" value="5">'
                    '<profileQuantityAndUnit xsi:type="esdl:QuantityAndUnitType" id="q" '
                    f"{unit_xml}/></investmentCosts></costInformation></asset>"
                )

                with self.assertLogs(_ADAPTER_LOGGER, level="WARNING") as cm:
                    system = EsdlAdapter().load_from_string(_esdl_with_asset(producer))

                asset = system.assets[0]
                self.assertEqual((asset.investment_cost, asset.investment_cost_unit), (0.0, "EUR"))
                self.assertEqual(
                    [
                        record.getMessage()
                        for record in cm.records
                        if record.getMessage().startswith("Cost in")
                    ],
                    [
                        "Cost in investmentCosts of asset 'p' ignored: "
                        f"the value of {attribute} is not a known ESDL value."
                    ],
                )

    def test_unknown_unit_value_skips_the_discount_rate(self) -> None:
        for attribute in ("unit", "multiplier", "perUnit", "perMultiplier", "perTimeUnit"):
            with self.subTest(attribute):
                attributes = {"unit": "PERCENT", attribute: "UNKNOWN"}
                unit_xml = " ".join(f'{name}="{value}"' for name, value in attributes.items())
                producer = (
                    '<asset xsi:type="esdl:GenericProducer" id="p" name="p" power="4000000">'
                    '<costInformation id="costs">'
                    '<discountRate xsi:type="esdl:SingleValue" id="rate" value="5">'
                    '<profileQuantityAndUnit xsi:type="esdl:QuantityAndUnitType" id="q" '
                    f"{unit_xml}/></discountRate></costInformation></asset>"
                )

                with self.assertLogs(_ADAPTER_LOGGER, level="WARNING") as cm:
                    system = EsdlAdapter().load_from_string(_esdl_with_asset(producer))

                self.assertIsNone(system.assets[0].discount_rate)
                self.assertTrue(any(f"{attribute}=unknown" in line for line in cm.output))

    def test_unit_reference_without_target_skips_the_discount_rate(self) -> None:
        producer = (
            '<asset xsi:type="esdl:GenericProducer" id="p" name="p" power="4000000">'
            '<costInformation id="costs">'
            '<discountRate xsi:type="esdl:SingleValue" id="rate" value="5">'
            '<profileQuantityAndUnit xsi:type="esdl:QuantityAndUnitReference"/>'
            "</discountRate></costInformation></asset>"
        )

        with self.assertLogs(_ADAPTER_LOGGER, level="WARNING") as cm:
            system = EsdlAdapter().load_from_string(_esdl_with_asset(producer))

        self.assertIsNone(system.assets[0].discount_rate)
        self.assertTrue(any("unit reference is missing" in line for line in cm.output))

    def test_asset_types_without_a_size_attribute_load(self) -> None:
        """A Battery has no volume and a HybridHeatPump has no power."""
        cases = [
            ("Battery", AssetType.STORAGE),
            ("HybridHeatPump", AssetType.CONVERSION),
        ]

        for esdl_type, asset_type in cases:
            with self.subTest(esdl_type):
                xml = f'<asset xsi:type="esdl:{esdl_type}" id="a" name="asset"/>'

                system = EsdlAdapter().load_from_string(_esdl_with_asset(xml))

                self.assertEqual(
                    [
                        (
                            asset.asset_type,
                            asset.power,
                            asset.volume,
                            asset.conversion_kind,
                            asset.cost_basis,
                        )
                        for asset in system.assets
                    ],
                    [(asset_type, 0.0, 0.0, None, CostBasis.NONE)],
                )

    def test_gas_heater_price_per_m3_is_applied_to_gas_consumption(self) -> None:
        """0.004 normal m3/s for a year is 126 144 m3; efficiency is not applied again."""
        # Arrange
        prices = "".join(
            f'<{field} xsi:type="esdl:SingleValue" id="{field}" value="{value}">'
            '<profileQuantityAndUnit xsi:type="esdl:QuantityAndUnitType" '
            f'id="{field}-unit" unit="EURO" perUnit="CUBIC_METRE"/></{field}>'
            for field, value in (
                ("variableOperationalCosts", 0.5),
                ("variableMaintenanceCosts", 0.25),
            )
        )
        gas_heater = (
            '<asset xsi:type="esdl:GasHeater" id="g" name="gas heater" efficiency="0.9">'
            f'<costInformation id="costs">{prices}</costInformation></asset>'
        )
        index = pd.date_range("2024-01-01", periods=24, freq="h")
        dataframes = {
            "g": pd.DataFrame({"heat_supplied": 100_000.0, "gas_consumption": 0.004}, index=index)
        }

        # Act
        with self.assertNoLogs("kpicalculator", level="WARNING"):
            system = EsdlAdapter().load_from_string(
                _esdl_with_asset(gas_heater), timeseries_dataframes=dataframes
            )
            result = FinancialCalculator(system).get_asset_financial_breakdown(30.0)["g"]

        # Assert
        self.assertAlmostEqual(result["variable_operational_cost"], 63_072.0, places=6)
        self.assertAlmostEqual(result["variable_maintenance_cost"], 31_536.0, places=6)


if __name__ == "__main__":
    unittest.main()
