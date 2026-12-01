"""Offline analyst: deterministic answers when no LLM is configured or reachable.

Uses the same tools and RAG retrieval as the LangGraph agent, with intent detection and
templated, evidence-based responses. Keeps the platform fully usable in air-gapped plants.
"""
from __future__ import annotations

import re

from intellimaintain.agent import tools as T
from intellimaintain.ml.physics import FAULT_LABELS

PLAYBOOK = {
    "bearing_wear": [
        "Check lubrication: confirm re-greasing interval and quantity; purge old grease.",
        "Listen for bearing noise and compare drive-end / non-drive-end housing temperatures.",
        "Order replacement bearings (see bearing numbers in the machine profile) and plan replacement at the next stop.",
        "If vibration is in ISO zone D or temperature keeps rising, reduce load or stop the machine.",
    ],
    "imbalance_misalignment": [
        "Inspect and clean the rotor/impeller (fibre or dust build-up is the most common cause).",
        "Check coupling condition, soft foot, foundation bolts and belt tension.",
        "Perform laser shaft alignment and in-situ dynamic balancing (grade G6.3).",
    ],
    "overheating": [
        "Clean cooling fins, fan cowl and (for compressors) the oil cooler; check room ventilation.",
        "Check oil/grease level and thermostatic valve (compressors).",
        "Verify load and supply voltage balance; reduce load if temperature approaches the critical limit.",
    ],
    "electrical_fault": [
        "Measure line voltages and phase currents for unbalance; inspect terminals with a thermal camera.",
        "Schedule insulation resistance (IR) and polarisation index (PI) tests at the next stop.",
        "Verify overload relay settings against nameplate current; plan rewinding if IR is low.",
    ],
    "normal": [
        "No developing fault detected - continue routine condition monitoring and scheduled lubrication.",
    ],
}


def _fmt_pct(v):
    return f"{v:.0%}" if isinstance(v, (int, float)) else "n/a"


def _fmt_h(v):
    return f"{v:.0f} h" if isinstance(v, (int, float)) else "n/a"


def _sources(results: list[dict]) -> str:
    names = []
    for r in results:
        src = r.get("source") or ""
        if src and src not in names:
            names.append(src)
    return ", ".join(f"[{n}]" for n in names[:4])


def _machine_mentioned(text: str):
    m = T.resolve_machine(text)
    if m and (m.id.lower().replace("-", "") in text.lower().replace("-", "") or
              any(w in text.lower() for w in (m.machine_type.replace("_", " "), m.name.lower().split()[0].lower(),
                                               m.location.lower().split()[0].lower()))):
        return m
    return m


