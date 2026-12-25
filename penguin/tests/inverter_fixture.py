# SPDX-License-Identifier: GPL-3.0-or-later
"""Known geometry for fault injection only. Acceptance uses channels.plan."""
from penguin.schematic import _M1, _instances, _plan, _ports, anchors, process, pya, stale


def route_inverter(top, project):
    """Route the untouched single-unit inverter floorplan, using the actual port names."""
    ports = {p["net"] for p in project["ports"]}
    devices = {d["model"]: d for d in project["devices"]}
    if (stale(project) or set(devices) != set(process.MOS) or len(project["devices"]) != 2
            or len(project["ports"]) != 4 or project.get("blocks")
            or any(d["m"] != 1 or d.get("nf", 1) != 1 for d in devices.values())):
        raise ValueError("Select the original single-unit TR-1um inverter")
    n, p = devices["NMOS"], devices["PMOS"]
    a, y, low, high = n["pins"]["G"], n["pins"]["D"], n["pins"]["S"], p["pins"]["S"]
    if (len(ports) != 4 or ports != {a, y, low, high} or p["pins"]["D"] != y
            or p["pins"]["G"] != a or n["pins"]["BG"] != low or p["pins"]["BG"] != high
            or n["l"] != p["l"]):
        raise ValueError("Expected complementary devices with equal L and source bodies")
    ly = top.layout()
    points = {label: pt for _, _, pt, label, _ in anchors(top, project)}
    plan = {uid: pya.Trans(round(x / ly.dbu), round(y0 / ly.dbu)) for uid, x, y0 in _plan(project)}
    instances = _instances(top, project)
    if (len(list(top.each_inst())) != 2 or any(inst.trans != plan[uid] for uid, inst in instances.items())
            or any(label.text.trans != plan[uid] for uid, label in _ports(top, project).items())
            or sum(top.shapes(i).size() for i in ly.layer_indexes()) != 8):
        raise ValueError("Inverter routing requires a fresh auto-placement without existing routes or edits")
    gate_n, gate_p = [points[d["name"] + ".G"] for d in (n, p)]
    drain_n, drain_p = [points[d["name"] + ".D"] for d in (n, p)]
    inp, out = points["port." + a], points["port." + y]
    if not (gate_n.y < inp.y < gate_p.y and inp.x < gate_n.x and out.x > drain_n.x):
        raise ValueError("Inverter ports or dimensions outside the routing template")
    routes = [(gate_n, gate_p), (drain_n, drain_p),
              (inp, pya.Point(gate_n.x, inp.y)), (out, pya.Point(drain_n.x, out.y)),
              (points["port." + low], points[n["name"] + ".S"]),
              (points["port." + high], points[p["name"] + ".S"])]
    for start, finish in routes:
        top.shapes(ly.layer(*_M1)).insert(pya.Path([start, finish], round(1.8 / ly.dbu)))
