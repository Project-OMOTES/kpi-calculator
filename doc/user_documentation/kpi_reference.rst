Input Reference
===============

This page collects technical reference information for users providing data to the KPI Calculator. For explanations of what each KPI means and how to interpret results, see :doc:`kpi_guide`. For usage instructions, see :doc:`../getting_started`.

Time Series Keys
----------------

The calculators search for time series data on each asset using specific key names. The first matching key is used; if none match, the asset contributes zero to that metric.

**Energy calculator:**

.. list-table::
   :header-rows: 1
   :widths: 25 25 50

   * - Metric
     - Asset types
     - Keys searched (in order)
   * - Consumption
     - Consumer
     - ``ThermalConsumption``, ``Consumption``, ``Energy``,
       ``heat_power_primary`` *(simulator-core: primary side of heat pump / heat exchanger)*,
       ``heat_demand`` *(simulator-core: delivered heat on consumers)*
   * - Production
     - Producer, Geothermal, gas heater, electric boiler, air-to-water heat pump
       (``HeatPump`` with exactly one ``OutPort``)
     - ``ThermalProduction``, ``Production``, ``heat_supplied``, ``Energy``,
       ``heat_power_secondary`` *(simulator-core: secondary side of heat pump / heat exchanger)*
   * - Demand
     - Consumer
     - ``ThermalDemand``, ``Demand``, ``heat_demand`` (falls back to consumption keys)

**Emission calculator:**

.. list-table::
   :header-rows: 1
   :widths: 25 25 50

   * - Asset type
     - Keys searched (in order)
     - Notes
   * - Producer, Geothermal
     - ``ThermalProduction``, ``Production``, ``heat_supplied``, ``Energy``,
       ``heat_power_secondary``
     - Same keys as energy production
   * - Consumer
     - ``ThermalConsumption``, ``Consumption``, ``Energy``,
       ``heat_power_primary``
     - Energy consumption keys without ``heat_demand``: a consumer with only
       ``heat_demand`` adds no CO2
   * - Conversion
     - ``ElectricalConsumption``, ``electricity_consumption``, ``ThermalProduction``
     - Applies to all conversion assets, including those that count as
       production. ``electricity_consumption`` is the field name that simulator-core
       0.9.1 writes for electric boilers (seen in a simulation run) and, according to
       its source code, for heat pumps (not run).

Time series values for these keys are in Watts (power); ``gas_consumption``, used only for gas costs, is in normal m3/s. The calculator integrates over the time step to get energy in Joules and annualizes based on the series duration. If no matching key is found, the asset contributes zero to that metric (logged at DEBUG level for energy and emissions; variable costs log a WARNING, see below). If the time series has a non-positive duration (``time_step × number_of_values ≤ 0``), the asset is skipped with a WARNING log.

KPI elements whose computed value is zero — because no matching time series or cost attributes
were found — are **omitted entirely** from the ESDL output rather than written as zero-value
elements. This is consistent with mesido's behavior and avoids pyESDL's serialization quirk
where ``float(0.0)`` is emitted as a ``<stringItem>`` with no ``value`` attribute.

**Cost calculator:** Variable operational and maintenance prices are applied to a quantity
that depends on the asset:

.. list-table::
   :header-rows: 1
   :widths: 30 18 17 35

   * - Asset
     - Priced quantity
     - Price per
     - Keys searched (in order)
   * - Producer, Geothermal, CHP
     - Supplied heat
     - Wh (any prefix)
     - Same keys as energy production
   * - Electric boiler, ``HeatPump`` (with any ports)
     - Electricity used
     - Wh (any prefix)
     - ``ElectricalConsumption``, ``electricity_consumption``
   * - Gas heater
     - Gas volume used
     - m3
     - ``gas_consumption``
   * - Consumer, storage, pipe, pump, other transport, other conversion (such as an electrolyzer
       or a ``HybridHeatPump``)
     - None
     - Not supported
     - None

A non-zero price results in a cost of 0.0 and a WARNING when the asset has no priced quantity
(a per-kWh or per-MWh price on a consumer adds no cost), the price unit does not fit it (such as
a price per MWh on a gas heater), none of the listed keys is present, or the series has a
non-positive duration. No other time series is used as a substitute. This applies, for example,
to an electric boiler or air-to-water heat pump with only ``ThermalProduction``, to a gas heater
without ``gas_consumption``, and to series stored under unrecognised names (for example a
database field or XML ``parameterId`` that is not a recognised key). CHP is priced on supplied
heat but does not count as production. Electricity use is not derived from supplied heat and
COP. For geothermal assets with COP > 0, the cost is divided by the COP. Flat amounts need no
time series and apply to every asset.

**Gas volume:** ``gas_consumption`` is in normal m3/s with the heater efficiency already
applied, and no efficiency is applied again. In a simulator-core 0.9.1 run of a gas heater it
equals supplied heat / 31.68 MJ per normal m3 / efficiency. Series that you supply yourself
(DataFrame or XML) are assumed to be in the same unit. In one gas boiler case run in MESIDO
0.1.23 (``sourcesink_with_gasboiler.esdl``, 44 h), MESIDO priced 8.1% less gas than this
formula gives for the same heat. In that version, ``get_energy_content`` takes its density at
20 C and 1.0e5 Pa, while the normal density uses 0 C and 101325 Pa. In a run of the same case
with only that call patched in memory, MESIDO's gas volume was exactly the one this formula
gives.

