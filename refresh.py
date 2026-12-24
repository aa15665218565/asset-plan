#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""主仓基金持仓 · 定投滚动账本采集器（个人自用，低频）

定投与在途口径（2026-12-24 用户核对确认）：
  - 表内「定投中」的基金在交易日继续按频率扣款加仓，看板随扣款滚动，不冻结快照
  - 每日定投仅在交易日执行，非交易日不顺延、不补扣；每月定投按表内扣款日扣款
  - 「待确认在途（元）」按用户逐只核对明细锁定，单独列示，不折算份额、不计入已确认份额/市值/盈亏
  - 已确认市值 = 当前市值 − 待确认在途本金；持仓份额/成本/盈亏均只按已确认部分计算
  - 持仓成本严格按用户表内现值手工维护，程序不按单价×份额或市值自动反算
  - 021000 的 400 元为反推值，待 APP 确认前不并入已确认成本
  - 「已暂停定投」「暂停申购」不再加仓，只记录持仓与历史曲线
  - 2026-12-24 用户提供的持仓金额已含当日定投，故账本基线 lastDeductDate=2026-12-24，今日不重复记账

数据源：
  - 新浪财经基金盘中估值 https://hq.sinajs.cn/list=fu_<code>  (需 Referer: finance.sina.com.cn)
  - 腾讯财经指数/官方净值 https://qt.gtimg.cn/q=usNDX, jj<code>

用法：
  python refresh.py                          # 采集行情 + 推进当日扣款 + 生成 data.json / snapshot.csv
  python refresh.py --confirm 021778         # 按最新净值自动把在途折算为已确认份额并冲销在途
  python refresh.py --confirm 021778 55.13 600.00   # 人工回填确认份额与成本，冲销在途
