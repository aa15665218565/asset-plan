#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把手机端维护的 funds_config.json 同步进 ledger.json（幂等，不反算成本）

可编辑字段：名称/渠道/份额类别/状态/定投频率/每期金额/扣款日/确认时效/
            已确认份额/已确认成本/当前市值(含在途)/待确认在途/在途笔数/在途备注/APP盈亏
运行时字段（lastDeductDate / pendingDates / log / pendingVerified 等）予以保留。
"""
import datetime as dt
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_JSON = os.path.join(BASE, "funds_config.json")

EDITABLE = (
    "name", "channel", "cls", "status", "freq", "per", "deductDay",
    "confirmT", "cost", "pendingAmount", "pendingPeriods", "pendingNote",
    "appPnl", "appPct", "costSource", "userPct",
)


def load_config():
    if not os.path.exists(CONFIG_JSON):
        return {"version": 1, "funds": []}
    with open(CONFIG_JSON, encoding="utf-8") as f:
        return json.load(f)


def load_meta():
    """供 refresh.py / collect_monitor.py 使用的动态 META"""
    default = [
        ("021778", "广发纳指100ETF联接(QDII)人民币F", "广发直销", "F", -1.38),
        ("021000", "南方纳斯达克100指数发起(QDII)I", "南方直销", "I", 0.00),
        ("017436", "华宝纳斯达克精选股票发起式(QDII)A", "支付宝", "A", 3.98),
        ("019173", "摩根纳斯达克100指数(QDII)人民币C", "支付宝", "C", 3.69),
        ("019172", "摩根纳斯达克100指数(QDII)人民币A", "支付宝", "A", 2.65),
        ("019305", "摩根标普500指数(QDII)人民币C", "支付宝", "C", 1.43),
        ("017641", "摩根标普500指数(QDII)人民币A", "支付宝", "A", 1.31),
        ("006479", "广发纳指100ETF联接人民币(QDII)C", "支付宝", "C", 3.62),
        ("001092", "广发生物科技指数人民币(QDII)A", "支付宝", "A", 0.43),
        ("270042", "广发纳指100ETF联接人民币(QDII)A", "支付宝", "A", -0.89),
        ("016470", "广发生物科技指数人民币(QDII)C", "支付宝", "C", -0.94),
        ("019737", "宝盈纳斯达克100指数发起(QDII)C人民币", "支付宝", "C", 3.60),
        ("019736", "宝盈纳斯达克100指数发起(QDII)A人民币", "支付宝", "A", 2.36),
        ("012752", "建信纳斯达克100指数(QDII)C人民币", "支付宝", "C", 3.60),
        ("539001", "建信纳斯达克100指数(QDII)A人民币", "支付宝", "A", 2.35),
        ("022525", "天弘纳斯达克100指数发起(QDII)D", "支付宝", "D", 2.95),
        ("021561", "天弘中证央企红利50指数发起A", "支付宝", "A", 1.07),
        ("008114", "天弘中证红利低波动100ETF联接A", "支付宝", "A", 0.53),
        ("008971", "大成纳斯达克100ETF联接(QDII)C", "支付宝", "C", 2.78),
        ("000834", "大成纳斯达克100ETF联接(QDII)A", "支付宝", "A", 2.29),
        ("008401", "大成标普500等权重指数(QDII)C人民币", "支付宝", "C", -0.01),
        ("096001", "大成标普500等权重指数(QDII)A人民币", "支付宝", "A", -0.15),
        ("016452", "南方纳斯达克100指数发起(QDII)A", "支付宝", "A", 2.16),
        ("016453", "南方纳斯达克100指数发起(QDII)C", "支付宝", "C", 2.63),
        ("160213", "国泰纳斯达克100指数(LOF)", "支付宝", "LOF", -0.68),
        ("019441", "万家纳斯达克100指数发起式(QDII)A", "支付宝", "A", 2.34),
        ("019524", "华泰柏瑞纳斯达克100ETF发起式联接(QDII)A", "支付宝", "A", 2.11),
    ]
    cfg = load_config()
    funds = cfg.get("funds")
    if not funds:
        return default
    return [(str(f["code"]), f.get("name", ""), f.get("channel", "支付宝"),
             f.get("cls", ""), f.get("userPct", 0)) for f in funds]


def _deduct_rule(f):
    status = f.get("status", "定投中")
    freq = f.get("freq", "每日")
    explicit = f.get("deductRule")
    if status != "定投中" or not f.get("per"):
        return "none"
    if explicit in ("tradeDay", "monthly"):
        return explicit
    return "tradeDay" if freq == "每日" else ("monthly" if freq == "每月" else "none")


def sync(ledger, cfg=None, today_str=None):
    """把配置同步到账本；返回变更说明列表"""
    cfg = cfg or load_config()
    today_str = today_str or dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")
    holdings = ledger.setdefault("holdings", {})
    changes = []
    cfg_map = {str(f["code"]): f for f in cfg.get("funds", []) if str(f.get("code", "")).strip()}

    for code, f in cfg_map.items():
        if code not in holdings:
            shares = float(f.get("shares") or 0)
            snapshot_mv = float(f.get("snapshotMv") or 0)
            pending = float(f.get("pendingAmount") or 0)
            holdings[code] = {
                "status": f.get("status", "定投中"),
                "freq": f.get("freq", "每日"),
                "per": float(f.get("per") or 0),
                "deductRule": _deduct_rule(f),
                "deductDay": f.get("deductDay"),
                "confirmT": f.get("confirmT", "T+2"),
                "lastDeductDate": today_str,  # 新增当天不重复推进扣款
                "pendingAmount": pending,
                "pendingPeriods": int(f.get("pendingPeriods") or 0),
                "pendingDates": [],
                "pendingNote": f.get("pendingNote", ""),
                "pendingVerified": True,
                "pendingDatesVerified": True,
                "confirmedShares": shares,
                "cost": float(f.get("cost") or 0),
                "snapshotMv": snapshot_mv,
                "confirmedMvBase": round(snapshot_mv - pending, 2),
                "costSource": f.get("costSource", "用户手工维护"),
                "userPct": f.get("userPct", 0),
                "source": "funds_config.json",
            }
            if f.get("appPnl") is not None:
                holdings[code]["appPnl"] = float(f["appPnl"])
            if f.get("appPct") is not None:
                holdings[code]["appPct"] = float(f["appPct"])
            changes.append("新增基金 %s %s" % (code, f.get("name", "")))
            continue

        e = holdings[code]
        before = (e.get("status"), e.get("per"), e.get("deductDay"), e.get("cost"),
                  e.get("pendingAmount"), e.get("snapshotMv"), e.get("confirmedShares"))
        for k in EDITABLE:
            if k in f:
                e[k] = f[k]
        e["deductRule"] = _deduct_rule(f)
        e["confirmedShares"] = float(f.get("shares", e.get("confirmedShares", 0)) or 0)
        e["snapshotMv"] = float(f.get("snapshotMv", e.get("snapshotMv", 0)) or 0)
        e["pendingAmount"] = float(f.get("pendingAmount", e.get("pendingAmount", 0)) or 0)
        e["confirmedMvBase"] = round(e["snapshotMv"] - e["pendingAmount"], 2)
        if f.get("appPnl") is None:
            e.pop("appPnl", None)
        if f.get("appPct") is None:
            e.pop("appPct", None)
        after = (e.get("status"), e.get("per"), e.get("deductDay"), e.get("cost"),
                 e.get("pendingAmount"), e.get("snapshotMv"), e.get("confirmedShares"))
        if before != after:
            changes.append("更新 %s %s" % (code, f.get("name", "")))

    for code in list(holdings.keys()):
        if code not in cfg_map:
            del holdings[code]
            changes.append("移除基金 %s" % code)

    ledger["lastConfigSync"] = today_str
    return changes