def answer(question: str) -> tuple[str, list[dict]]:
    """Return (markdown answer, tool trace)."""
    q = question.lower()
    trace: list[dict] = []

    def call(name, fn, *args, **kwargs):
        out = fn(*args, **kwargs)
        trace.append({"name": name, "args": {"args": list(args), **kwargs}})
        return out

    machine = _machine_mentioned(question)
    if re.search(r"secur|attack|intru|hack|blocked|\bids\b|brute|tamper|replay|spoof|cyber", q):
        data = call("get_security_events", T.security_events, 24)
        kb = call("search_knowledge_base", T.knowledge_search, "security incident response " + question)
        lines = ["### Security status (last 24 h)"]
        if not data["totals_by_type"]:
            lines.append("No security events were recorded. All sensor traffic passed TLS authentication, ACL and IDS checks.")
        else:
            for t in sorted(data["totals_by_type"], key=lambda x: -x["count"]):
                lines.append(f"- **{t['event_type'].replace('_', ' ')}** ({t['severity']}): {t['count']}")
        if data["blocked_devices"]:
            lines.append("\n**Blocked sensor nodes** - these machines are NOT being monitored:")
            for d in data["blocked_devices"]:
                lines.append(f"- {d['device_id']} ({d['machine_id']}): {d['reason']}")
        if data["recent_events"]:
            lines.append("\n**Most recent events:**")
            for e in data["recent_events"][:5]:
                lines.append(f"- {e['time']} - {e['description']} ({e['action']})")
        lines.append("\n**Recommended response:** treat the credentials of affected nodes as compromised, rotate the "
                     "password and HMAC key, verify the node firmware, then unblock it from the Devices page. "
                     f"Arrange manual inspection rounds for unmonitored machines. {_sources(kb['results'])}")
        return "\n".join(lines), trace

    if re.search(r"work order|workorder|raise (a|an) (order|ticket)|create (a|an) (order|ticket)", q):
        if not machine:
            return "Please tell me which machine the work order is for (e.g. *create a work order for MTR-101*).", trace
        st = call("get_machine_status", T.machine_status, machine.id)
        p = st.get("prediction") or {}
        fault = p.get("fault_type", "normal")
        prio = "urgent" if p.get("status") == "critical" else "high" if p.get("status") == "warning" else "medium"
        desc = (f"Symptoms: {'; '.join(p.get('contributing_factors') or ['routine inspection requested'])}. "
                f"Suspected fault: {FAULT_LABELS.get(fault, fault)}. Actions: " + " ".join(PLAYBOOK.get(fault, PLAYBOOK['normal']))
                + " Apply lockout/tagout before hands-on work.")
        wo = call("create_work_order", T.work_order_create, machine.id,
                  f"{FAULT_LABELS.get(fault, 'Inspection')} - {machine.name}", desc, prio)
        return (f"Work order **#{wo['work_order_id']}** created for **{machine.id}** with priority **{prio}**.\n\n"
                f"> {desc}"), trace

    if machine is None and re.search(r"alert|alarm|notification", q):
        data = call("get_alerts", T.alerts_list)
        if not data["alerts"]:
            return "There are no active alerts. All monitored machines are within limits.", trace
        lines = [f"### {data['count']} active alert(s)"]
        for a in data["alerts"][:10]:
            lines.append(f"- **[{a['severity'].upper()}]** {a['title']} - since {a['created']} ({a['status']})")
        return "\n".join(lines), trace

    if machine is None:
        data = call("get_fleet_overview", T.fleet_overview)
        ms = sorted(data["machines"], key=lambda r: (r["health_index"] if r["health_index"] is not None else 101))
        s = data["summary"]
        lines = [f"### {data['plant']}",
                 f"**{s['healthy']} healthy, {s['warning']} warning, {s['critical']} critical** machines.\n",
                 "| Machine | Status | Health | Failure risk (7 d) | RUL | Fault | Alerts |",
                 "|---|---|---|---|---|---|---|"]
        for r in ms:
            lines.append(f"| {r['machine_id']} {r['name']} | {r['status']} | {r['health_index'] if r['health_index'] is not None else 'n/a'} | "
                         f"{_fmt_pct(r['failure_probability_7d'])} | {_fmt_h(r['rul_hours'])} | "
                         f"{FAULT_LABELS.get(r['fault_type'], r['fault_type'] or 'n/a')} | {r['open_alerts']} |")
        worst = ms[0] if ms else None
        if worst and worst["status"] in ("warning", "critical"):
            lines.append(f"\n**Priority:** {worst['machine_id']} ({worst['name']}) needs attention first - ask "
                         f"*why is {worst['machine_id']} unhealthy?* for a diagnosis.")
        offline = [r["machine_id"] for r in ms if r["sensor_node_status"] in ("offline", "blocked")]
        if offline:
            lines.append(f"\n⚠️ Not currently monitored (sensor node offline/blocked): {', '.join(offline)}")
        return "\n".join(lines), trace

    # ---- machine specific
    st = call("get_machine_status", T.machine_status, machine.id)
    p = st.get("prediction") or {}
    r = st.get("latest_reading") or {}
    hours = 6.0
    mh = re.search(r"(\d+)\s*(hour|hr|h\b|day)", q)
    if mh:
        hours = float(mh.group(1)) * (24 if mh.group(2).startswith("day") else 1)

    if re.search(r"history|last (service|maintenance)|previous|repair(ed|s)? before|maintenance record", q):
        hist = call("get_maintenance_history", T.maintenance_history, machine.id)
        lines = [f"### Maintenance history - {machine.id} {machine.name}"]
        for rec in hist["records"]:
            lines.append(f"- **{rec['date']}** [{rec['kind']}] {rec['title']} - {rec['description']}")
        return "\n".join(lines or ["No maintenance records."]), trace

    if re.search(r"trend|over the (last|past)|past \d+|rising|increas|decreas|chang", q):
        tr = call("get_sensor_trends", T.sensor_trends, machine.id, hours)
        if tr.get("error"):
            return f"No sensor data for {machine.id} in the last {hours:g} h.", trace
        lines = [f"### {machine.id} trends - last {hours:g} h ({tr['samples']} readings)"]
        for key, label, unit in (("vibration_rms_mm_s", "Vibration", "mm/s"), ("temperature_c", "Temperature", "°C"),
                                 ("current_a", "Current", "A"), ("kurtosis", "Kurtosis", ""),
                                 ("health_index", "Health index", ""), ("rul_hours", "RUL", "h")):
            v = tr.get(key)
            if v:
                lines.append(f"- **{label}:** {v['start']} → {v['latest']} {unit} ({v['change_pct']:+.0f} %, {v['trend']}); "
                             f"range {v['min']}-{v['max']}")
        return "\n".join(lines), trace

    tr = call("get_sensor_trends", T.sensor_trends, machine.id, hours)
    fault = p.get("fault_type", "normal")
    kb = call("search_knowledge_base", T.knowledge_search,
              f"{FAULT_LABELS.get(fault, fault)} causes symptoms recommended actions {machine.machine_type}", machine.id)
    lines = [f"### {machine.id} - {machine.name} ({machine.location})"]
    if not p:
        lines.append("No prediction available yet (waiting for sensor data).")
        return "\n".join(lines), trace
    lines.append(f"**Status: {p['status'].upper()}** · health index **{p['health_index']}** / 100 · failure probability "
                 f"(7 days) **{_fmt_pct(p['failure_probability'])}** · estimated RUL **{_fmt_h(p['rul_hours'])}** · "
                 f"ISO 10816 zone **{p['iso_zone']}**")
    if r:
        lines.append(f"\nLatest readings: vibration {r.get('vibration_rms')} mm/s, temperature {r.get('temperature')} °C, "
                     f"current {r.get('current')} A ({_fmt_pct(st.get('current_ratio_of_rated'))} of rated)"
                     + (f", kurtosis {r.get('vibration_kurtosis')}" if r.get("vibration_kurtosis") else "") + ".")
    lines.append(f"\n**Likely condition:** {FAULT_LABELS.get(fault, fault)} ({_fmt_pct(p.get('fault_confidence'))} confidence)")
    if p.get("contributing_factors"):
        lines.append("\n**Evidence:**")
        lines += [f"- {f}" for f in p["contributing_factors"]]
    if tr and not tr.get("error"):
        trends = [f"{lbl} {tr[k]['trend']} ({tr[k]['change_pct']:+.0f} %)" for k, lbl in
                  (("vibration_rms_mm_s", "vibration"), ("temperature_c", "temperature"), ("current_a", "current"))
                  if tr.get(k)]
        lines.append(f"- Last {hours:g} h: " + ", ".join(trends))
    lines.append("\n**Recommended actions:**")
    lines += [f"{i}. {a}" for i, a in enumerate(PLAYBOOK.get(fault, PLAYBOOK["normal"]), 1)]
    if p["status"] != "healthy":
        lines.append("\nApply lockout/tagout before any hands-on work.")
    if st.get("open_alerts"):
        lines.append(f"\nOpen alerts: " + "; ".join(a["title"] for a in st["open_alerts"][:4]))
    if st.get("sensor_node") and st["sensor_node"]["status"] == "blocked":
        lines.append("\n⚠️ The sensor node is **blocked** by the IDS - live data is not trusted; inspect manually.")
    src = _sources(kb["results"])
    if src:
        lines.append(f"\nSources: {src}")
    return "\n".join(lines), trace


