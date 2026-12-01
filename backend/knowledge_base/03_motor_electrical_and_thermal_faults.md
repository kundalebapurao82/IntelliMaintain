# Induction Motor Electrical and Thermal Faults

## Overheating: causes and checks
| Cause | Evidence | Check / action |
|-------|----------|----------------|
| Blocked cooling (dust, cotton fly on fins, damaged fan cowl) | Temperature rises at normal current | Clean fins and fan cover; verify the fan is intact |
| Overload | Current above rated (over 100 %), temperature rise | Check driven equipment: jammed conveyor, clogged pump impeller |
| Voltage unbalance | Current unbalance between phases, temperature rise | Measure line voltages; 1 % voltage unbalance can cause 6-10 % current unbalance |
| Low or high supply voltage | Current increases at low voltage | Measure voltage at the terminals under load |
| Single phasing | Sudden large current rise, humming, rapid heating | Check fuses, contactor contacts and loose terminals - stop immediately |
| Bearing friction | Temperature rise together with rising vibration | See the bearing failure guide |
| Lubrication failure (compressors) | Discharge/oil temperature rise | Check oil level, oil cooler and thermostatic valve |

## Insulation class temperature limits
Motor insulation life roughly halves for every 10 °C above the rated hot-spot temperature (Arrhenius rule).
- Class B: 130 °C hot spot (80 K rise)
- Class F: 155 °C hot spot (105 K rise) - common in modern motors, usually operated with a class B rise
- Class H: 180 °C hot spot

Frame surface temperature is typically 20-40 °C below the winding hot-spot temperature. A frame temperature above about 80-90 °C on a TEFC motor deserves investigation.

## Electrical fault signatures
- **Stator winding insulation degradation:** gradual rise in current and temperature, current fluctuation, later phase imbalance and earth-leakage trips. Confirm with an insulation resistance (IR) test: at 500 V DC the IR should exceed 100 MΩ for low-voltage motors in good condition; the polarisation index (10 min / 1 min) should exceed 2.
- **Broken rotor bars:** current oscillation at slip frequency, speed hunting, sidebands around line frequency in the current spectrum (MCSA).
- **Loose connections:** unstable current and hot spots on terminals (use thermography).
- **2x line-frequency vibration (100 Hz):** electrical asymmetry - air-gap eccentricity or stator problems.

## Current monitoring interpretation
- No-load current of an induction motor is typically 25-40 % of rated current.
- Operating continuously above 100 % of rated current reduces insulation life; above 110-115 % the overload relay should trip.
- Rising current at constant production output points to mechanical friction (bearings, misalignment) or electrical degradation.

## Recommended response to an electrical fault warning
1. Check supply voltage balance and terminal connections (thermal camera if available).
2. Perform IR and PI tests at the next stop.
3. If current keeps increasing or becomes unstable, reduce load and schedule rewinding or replacement.
4. Verify that motor protection relay settings match the nameplate current.
