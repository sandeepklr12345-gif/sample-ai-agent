# Project context: AI-SCADA

Goal: an AI layer on top of SCADA / DCS data for fault detection, diagnosis and predictive maintenance in
industrial plants. Reference case: a 600 MW coal-fired thermal power unit.

## Hard domain rules (violating one is a serious defect)
- The AI is ADVISORY ONLY. It never writes setpoints or commands to control or protection systems
  (DCS, BMS/FSSS, ETS, SIS). Safety functions stay independent of the AI.
- OT security: one-way data flow out of the control network (data diode / DMZ / historian replication),
  IEC 62443 zones and conduits, NERC CIP where relevant. Real-time detection must not depend on a WAN or cloud link.
- Real SCADA data is messy: 1 s or slower polling, deadband/compression, stuck or flatline sensors, timestamp skew,
  strong dependence on operating mode (start-up, ramp, steady load, soot-blowing), very few labelled faults,
  concept drift after overhauls.
- Typical interfaces: OPC UA, Modbus, DNP3, IEC 61850, historians (e.g. PI).
- Operators must trust it: explainable output, alarm management (ISA-18.2 / EEMUA 191), a false-alarm budget.
- Claims must be validated realistically: historian replay, shadow mode, fault injection / simulation, and
  measurable metrics (detection lead time, precision/recall, false alarms per shift).

## Project constraints  (EDIT THESE to match your real project)
- ASSUMED: this is an academic major project with no access to a live plant.
- ASSUMED: it must be demonstrable on a laptop or small server using public datasets or a simulator.
- ASSUMED: small team (1-4 people), limited budget, roughly 3-6 months, Python ecosystem.
- Ideas that need proprietary plant data, expensive hardware or years of fault history are not realistic here unless a
  credible substitute (public dataset, simulator, synthetic fault injection) is named.