def incident_report(alert: dict) -> str:
    """Template-based incident analysis attached to critical alerts."""
    if alert.get("category") == "security":
        kb = T.knowledge_search(f"{alert['rule'].replace('sec_', '').replace('_', ' ')} response")
        return (f"**Security incident:** {alert['message']}\n\n**Impact:** data from the affected node is discarded; if the "
                f"node is blocked its machine is not monitored.\n\n**Actions:** 1) identify the source host/IP, "
                f"2) rotate the device password and HMAC key, 3) inspect the node firmware, 4) unblock after verification "
                f"and arrange manual inspection rounds meanwhile. {_sources(kb['results'])}")
    if not alert.get("machine_id"):
        return alert.get("message", "")
    st = T.machine_status(alert["machine_id"])
    p = st.get("prediction") or {}
    fault = p.get("fault_type", "normal")
    kb = T.knowledge_search(f"{FAULT_LABELS.get(fault, fault)} recommended actions", alert["machine_id"])
    actions = " ".join(f"{i}) {a}" for i, a in enumerate(PLAYBOOK.get(fault, PLAYBOOK["normal"])[:3], 1))
    return (f"**Assessment:** {st['machine']['name']} is **{p.get('status', 'unknown')}** (health {p.get('health_index')}, "
            f"failure risk {_fmt_pct(p.get('failure_probability'))}, RUL ≈ {_fmt_h(p.get('rul_hours'))}).\n\n"
            f"**Probable cause:** {FAULT_LABELS.get(fault, fault)} ({_fmt_pct(p.get('fault_confidence'))}).\n\n"
            f"**Evidence:** {'; '.join(p.get('contributing_factors') or [alert['message']])}\n\n"
            f"**Recommended actions:** {actions} Apply LOTO before hands-on work.\n\n"
            f"**Urgency:** {'same shift' if p.get('status') == 'critical' else 'within 48 h'}. {_sources(kb['results'])}")
