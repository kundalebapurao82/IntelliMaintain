# Maintenance Safety and Work Order Procedure

## Lockout / Tagout (LOTO) - mandatory before any hands-on work
1. Inform the production supervisor and affected operators.
2. Stop the machine using normal controls.
3. Isolate all energy sources: open and lock the motor isolator or MCCB, close and lock air and water valves, release stored energy (compressed air receivers, springs, raised loads).
4. Apply a personal lock and a tag showing name, date and reason.
5. **Verify zero energy:** attempt to start from the local panel and test for absence of voltage with a rated tester.
6. Only then begin work. Each technician applies their own lock.
7. After work: remove tools, reinstall guards, inform personnel, remove locks (only the person who applied a lock may remove it), restart and verify.

## Personal protective equipment
Safety shoes, safety glasses, hearing protection near compressors and looms, arc-rated gloves and face shield for electrical measurements on live panels, dust mask in blow rooms.

## Work order priorities
| Priority | Criteria | Response time |
|----------|----------|---------------|
| Urgent | Zone D vibration, temperature above critical limit, predicted failure within 48 h, safety risk | Immediate / same shift |
| High | Zone C, predicted failure within 7 days, critical (class A) machine | Within 48 h |
| Medium | Developing fault signature on class B/C machines | Next planned stop (within 2 weeks) |
| Low | Improvement or inspection | Planned maintenance window |

## Work order content
A good work order states: machine ID and location, symptom with measured values and time, suspected fault, required skills, spare parts, estimated downtime, safety precautions (LOTO points) and acceptance criteria (for example, vibration below 1.8 mm/s after repair).

## Closing a work order
Record the root cause actually found (for example "bearing wear - outer race spalling"), parts replaced, downtime and post-repair baseline readings. Confirmed root causes are used to retrain the IntelliMaintain prediction models on real plant data.
