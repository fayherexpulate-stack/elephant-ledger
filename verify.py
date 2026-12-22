#!/usr/bin/env python3
"""独立校验模拟盘账本。只用 Python 标准库，不联网：python3 verify.py

检查：
  1. 哈希链：每天文件的哈希、前后串联的链哈希都能重算出来，日期连续。
  2. 事件序号从 start 起连续，没有缺号、重号；时间不倒退。
  3. 从开仓、平仓、资金费事件重算每一笔盈亏，和账本里记的一致；没有凭空的平仓、没有平多了。
  4. 每次开仓都符合当时的规则：固定名义金额、杠杆上限、止损不超过灾难止损、强平距离 ≥ 倍数 × 止损距离、
     同币只有一个仓位、同时持仓不超过上限。
任何一项不符就列出来并以非 0 退出。
"""
import csv
import hashlib
import json
import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
GENESIS = hashlib.sha256(b"elephant-ledger genesis").hexdigest()
TIER1 = {"BTC", "ETH"}
TIER2 = {"SOL", "BNB", "XRP", "DOGE", "ADA", "TRX", "LTC", "LINK", "AVAX", "TON", "SUI", "BCH", "DOT", "HYPE"}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def mmr(inst):
    coin = inst.split("-")[0]
    return 0.004 if coin in TIER1 else 0.005 if coin in TIER2 else 0.01


def main(root=ROOT):
    bad, events, prev, last = [], [], GENESIS, None
    path = os.path.join(root, "hashes.csv")
    if not os.path.exists(path):
        print("账本还没有正式开始（没有 hashes.csv）")
        return 0
    with open(path, encoding="utf-8") as f:
        days = list(csv.DictReader(f))
    listed = set()
    for d in days:
        ds = d["date"]
        if last and date.fromisoformat(ds) != last + timedelta(days=1):
            bad.append(f"{ds}：日期不连续")
        last = date.fromisoformat(ds)
        rel = os.path.join("ledger", ds[:4], ds[5:7], ds + ".jsonl")
        listed.add(rel)
        try:
            with open(os.path.join(root, rel), "rb") as f:
                body = f.read()
        except OSError:
            bad.append(f"{ds}：缺少文件 {rel}")
            body = b""
        if sha(body) != d["file_sha256"]:
            bad.append(f"{ds}：文件内容和公布的哈希不一致")
        want = sha((prev + d["file_sha256"] + d["source_map_sha256"] + d["private_sha256"]).encode())
        if d["prev_chain"] != prev or d["chain"] != want:
            bad.append(f"{ds}：哈希链对不上")
        prev = d["chain"]
        for line in body.decode("utf-8").splitlines():
            e = json.loads(line)
            if e["ts"][:10] != ds:
                bad.append(f"序号 {e['seq']}：时间 {e['ts']} 不属于 {ds}")
            events.append(e)
    for dp, _, fs in os.walk(os.path.join(root, "ledger")):
        for f in fs:
            rel = os.path.relpath(os.path.join(dp, f), root)
            if f.endswith(".jsonl") and rel not in listed:
                bad.append(f"{rel}：没有登记在 hashes.csv 里")

    rules, pos, seq, ts, n_closed = None, {}, None, "", 0
    if events and events[0]["type"] != "start":
        bad.append("第一条事件不是 start")
    for e in events:
        tag = f"序号 {e['seq']}"
        if seq is not None and e["seq"] != seq + 1:
            bad.append(f"{tag}：序号不连续（上一条 {seq}）")
        if e["ts"] < ts:
            bad.append(f"{tag}：时间倒退")
        seq, ts = e["seq"], e["ts"]
        typ = e["type"]
        if typ in ("start", "rules"):
            rules = e["settings"]["rules"]
        elif typ == "open":
            inst, coin = e["inst"], e["inst"].split("-")[0]
            if e["pos"] in pos:
                bad.append(f"{tag}：仓位编号重复")
            live = [p for p in pos.values() if p["qty"] > 0]
            if any(p["inst"] == inst for p in live):
                bad.append(f"{tag}：{inst} 已有仓位还开新仓")
            if len(live) >= rules["max_positions"]:
                bad.append(f"{tag}：超过最多同时持仓数")
            if abs(e["notional"] - rules["notional_usdt"]) > 0.01 or abs(e["qty"] * e["ct_val"] * e["px"] - e["notional"]) > 0.5:
                bad.append(f"{tag}：名义金额不符")
            cap = rules["lev_major"] if coin in TIER1 else rules["lev_other"]
            if e["lever"] > cap + 1e-9:
                bad.append(f"{tag}：杠杆 {e['lever']} 超过上限 {cap}")
            sign = 1 if e["side"] == "long" else -1
            stop = (e["base_px"] - e["sl"]) / e["base_px"] * sign * 100
            if not 0 < stop <= rules["disaster_stop_pct"] + 1e-6:
                bad.append(f"{tag}：止损距离 {stop:.3f}% 不合规则")
            if (1 / e["lever"] - mmr(inst)) * 100 < rules["liq_mult"] * stop - 1e-6:
                bad.append(f"{tag}：强平价离得不够远")
            pos[e["pos"]] = {**e, "qty0": e["qty"], "margin": e["notional"] / e["lever"], "net": -e["fee"]}
        elif typ == "funding":
            p = pos.get(e["pos"])
            if not p or p["qty"] <= 0:
                bad.append(f"{tag}：资金费对应的仓位不存在")
                continue
            want = -p["qty"] * p["ct_val"] * e["px"] * e["rate"] * (1 if p["side"] == "long" else -1)
            if abs(want - e["amount"]) > 0.01:
                bad.append(f"{tag}：资金费算出来是 {want:.4f}，账本写 {e['amount']:.4f}")
            p["net"] += e["amount"]
            p["margin"] += e["amount"]
        elif typ == "close":
            p = pos.get(e["pos"])
            if not p or p["qty"] <= 0:
                bad.append(f"{tag}：平仓对应的仓位不存在或已平")
                continue
            left = p["qty"] - e["qty"]
            if left < -p["qty0"] * 1e-6 or abs(left - e["left"]) > p["qty0"] * 1e-6:
                bad.append(f"{tag}：平仓数量对不上")
            want = -p["margin"] if e["kind"] == "liquidation" else \
                (e["px"] - p["px"]) * e["qty"] * p["ct_val"] * (1 if p["side"] == "long" else -1)
            if abs(want - e["pnl"]) > 0.01:
                bad.append(f"{tag}：盈亏算出来是 {want:.4f}，账本写 {e['pnl']:.4f}")
            p["margin"] *= max(left, 0) / p["qty"]
            p["qty"] = e["left"]
            p["net"] += e["pnl"] - e["fee"]
            n_closed += p["qty"] <= 0
    print(f"{len(days)} 天，{len(events)} 条事件，{len(pos)} 个仓位（已平 {n_closed}）")
    for b in bad:
        print("不符：" + b)
    print("校验通过" if not bad else f"共 {len(bad)} 处不符")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
