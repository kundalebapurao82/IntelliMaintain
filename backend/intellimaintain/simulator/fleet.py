"""Demo plant definition: machines, their edge nodes and the initial fault scenarios.

Replace/extend this list (or use the Devices page) when real equipment is instrumented.
"""
from __future__ import annotations

DEMO_FLEET = [
    {
        "machine": dict(id="MTR-101", name="Ring Frame Main Drive Motor", machine_type="induction_motor",
                        location="Spinning Line 1", criticality="A", manufacturer="Kirloskar", model_number="KX-160L",
                        rated_power_kw=15, rated_current_a=28.5, rated_rpm=1460, iso_class="I",
                        temp_warning_c=75, temp_critical_c=90, installed_on="2019-06-14",
                        notes="Drives ring frame RF-12. Bearings 6309-ZZ (DE) / 6209-ZZ (NDE). Grease: lithium complex, 2000 h interval."),
        "device": dict(id="esp32-node-01", description="ESP32 + ADXL345 + DS18B20 + SCT-013 on DE bearing housing"),
        "scenario": dict(fault="bearing_wear", life_hours=900, shape=2.2, health=0.62),
    },
    {
        "machine": dict(id="PMP-201", name="Humidification Plant Pump", machine_type="pump",
                        location="Utilities - H-Plant", criticality="B", manufacturer="Kirloskar Brothers",
                        model_number="KDS-750", rated_power_kw=7.5, rated_current_a=14.8, rated_rpm=2900,
                        iso_class="I", temp_warning_c=70, temp_critical_c=85, installed_on="2021-02-02",
                        notes="Centrifugal pump feeding spinning hall humidification. Mechanical seal type 21."),
        "device": dict(id="esp32-node-02", description="ESP32 node on pump motor"),
        "scenario": dict(fault="normal"),
    },
    {
        "machine": dict(id="CMP-301", name="Screw Air Compressor", machine_type="compressor",
                        location="Compressor Room", criticality="A", manufacturer="Elgi", model_number="EG-22",
                        rated_power_kw=22, rated_current_a=41.0, rated_rpm=2950, iso_class="II",
                        temp_warning_c=80, temp_critical_c=95, installed_on="2020-09-21",
                        notes="Supplies 7 bar instrument air to looms and pneumatic splicers. Oil cooler cleaned quarterly."),
        "device": dict(id="esp32-node-03", description="ESP32 node on compressor drive motor"),
        "scenario": dict(fault="overheating", life_hours=700, shape=2.2, health=0.85),
    },
    {
        "machine": dict(id="FAN-401", name="Blow Room Exhaust Fan", machine_type="fan",
                        location="Blow Room", criticality="B", manufacturer="Crompton", model_number="CF-132M",
                        rated_power_kw=11, rated_current_a=21.0, rated_rpm=1440, iso_class="I",
                        temp_warning_c=75, temp_critical_c=90, installed_on="2018-11-05",
                        notes="Belt-driven centrifugal exhaust fan. Impeller exposed to cotton fly accumulation."),
        "device": dict(id="esp32-node-04", description="ESP32 node on fan bearing pedestal"),
        "scenario": dict(fault="imbalance_misalignment", life_hours=1200, shape=2.4, health=0.93),
    },
    {
        "machine": dict(id="CNV-501", name="Packing Conveyor Gear Motor", machine_type="conveyor",
                        location="Packing Section", criticality="C", manufacturer="Bonfiglioli",
                        model_number="BN-100LA", rated_power_kw=3.7, rated_current_a=7.6, rated_rpm=1420,
                        iso_class="I", temp_warning_c=75, temp_critical_c=90, installed_on="2022-04-18",
                        notes="Helical gear motor, ratio 1:40."),
        "device": dict(id="esp32-node-05", description="ESP32 node on gear motor"),
        "scenario": dict(fault="normal"),
    },
    {
        "machine": dict(id="MTR-102", name="Loom Shed Drive Motor", machine_type="induction_motor",
                        location="Weaving Shed", criticality="B", manufacturer="ABB", model_number="M2BAX-132",
                        rated_power_kw=5.5, rated_current_a=11.2, rated_rpm=960, iso_class="I",
                        temp_warning_c=75, temp_critical_c=90, installed_on="2017-08-30",
                        notes="Insulation class F. Rewound in 2023 after winding failure."),
        "device": dict(id="esp32-node-06", description="ESP32 node on loom shed motor"),
        "scenario": dict(fault="electrical_fault", life_hours=1500, shape=2.0, health=0.97),
    },
]