Asset Categories
----------------

Cost KPIs (CAPEX, OPEX) are broken down by category. Each ESDL asset type maps to one category:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Category
     - Asset types
   * - Production
     - Producer, Geothermal
   * - Consumption
     - Consumer
   * - Storage
     - Storage
   * - Transport
     - Transport, Pipe, Pump
   * - Conversion
     - Conversion

The **All** category is the sum across all asset types.

Cost Units
----------

Costs come from the ESDL ``costInformation`` element. The unit is given by the
``profileQuantityAndUnit`` of each cost, directly or through a reference to one. A cost without
it is a flat amount in EUR.

- **Currency:** ``EURO`` with any prefix (for example kEUR). An unset unit is read as euros.
- **Time unit:** none or per year. Other time units, such as per month, are not supported.
- **Percentage:** read as a percentage of CAPEX. The calculator accepts it for fixed costs only.
- **Flat amounts** (no ``perUnit``): used as they are. A ``perMultiplier`` without a
  ``perUnit`` is ignored with a WARNING: 1,000,000 EUR with ``MEGA`` stays 1,000,000 EUR.

**Investment, installation and fixed operational and maintenance costs:**

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Per
     - Multiplied by
   * - m (any prefix)
     - length of a pipe or electricity cable
   * - W (any prefix)
     - asset power (0 for a ``HybridHeatPump`` or ``ProductionPlant``, which have no power
       field); ``maxDischargeRate`` for an ATES (no fallback when it is missing) and
       ``capacity`` for a heat exchanger
   * - m3
     - volume of a storage asset (0 for a ``Battery``, which has no volume field)

A size of 0 or less means the cost is not applied, and so is any other per-unit. The sized
amount is not multiplied by ``aggregationCount``. A per-year investment or installation cost is
not supported by the calculator. A per-year fixed cost is a yearly amount.

**Variable operational and variable maintenance costs:** prices per Wh (any prefix) or per m3,
without a time unit, applied to the quantities listed under `Time Series Keys`_; or flat
amounts. A flat variable amount in EUR and one in EUR/yr are both charged every year. Any other
unit, such as per J or per W, is not supported.

**Combined fields:** ``fixedOperationalAndMaintenanceCosts`` and
``variableOperationalAndMaintenanceCosts`` are not added to any cost. A non-zero value is logged
as a WARNING; use the separate operational and maintenance fields.

An unsupported cost counts as 0.0 and is logged as a WARNING with the asset name. When the
ESDL adapter rejects a unit, its warning gives the reason; when the cost calculator rejects a
unit, its warning gives the unit string. Check the log output when cost KPIs seem unexpectedly
low.

**Differences from MESIDO 0.1.23:** the unit rules follow MESIDO where another reading would
give a wrong result. The calculator keeps its own result in the cases below. Each point says
whether the statement about MESIDO comes from a run or from reading its source.

- Flat yearly variable amounts (read from source).
- Variable maintenance costs (read from source).
- Percentage fixed costs (read from source).
- ``GenericConsumer`` costs, and heating demand fixed operational and flat variable
  operational costs. In a run, MESIDO's own cost validator processed ``HeatingDemand``
  investment, installation and fixed maintenance costs. It did not process ``HeatingDemand``
  fixed operational or variable operational costs, or any ``GenericConsumer`` cost.
- Pipe installation costs (read from source).
- ``ElectricityCable`` costs per metre. MESIDO skips cable costs in its default validation mode
  (read from source).
- Investment, installation and fixed costs per m3 of storage, which are sized by volume. MESIDO
  uses the storage energy capacity (read from source).
- Flat investment amounts, which are not multiplied by a size. In a run, MESIDO multiplied a
  flat 1,000,000 EUR investment on a 4 MW producer by its power in W.
- Flat fixed amounts, which stay flat. MESIDO divides them by the asset's size and multiplies by
  the sized capacity (read from source). In a run where both were 4 MW, it returned the same
  amount.
- Installation costs per watt, which are sized by power. In a run, MESIDO did not multiply an
  installation cost per MW by the power.
- Installation costs per time unit, which are not supported here (read from source).
- A ``perMultiplier`` without a ``perUnit``, which is ignored here. In a run, MESIDO turned a
  flat 1,000,000 EUR installation cost with ``perMultiplier`` ``MEGA`` into 1 EUR.
- Air-to-water heat pumps, which are priced on electricity (read from source).
- The geothermal COP rule (read from source).
- ATES variable costs: variable prices per unit of energy are not applied to an ATES, while
  flat variable amounts are applied (read from source).
- Gas volume, as described under `Time Series Keys`_ (runs).

**Geothermal COP adjustment:** For geothermal assets with a COP (Coefficient of Performance) greater than zero, variable operational and maintenance costs priced per unit of energy are applied to ``energy / COP`` rather than ``energy`` directly. This reflects that geothermal plants deliver more heat than they consume as input energy.
