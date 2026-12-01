# Vibration Severity Assessment (ISO 10816-1 / ISO 20816)

## Why overall vibration velocity is used
Overall vibration velocity RMS (mm/s, 10-1000 Hz) measured on bearing housings is the most widely used indicator of the general mechanical condition of rotating machines. Velocity correlates well with the energy of vibration and therefore with fatigue damage across a broad frequency range. IntelliMaintain sensor nodes report `vibration_rms` in mm/s.

## Machine classes
- **Class I** - small machines up to 15 kW (small motors, pumps, fans).
- **Class II** - medium machines 15-75 kW without special foundations, or up to 300 kW on rigid foundations.
- **Class III** - large prime movers on rigid, heavy foundations.
- **Class IV** - large prime movers on soft foundations (e.g. turbo sets).

## Evaluation zones (velocity RMS boundaries, mm/s)
| Class | A/B | B/C | C/D |
|-------|-----|-----|-----|
| I     | 0.71 | 1.8 | 4.5 |
| II    | 1.12 | 2.8 | 7.1 |
| III   | 1.8  | 4.5 | 11.2 |
| IV    | 2.8  | 7.1 | 18.0 |

- **Zone A (good):** typical of newly commissioned machines.
- **Zone B (acceptable):** unrestricted long-term operation.
- **Zone C (unsatisfactory):** not suitable for continuous long-term operation. Operate only for a limited period until a suitable opportunity for remedial action. Plan maintenance.
- **Zone D (unacceptable):** vibration severe enough to cause damage. Reduce load or stop the machine and investigate immediately.

## Trend matters more than a single value
A change of 25 % or more in overall vibration between surveys - even inside zone B - indicates a developing problem and should trigger a detailed analysis. A step change usually indicates a sudden event (loosened foundation bolt, lost balance weight, broken component); a slow exponential rise is typical of bearing wear.

## Complementary indicators
- **Kurtosis** of the acceleration signal is about 3 for a healthy machine. Values above 4-5 indicate impulsive impacts typical of rolling-element bearing defects, often before overall velocity rises.
- **Crest factor** (peak / RMS) rises in early bearing damage and falls again in late-stage damage when the noise floor increases.
- **Dominant frequency:** 1x running speed suggests imbalance; 2x suggests misalignment or looseness; non-synchronous high frequencies suggest bearing defects; 2x line frequency (100 Hz in India) suggests electrical problems in motors.

## Measurement good practice
- Mount sensors rigidly (stud or epoxy-bonded mounting pad) on the bearing housing, close to the load zone; magnetic mounts reduce the usable frequency range.
- Measure at consistent machine load and speed when comparing trends.
- Keep sensor cables away from VFD output cables to avoid electrical noise.