"""
import csv
import datetime as dt
import json
import os
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_JSON = os.path.join(BASE, "data.json")
LEDGER_JSON = os.path.join(BASE, "ledger.json")
SNAPSHOT_CSV = os.path.join(BASE, "snapshot.csv")
LOG_FILE = os.path.join(BASE, "logs", "refresh.log")
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# 元信息来自手机端可维护的 funds_config.json（缺失时回落到内置基线）
from sync_config import load_meta, load_config, sync as sync_funds_config

DEFAULT_META = [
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


def _load_meta():
    cfg = load_config()
    funds = cfg.get("funds")
    if funds:
        return [(str(f["code"]), f.get("name", ""), f.get("channel", "支付宝"),
                 f.get("cls", ""), f.get("userPct", 0)) for f in funds]
    return DEFAULT_META


META = _load_meta()


def fetch(url, referer=None, encoding="utf-8", timeout=15):
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode(encoding, "ignore")


def parse_sina(raw):
    out = {}
    for line in raw.strip().split(";"):
        line = line.strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        code = k.split("_")[-1]
        p = v.strip().strip('"').split(",")
        if len(p) < 7:
            continue
        try:
            out[code] = {
                "quoteName": p[0], "quoteTime": p[1],
                "estNav": float(p[2]), "prevNav": float(p[3]),
                "estPct": float(p[6]), "quoteDate": p[7] if len(p) > 7 else "",
            }
        except ValueError:
            continue
    return out


def parse_tencent_jj(raw):
    out = {}
    for line in raw.strip().split(";"):
        line = line.strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        code = k.split("_")[-1].replace("jj", "")
        p = v.strip().strip('"').split("~")
        if len(p) < 9:
            continue
        try:
            out[code] = {"nav": float(p[5]), "cumNav": float(p[6]),
                         "navChgPct": float(p[7]), "navDate": p[8]}
        except ValueError:
            continue
    return out


def parse_tencent_index(raw):
    if "=" not in raw:
        return None
    p = raw.split("=", 1)[1].strip().strip('"').split("~")
    if len(p) < 33:
        return None
    try:
        return {"name": "纳斯达克100", "symbol": ".NDX", "value": float(p[3]),
                "prevClose": float(p[4]), "change": float(p[31]),
                "changePct": float(p[32]), "time": p[30], "source": "腾讯财经"}
    except ValueError:
        return None


def get_nav(code):
    """确认时取最新净值：腾讯官方净值优先，其次新浪上一期净值"""
    try:
        jj = parse_tencent_jj(fetch("https://qt.gtimg.cn/q=jj" + code, encoding="gbk"))
        if code in jj and jj[code]["nav"] > 0:
            return jj[code]["nav"], "腾讯官方净值 " + jj[code]["navDate"]
    except Exception:
        pass
    try:
        s = parse_sina(fetch("https://hq.sinajs.cn/list=fu_" + code,
                             referer="https://finance.sina.com.cn/", encoding="gbk"))
        if code in s and s[code]["prevNav"] > 0:
            return s[code]["prevNav"], "新浪上一期净值 " + s[code]["quoteDate"]
    except Exception:
        pass
    return None, ""


def is_trade_day(d, holidays):
    """A 股交易日：仅周一至周五且不在节假日表；非交易日不顺延、不补扣"""
    return d.weekday() < 5 and d.strftime("%Y-%m-%d") not in holidays


def next_trade_day(d, holidays):
    x = d + dt.timedelta(days=1)
    while not is_trade_day(x, holidays):
        x += dt.timedelta(days=1)
    return x


def next_deduct(entry, today, holidays):
    rule = entry.get("deductRule")
    if rule not in ("tradeDay", "monthly"):
        return "—"
    if rule == "tradeDay":
        return next_trade_day(today, holidays).strftime("%Y-%m-%d")
    day = int(entry.get("deductDay") or 21)
    for m in range(0, 14):
        y = today.year + (today.month - 1 + m) // 12
        mo = (today.month - 1 + m) % 12 + 1
        try:
            cand = dt.date(y, mo, day)
        except ValueError:
            continue
        if cand > today and is_trade_day(cand, holidays):
            return cand.strftime("%Y-%m-%d")
    return "—"


def load_ledger():
    with open(LEDGER_JSON, encoding="utf-8") as f:
        return json.load(f)


def save_ledger(ledger):
    with open(LEDGER_JSON, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2)


def ledger_log(ledger, level, msg, today):
    ledger.setdefault("log", []).append({"time": today + " " + dt.datetime.now().strftime("%H:%M"),
                                         "level": level, "msg": msg})
    ledger["log"] = ledger["log"][-200:]


def migrate(ledger):
    """兼容旧字段；不做任何成本反算"""
    for e in ledger["holdings"].values():
        if "confirmedMvBase" not in e:
            e["confirmedMvBase"] = round(e["snapshotMv"] - e.get("pendingAmount", 0), 2)
        e.pop("costVerified", None)
        e.setdefault("pendingNote", "")
        e.setdefault("pendingVerified", True)
        e.setdefault("pendingDatesVerified", True)


def advance_deductions(ledger, today_str, today):
    """交易日推进扣款；非交易日直接跳过，不顺延、不补扣"""
    holidays = set(ledger.get("holidays", []))
    if not is_trade_day(today, holidays):
        return [], "非交易日，定投不顺延、不补扣"
    events = []
    for code, e in ledger["holdings"].items():
        rule = e.get("deductRule")
        per = e.get("per", 0)
        if not per or rule not in ("tradeDay", "monthly"):
            continue
        last = e.get("lastDeductDate")
        if rule == "tradeDay":
            if last == today_str or (last is not None and last > today_str):
                continue
            e["pendingAmount"] = round(e.get("pendingAmount", 0) + per, 2)
            e["pendingPeriods"] = e.get("pendingPeriods", 0) + 1
            e.setdefault("pendingDates", []).append(today_str)
            e["lastDeductDate"] = today_str
            events.append("%s 每日定投 +%.2f 元（待确认在途）" % (code, per))
        else:
            day = int(e.get("deductDay") or 21)
            if today.day == day and str(last or "")[:7] != today.strftime("%Y-%m"):
                e["pendingAmount"] = round(e.get("pendingAmount", 0) + per, 2)
                e["pendingPeriods"] = e.get("pendingPeriods", 0) + 1
                e.setdefault("pendingDates", []).append(today_str)
                e["lastDeductDate"] = "%04d-%02d-%02d" % (today.year, today.month, day)
                events.append("%s 每月定投 +%.2f 元（待确认在途）" % (code, per))
    for msg in events:
        ledger_log(ledger, "DEDUCT", msg, today_str)
    if not events:
        ledger_log(ledger, "INFO", "交易日扣款已记账（或今日已扣）", today_str)
    return events, "交易日已推进"


def confirm_pending(ledger, code, shares, cost, today_str):
    """确认入账：在途本金转为已确认份额并并入已确认市值；成本默认加上在途本金（或用户指定值）"""
    if code not in ledger["holdings"]:
        raise SystemExit("未知代码：" + code)
    e = ledger["holdings"][code]
    old = e.get("pendingAmount", 0)
    if old <= 0:
        raise SystemExit(code + " 当前无待确认在途")
    nav, nav_src = get_nav(code)
    auto = shares is None
    if auto:
        if nav is None:
            raise SystemExit("无法获取 %s 净值，请手工传入确认份额与成本" % code)
        add_shares = round(old / nav, 2)
        e["confirmedShares"] = round(e["confirmedShares"] + add_shares, 2)
        e["cost"] = round(e["cost"] + old, 2)
        note = "按 %s %.4f 自动折算 %.2f 份，请与 APP 核对" % (nav_src, nav, add_shares)
    else:
        e["confirmedShares"] = shares
        e["cost"] = cost if cost is not None else e["cost"]
        note = "用户手工回填确认份额与成本"
    e["confirmedMvBase"] = round(e.get("confirmedMvBase", 0) + old, 2)
    e["snapshotMv"] = e["confirmedMvBase"]
    e["pendingAmount"] = 0.0
    e["pendingPeriods"] = 0
    e["pendingDates"] = []
    e["pendingNote"] = "已确认入账：" + note
    e["pendingVerified"] = True
    e["pendingDatesVerified"] = True
    ledger_log(ledger, "CONFIRM", "%s 在途 %.2f 元转已确认；%s；份额 %.2f / 成本 %.2f" % (
        code, old, note, e["confirmedShares"], e["cost"]), today_str)
    save_ledger(ledger)
    print("已确认 %s：并入在途 %.2f 元，当前份额 %.2f / 成本 %.2f（%s）" % (
        code, old, e["confirmedShares"], e["cost"], note))


def load_previous():
    if not os.path.exists(DATA_JSON):
        return {}
    try:
        with open(DATA_JSON, encoding="utf-8") as f:
            d = json.load(f)
        return {h["code"]: h for h in d.get("holdings", [])}
    except Exception:
        return {}


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--confirm":
        ledger = load_ledger()
        migrate(ledger)
        shares = float(sys.argv[3]) if len(sys.argv) >= 4 else None
        cost = float(sys.argv[4]) if len(sys.argv) >= 5 else None
        confirm_pending(ledger, sys.argv[2], shares, cost, dt.datetime.now().strftime("%Y-%m-%d"))
        return

    tz_bj = dt.timezone(dt.timedelta(hours=8))  # 统一按北京时间记录，兼容 GitHub Actions UTC 环境
    now = dt.datetime.now(tz_bj)
    today = now.date()
    today_str = today.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    warnings = []
    META = _load_meta()
    codes = [m[0] for m in META]
    ledger = load_ledger()
    cfg_changes = sync_funds_config(ledger, load_config(), today_str)
    migrate(ledger)
    for c in cfg_changes:
        ledger_log(ledger, "CONFIG", c, today_str)
    holidays = set(ledger.get("holidays", []))
    if not is_trade_day(today, holidays):
        ledger_log(ledger, "SKIP", "非交易日，自动跳过采集与定投，保留上次快照", today_str)
        save_ledger(ledger)
        if os.path.exists(DATA_JSON):
            with open(DATA_JSON, encoding="utf-8") as f:
                d = json.load(f)
            d["meta"]["tradeNote"] = "非交易日，自动跳过采集与定投，保留上次快照"
            with open(DATA_JSON, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
        print("%s 非交易日，自动跳过采集与定投，保留上次快照" % stamp)
        return
    events, trade_note = advance_deductions(ledger, today_str, today)
    save_ledger(ledger)
    prev = load_previous()

    sina = {}
    try:
        url = "https://hq.sinajs.cn/list=" + ",".join("fu_" + c for c in codes)
        sina = parse_sina(fetch(url, referer="https://finance.sina.com.cn/", encoding="gbk"))
    except Exception as e:
        warnings.append("新浪盘中估值接口请求失败：%s" % e)

    tx_nav = {}
    try:
        url = "https://qt.gtimg.cn/q=" + ",".join("jj" + c for c in codes)
        tx_nav = parse_tencent_jj(fetch(url, encoding="gbk"))
    except Exception as e:
        warnings.append("腾讯净值接口请求失败：%s" % e)

    index = None
    try:
        index = parse_tencent_index(fetch("https://qt.gtimg.cn/q=usNDX", encoding="gbk"))
    except Exception as e:
        warnings.append("纳指100行情请求失败：%s" % e)
    if index is None and prev:
        index = (prev.get("__meta") or {}).get("index")
        if index:
            warnings.append("纳指100行情失败，沿用上次快照")

    holdings = []
    stale_cnt = 0
    miss_cnt = 0
    for (code, name, channel, cls, pct) in META:
        e = ledger["holdings"][code]
        s = sina.get(code)
        old = prev.get(code, {})
        official = tx_nav.get(code)
        pending = round(e.get("pendingAmount", 0), 2)
        confirmed_mv_base = e["confirmedMvBase"]
        # 成本严格取账本手工值，绝不按单价×份额或市值反算
        cost = e["cost"]
        rec = {
            "code": code, "name": name, "channel": channel, "shareClass": cls,
            "shares": e["confirmedShares"], "cost": cost,
            "snapshotMv": confirmed_mv_base, "snapshotPct": pct,
            "freq": e["freq"], "per": e["per"], "next": next_deduct(e, today, holidays),
            "status": e["status"],
            "pendingAmount": pending, "pendingPeriods": e.get("pendingPeriods", 0),
            "pendingDates": e.get("pendingDates", []),
            "pendingNote": e.get("pendingNote", ""),
            "pendingVerified": e.get("pendingVerified", True),
            "pendingDatesVerified": e.get("pendingDatesVerified", True),
            "appPnl": e.get("appPnl"),
            "appPct": e.get("appPct"),
            "confirmedMv": confirmed_mv_base,
            "estNav": None, "prevNav": None, "estPct": None, "estTime": None,
            "estMv": None, "officialNav": None, "officialDate": None, "stale": False,
        }
        if official:
            rec["officialNav"] = official["nav"]
            rec["officialDate"] = official["navDate"]
        elif s:
            rec["officialNav"] = s["prevNav"]
            rec["officialDate"] = s["quoteDate"]

        if s and abs(s["estPct"]) < 100:
            rec["estNav"] = s["estNav"]
            rec["prevNav"] = s["prevNav"]
            rec["estPct"] = s["estPct"]
            rec["estTime"] = (s["quoteDate"] + " " + s["quoteTime"]).strip()
            # 在途不计入已确认市值与盈亏，估值仅作用于已确认市值
            rec["estMv"] = round(confirmed_mv_base * (1 + s["estPct"] / 100.0), 2)
            if s["quoteDate"] != today_str:
                rec["stale"] = True
                stale_cnt += 1
        elif old.get("estPct") is not None:
            for k in ("estNav", "prevNav", "estPct", "estTime", "estMv"):
                rec[k] = old.get(k)
            rec["stale"] = True
            stale_cnt += 1
        else:
            miss_cnt += 1
        holdings.append(rec)

    keys = [(h["code"], h["shareClass"]) for h in holdings]
    assert len(keys) == len(set(keys)), "跨渠道去重校验失败"

    est_total_mv = sum(h["estMv"] for h in holdings if h["estMv"] is not None)
    pending_total = sum(h["pendingAmount"] for h in holdings)
    est_covered = sum(1 for h in holdings if h["estMv"] is not None)
    meta = {
        "asOf": stamp,
        "quoteDate": today_str,
        "source": "新浪财经基金盘中估值(fu_) + 腾讯财经指数与官方净值(qt.gtimg.cn)",
        "caliber": "已确认市值 = 当前市值 − 待确认在途；在途本金不折算份额、不计入盈亏；成本按表内现值手工维护，不自动反算；实时=已确认市值×盘中估值涨跌幅（非官方实时净值）",
        "dedupe": "按「基金代码 + 份额类别」去重，27 只无重复",
        "tradeNote": trade_note,
        "deductEvents": events,
        "todayDeductCount": len(events),
        "pendingTotal": pending_total,
        "confirmedCostTotal": round(sum(h["cost"] for h in holdings), 2),
        "confirmedMvTotal": round(sum(h["snapshotMv"] for h in holdings), 2),
        "totalMvIncludingPending": round(est_total_mv + pending_total, 2) if est_covered else None,
        "appPnlTotal": round(sum(h["appPnl"] if h["appPnl"] is not None else h["snapshotMv"] - h["cost"]
                                 for h in holdings), 2),
        "pnlCalcTotal": round(sum(h["snapshotMv"] for h in holdings) - sum(h["cost"] for h in holdings), 2),
        "pnlDiffNote": "021778 成本按交易记录已确认本金 400.00；APP 收益 -2.75 与算术 -2.73 差 0.02 为净值时点尾差",
        "pendingUnverified": [h["code"] + "(" + format(h["pendingAmount"], ".2f") + ")" for h in holdings
                              if not h["pendingVerified"] and h["pendingAmount"] > 0],
        "requirePasscode": ledger.get("requirePasscode", True),
        "passcodeHash": ledger.get("passcodeHash", ""),
        "status": "ok" if not warnings else "partial",
        "warnings": warnings,
        "staleCount": stale_cnt,
        "missingCount": miss_cnt,
        "estimateCoverage": est_covered,
        "index": index,
    }
    payload = {"meta": meta, "holdings": holdings}

    with open(DATA_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    with open(SNAPSHOT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["代码", "基金名称", "渠道", "份额类别", "已确认份额", "持仓成本(元)", "已确认市值(元)",
                    "收盘持仓收益率(%)", "定投频率", "每期(元)", "下期扣款", "状态",
                    "待确认在途(元)", "在途期数", "在途扣款日", "在途备注", "盘中估算净值", "上一期净值",
                    "估算涨跌(%)", "估算时间", "实时已确认估算市值(元)", "官方最新净值", "官方净值日期", "是否沿用旧值",
                    "APP页面盈亏(元)", "APP页面收益率(%)"])
        for h in holdings:
            w.writerow([h["code"], h["name"], h["channel"], h["shareClass"], h["shares"], h["cost"],
                        h["snapshotMv"], h["snapshotPct"], h["freq"], h["per"], h["next"], h["status"],
                        h["pendingAmount"], h["pendingPeriods"], "/".join(h["pendingDates"]) or "—",
                        h["pendingNote"] or "—",
                        h["estNav"] if h["estNav"] is not None else "—",
                        h["prevNav"] if h["prevNav"] is not None else "—",
                        h["estPct"] if h["estPct"] is not None else "—",
                        h["estTime"] or "—", h["estMv"] if h["estMv"] is not None else "—",
                        h["officialNav"] if h["officialNav"] is not None else "—",
                        h["officialDate"] or "—", "是" if h["stale"] else "否",
                        h["appPnl"] if h["appPnl"] is not None else "—",
                        h["appPct"] if h["appPct"] is not None else "—"])

    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write("[%s] status=%s sina=%d jj=%d index=%s stale=%d missing=%d pending=%.2f deduct=%d warnings=%s\n" % (
            stamp, meta["status"], len(sina), len(tx_nav),
            (index["changePct"] if index else "None"), stale_cnt, miss_cnt,
            pending_total, len(events), "; ".join(warnings)))

    print("采集完成 %s | %s | 估值覆盖 %d/27 | 沿用旧值 %d | 缺失 %d" % (
        stamp, trade_note, est_covered, stale_cnt, miss_cnt))
    if events:
        print("新增在途扣款 %d 笔：" % len(events), "；".join(events))
    print("待确认在途合计 %.2f 元（13 只，不计入已确认份额与盈亏）" % pending_total)
    if index:
        print("纳指100 %.2f (%+.2f%%) 时间 %s" % (index["value"], index["changePct"], index["time"]))
    print("已确认实时估算市值 %s 元 + 在途 %.2f 元 = 含在途总市值 %s 元" % (
        format(est_total_mv, ".2f") if est_covered else "—", pending_total,
        format(est_total_mv + pending_total, ".2f") if est_covered else "—"))
    for w in warnings:
        print("警告:", w)


if __name__ == "__main__":
    main()
