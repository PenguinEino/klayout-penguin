# SPDX-License-Identifier: GPL-3.0-or-later
"""Check spontaneous canvas records against paint groups, independent of the operator."""
from collections import Counter
import csv
from itertools import groupby
import math

ACTIONS = {"right-drag": "pan", "right-scroll": "pan", "scroll": "scroll", "pinch": "pinch",
           "mouse-wheel": "scroll", "middle-drag": "pan"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_run(path, cell):
    with path.open(encoding="utf-8") as f:
        meta = dict(token.split("=", 1) for token in f.readline().split()[1:])
        require(meta["mode"] == "live" and meta["capture"] == "completed"
                and meta["cell"] == cell and meta["navigation"] == "center-on-cursor"
                and int(meta["non_background_px"]) > 0, "対象外の CSV または記録未完了")
        rows = list(csv.DictReader(f))
    with path.with_name(path.name + ".events.tsv").open(encoding="utf-8") as f:
        trace = list(csv.DictReader(f, delimiter="\t"))
    require(any(e["stage"] == "window" for e in trace), "window 記録なし")
    canvas = [e for e in trace if e["stage"] == "canvas"]
    selected = []
    middle = None
    middle_active = False
    for e in canvas:
        if e["event"] in ("press", "double"):
            middle = ((float(e["x"]), float(e["y"])) if e["buttons"] == e["button"] == "4"
                      and e["spontaneous"] == "1" and e["modifiers"] == "0" else None)
        if e["event"] == "release" and e["button"] == "4" and e["spontaneous"] == "1":
            middle = None
            middle_active = False
        if e["decision"] in ACTIONS:
            if e["decision"] == "middle-drag":
                position = (float(e["x"]), float(e["y"]))
                require(middle is not None and position != middle, "中ボタン移動に押下または変位がありません")
                middle = position
                middle_active = True
            selected.append(e)
    require(len(rows) == len(selected) and rows, "CSV と canvas の採用数が不一致、または空")
    last_frame = last_time = last_input = 0
    for n, (r, e) in enumerate(zip(rows, selected), 1):
        ch = r["channel"]
        require((r["input_ns"], ch, r["spontaneous"], r["action"], str(n)) ==
                (e["ns"], e["decision"], "1", ACTIONS[ch], e["sampled"])
                and e["spontaneous"] == "1", f"入力 {n} が不一致または非 spontaneous")
        frame, time = int(r["frame"]), int(r["painted_ns"])
        require(((frame == last_frame and time == last_time)
                 or (frame == last_frame + 1 and time > last_time))
                and time >= int(e["ns"]) > last_input
                and 0 <= float(r["anchor_error_px"]) < math.inf
                and 0 < float(r["painted_mag"]) < math.inf, f"入力 {n} の描画が不正")
        last_frame, last_time, last_input = frame, time, int(e["ns"])
        if meta.get("channels") == "6":
            require(0 <= float(r["center_shift_px"]) < math.inf, "中心移動量が不正")
        require(0 < float(e["mag"]) < math.inf and 0 < float(r["scale"]) < math.inf, "倍率が不正")
        precise = (e["event"] == "wheel" and e["source"] in ("0", "1")
                   and e["phase"] in ("none", "begin", "update", "momentum", "end")
                   and (e["phase"] != "none" or e["source"] == "1"))
        if ch == "right-scroll":
            ok = (precise and e["buttons"] in ("0", "2")
                  and (int(e["pixel_x"]), int(e["pixel_y"])) != (0, 0))
        elif ch in ("right-drag", "middle-drag"):
            ok = (e["event"] == "drag" and e["buttons"] == ("4" if ch == "middle-drag" else "2")
                  and (ch != "middle-drag" or e["modifiers"] == "0")
                  and (float(r["dx_or_cursor_x"]), float(r["dy_or_cursor_y"])) != (0, 0))
        elif ch == "scroll":
            ok = (precise and e["buttons"] == e["modifiers"] == "0"
                  and abs(int(e["angle_y"])) >= 2)
        elif ch == "mouse-wheel":
            ok = (e["event"] == "wheel" and e["device"] == "1" and e["phase"] == "none"
                  and e["source"] == e["buttons"] == e["modifiers"] == "0"
                  and abs(int(e["pixel_y"])) >= 2)
        else:
            ok = e["event"] == "native" and e["gesture"] == "zoom" and float(e["value"]) != 0
        if ch in ("scroll", "mouse-wheel"):
            delta = int(e["pixel_y"] if ch == "mouse-wheel" else e["angle_y"])
            step = 1 + min(100, abs(delta) // 2) * 0.01
            ok = ok and math.isclose(float(r["scale"]), step if delta > 0 else 1 / step, rel_tol=1e-10)
        require(ok, f"入力 {n} のイベントと {ch} が不一致")
    print(f"\n{cell}  Qt {meta['qt']}  DPR {meta['dpr']}  {meta['canvas']}  "
          f"shapes={meta['shapes']} levels={meta['levels_below_top']} box_um={meta['box_um']}")
    return ([e for e in canvas if e["spontaneous"] == "1"], list(zip(rows, selected)),
            meta.get("channels") == "6", middle_active)


def metrics(name, group, *, zoom=False):
    delays = sorted((int(r["painted_ns"]) - int(r["input_ns"])) / 1e6 for r, _ in group)
    frames = len({r["frame"] for r, _ in group})
    if not delays:
        print(f"  {name:<23} input=0 frames=0")
        return 0, None, None
    p95, p99 = (delays[math.ceil(len(delays) * q) - 1] for q in (.95, .99))
    err = max(float(r["anchor_error_px"]) for r, _ in group)
    print(f"  {name:<23} input={len(delays)} frames={frames} "
          f"p95={p95:.3f} p99={p99:.3f} max={delays[-1]:.3f} ms"
          + (f" center_max={err:.3f} px" if zoom else ""))
    return frames, p95, err


def category(item):
    row, event = item
    channel = row["channel"]
    if event["phase"] == "momentum":
        kind = "momentum"
    elif channel == "right-scroll" and event["buttons"] != "2":
        kind = "unheld"
    else:
        kind = "direct"
    return channel, event["device"], kind


def eligible(samples, modern):
    """Only credit a distinct movement to a single, unambiguous input class."""
    for _, items in groupby(samples, lambda item: item[0]["frame"]):
        group = list(items)
        r, e = group[0]
        keys = {category(item) for item in group}
        if len(keys) != 1:
            continue
        channel, device, kind = keys.pop()
        mouse = channel in ("middle-drag", "mouse-wheel")
        if channel == "right-drag":
            if device not in ("1", "4"):
                continue
        elif device != ("1" if mouse else "4"):
            continue
        if r["action"] == "pan":
            if modern and float(r["center_shift_px"]) <= 1e-7:
                continue
        else:
            before, after = float(e["mag"]), float(r["painted_mag"])
            if modern:
                expected = before * math.prod(float(row["scale"]) for row, _ in group)
                require(all(math.isclose(float(row["painted_mag"]), expected, rel_tol=1e-7)
                            for row, _ in group), f"フレーム {r['frame']} の描画倍率が不一致")
            if math.isclose(before, after, rel_tol=1e-10):
                continue
        if kind in ("direct", "momentum"):
            yield from group


def review(path, cell):
    canvas, samples, modern, middle_active = read_run(path, cell)
    wheel = [e for e in canvas if e["event"] == "wheel"]
    right = [e for e in wheel if e["buttons"] == "2"]
    coarse = [e for e in wheel if e["decision"] in ("mechanical-wheel", "mouse-wheel")]
    middle = Counter(e["event"] for e in canvas if e["button"] == "4")
    print(f"  wheel={len(wheel)}  buttons=2 件数={len(right)} "
          f"非ゼロpixel={sum(bool(int(e['pixel_x']) or int(e['pixel_y'])) for e in right)} "
          f"momentum={sum(e['phase'] == 'momentum' for e in wheel)}")
    print(f"  通常ホイール候補={len(coarse)}  "
          f"角度のみ={sum(int(e['angle_y']) != 0 and int(e['pixel_y']) == 0 for e in coarse)}  "
          f"中ボタン press/release={middle['press']}/{middle['release']}")
    valid = list(eligible(samples, modern))
    missing = [] if modern else ["旧記録（中ドラッグ・通常ホイールの描画計測なし）"]
    for name, action in ACTIONS.items():
        all_events = [(r, e) for r, e in samples if r["channel"] == name]
        direct = [(r, e) for r, e in valid if r["channel"] == name and e["phase"] != "momentum"]
        zoom = action != "pan"
        _, p95, err = metrics(name, all_events, zoom=zoom)
        frames, direct_p95, _ = metrics(name + " direct", direct, zoom=zoom)
        if frames < 30:
            missing.append(name + " 記録不足")
        if (p95 is not None and (p95 > 33 or (zoom and err > 2))) or (direct_p95 or 0) > 33:
            missing.append(name + " 目標超過")
        if name == "right-scroll":
            for axis in ("x", "y"):
                count = sum(int(e["pixel_" + axis]) != 0 for _, e in direct)
                print(f"  右押下・非慣性の移動入力  {axis}={count}")
                if not count:
                    missing.append("右押下＋スクロール " + axis)
    for name in ("right-scroll", "scroll"):
        tail = [(r, e) for r, e in valid if r["channel"] == name and e["phase"] == "momentum"]
        metrics(name + " momentum", tail, zoom=name == "scroll")
    if not any(e["phase"] == "momentum" for _, e in valid):
        missing.append("慣性")
    if not middle["release"] or middle_active:
        missing.append("中ボタン解放")
    if missing:
        print("  未充足  " + " / ".join(missing))
    return not missing
