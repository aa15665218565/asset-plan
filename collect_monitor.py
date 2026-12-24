#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QDII + 红利定投监控看板 · 真实公开行情采集器

口径：
  - 真实数据来源：ledger.json（用户人工核对的份额/成本/在途/定投计划）
                 + 新浪盘中估值 fu_<code> + 腾讯官方净值 jj<code> + 腾讯指数行情
  - 公开接口无法获取：费率、单日申购限额、实际剩余额度、确认份额与成本订正
    → 统一标【无法自动获取，请人工复核】，不编造
  - 非交易日自动跳过，保留上次快照并标「非交易日，未更新」
  - 与 27 只主仓看板共用同一前端口令哈希与北京时间口径
"""
import datetime as dt
import json
import os
import re
import sys

import refresh as core

BASE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(BASE, "ledger.json")
MONITOR_JSON = os.path.join(BASE, "monitor.json")
MONITOR_TPL = os.path.join(BASE, "monitor_template.html")
MONITOR_HTML = os.path.join(BASE, "monitor.html")

FUND_NOTES = "真实持仓与定投计划；费率/限额需人工复核"
MANUAL = "【无法自动获取，请人工复核】"


def fetch_gold():
    """积存金参考金价：新浪沪金99（元/克）实时 + 历史收盘（近一月对比）"""
    item = {"name": "积存金金价", "code": "沪金99", "unit": "元/克"}
    try:
        raw = core.fetch("https://hq.sinajs.cn/list=gds_AU9999",
                         referer="https://finance.sina.com.cn/", encoding="gbk")
        m = re.search(r'"([^"]*)"', raw)
        p = m.group(1).split(",") if m else []
        if len(p) < 14:
            return None
        price = float(p[0]); prev = float(p[7])
        day = p[12]; t = p[6]
        item["value"] = round(price, 2)
        item["prevClose"] = round(prev, 2)
        item["changePct"] = round((price / prev - 1) * 100, 2) if prev else 0.0
        item["quoteTime"] = day + " " + t
    except Exception:
        return None
    # 近一月：优先东财沪金99历史，失败退回新浪沪金主力日线
    target = (dt.date.fromisoformat(day) - dt.timedelta(days=30)).isoformat()
    rows = []
    try:
        raw = core.fetch("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=118.AU9999"
                         "&ut=fa5fd1943c7b386f172d6893dbfba10b&fields1=f1,f2,f3&fields2=f51,f53"
                         "&klt=101&fqt=0&end=20500101&lmt=45", referer="https://quote.eastmoney.com/")
        for k in json.loads(raw)["data"]["klines"]:
            a, b = k.split(",")[:2]
            rows.append((a, float(b)))
    except Exception:
        try:
            raw = core.fetch("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
                             "InnerFuturesNewService.getDailyKLine?symbol=AU0",
                             referer="https://finance.sina.com.cn/")
            m = re.search(r"\[.*\]", raw, re.S)
            for x in json.loads(m.group(0))[-80:]:
                rows.append((x["d"], float(x["c"])))
        except Exception:
            rows = []
    base = None
    for d0, c0 in rows:
        if d0 <= target:
            base = (d0, c0)
    if base:
        item["monthAgo"] = round(base[1], 2)
        item["monthAgoDate"] = base[0]
        item["monthChangePct"] = round((price / base[1] - 1) * 100, 2)
    return item


def _ref_date(quote_time, fallback_day):
    """把行情时间转成 YYYY-MM-DD"""
    qt = str(quote_time or "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", qt)
    if m:
        return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
    m = re.match(r"(\d{4})(\d{2})(\d{2})", qt)
    if m:
        return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
    return fallback_day


def attach_month_change(item, hist_code, fallback_day):
    """用腾讯日线补「较上月」：取行情日往前 30 天当日或之前最近一个交易日收盘"""
    try:
        raw = core.fetch("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
                         + hist_code + ",day,,,40,qfq", referer="https://gu.qq.com/")
        d = json.loads(raw)["data"]
        node = d.get(hist_code) or next(iter(d.values()))
        rows = node.get("day") or node.get("qfqday") or []
        if not rows:
            return
        ref = dt.date.fromisoformat(_ref_date(item.get("quoteTime"), fallback_day))
        target = (ref - dt.timedelta(days=30)).isoformat()
        base_day, base_close = None, None
        for row in rows:
            if row[0] <= target:
                base_day, base_close = row[0], float(row[2])
        if base_close:
            item["monthAgo"] = round(base_close, 2)
            item["monthAgoDate"] = base_day
            item["monthChangePct"] = round((float(item["value"]) / base_close - 1) * 100, 2)
    except Exception:
        return


def fetch_indexes():
    """大盘概览：纳指100 / 标普500 / 红利指数 / 积存金金价 / 中证红利 / 沪深300 / 上证指数 / 中证500 / 创业板指"""
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")
    specs = [("usNDX", "us.NDX", "纳斯达克100"), ("us.INX", "us.INX", "标普500"),
             ("sh000015", "sh000015", "红利指数")]
    domestic = [("sh000922", "sh000922", "中证红利"), ("sh000300", "sh000300", "沪深300"),
                ("sh000001", "sh000001", "上证指数"), ("sh000905", "sh000905", "中证500"),
                ("sz399006", "sz399006", "创业板指")]
    def quote(code, hist, name):
        try:
            raw = core.fetch("https://qt.gtimg.cn/q=" + code, encoding="gbk")
            p = raw.split("~") if "~" in raw else []
            if len(p) > 32:
                item = {"name": name, "code": p[1] or code,
                        "value": float(p[3]), "changePct": float(p[32]),
                        "quoteTime": p[30]}
                attach_month_change(item, hist, today)
                return item
        except Exception:
            return None
    out = []
    for code, hist, name in specs:
        q = quote(code, hist, name)
        if q:
            out.append(q)
    gold = fetch_gold()
    if gold:
        out.append(gold)
    for code, hist, name in domestic:
        q = quote(code, hist, name)
        if q:
            out.append(q)
    return out


def group_of(name, code):
    if "标普" in name:
        return "场外标普500"
    if "红利" in name or "低波" in name:
        return "低波红利"
    if "纳指" in name or "纳斯达克" in name:
        return "场外纳斯达克100"
    return "其他QDII"


def build_monitor(ledger, sina, tx_nav, index_list, now, warnings, events, trade_note):
    tz_bj = dt.timezone(dt.timedelta(hours=8))
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    today_str = now.strftime("%Y-%m-%d")
    holidays = set(ledger.get("holidays", []))
    holdings = ledger["holdings"]

    groups = {}
    daily_total = 0
    agency_daily = 0
    direct_daily = 0
    main_items = []
    monthly_total = 0
    for code, name, channel, cls, _pct in core.META:
        e = holdings[code]
        s = sina.get(code)
        off = tx_nav.get(code)
        chg = s["estPct"] if s is not None else None
        is_direct = channel.endswith("直销")
        per = e.get("per", 0)
        freq = e.get("freq", "—")
        if e.get("status") == "定投中" and per:
            if freq == "每日":
                daily_total += per
                if is_direct:
                    direct_daily += per
                else:
                    agency_daily += per
                main_items.append({"fund": name, "amount": per, "todayDeduct": True,
                                   "gradient": "每日定投 · 交易日执行，非交易日不顺延 · 在途 "
                                               + format(e.get("pendingAmount", 0), ".2f") + " 元"})
            else:
                monthly_total += per
                main_items.append({"fund": name, "amount": per,
                                   "todayDeduct": int(e.get("deductDay") or 21) == now.day,
                                   "gradient": "每月定投 · 扣款日 " + str(e.get("deductDay") or 21)
                                               + " 日 · 在途 " + format(e.get("pendingAmount", 0), ".2f") + " 元"})
        f = {
            "name": name, "code": code, "share": cls,
            "feeA": None, "feeC": None, "feeOther": None,
            "maxDaily": (str(per) + "元/" + ("日" if freq == "每日" else "月")) if per else "已暂停",
            "channel": channel, "channelMark": "直" if is_direct else "代",
            "shared": "仅直销" if is_direct else "仅代销",
            "limitPublic": MANUAL, "limitRemaining": MANUAL,
            "changePct": chg, "strategy": "主仓·长期吃息",
            "account": "main", "planAmount": per,
            "estNav": s["estNav"] if s is not None else None,
            "officialNav": off["nav"] if off is not None else (s["prevNav"] if s is not None else None),
            "confirmedMv": e.get("confirmedMvBase"),
            "pendingAmount": e.get("pendingAmount", 0),
            "status": e.get("status"),
        }
        groups.setdefault(group_of(name, code), []).append(f)

    group_order = ["场外纳斯达克100", "场外标普500", "低波红利", "其他QDII"]
    out_groups = []
    for g in group_order:
        if g not in groups:
            continue
        fs = groups[g]
        dsum = sum(x["planAmount"] for x in fs if x["status"] == "定投中" and x["maxDaily"].endswith("元/日"))
        out_groups.append({
            "title": g, "note": FUND_NOTES, "funds": fs,
            "total": {"all": dsum, "agency": sum(x["planAmount"] for x in fs
                                                 if x["status"] == "定投中" and x["channelMark"] == "代"
                                                 and x["maxDaily"].endswith("元/日")),
                      "direct": sum(x["planAmount"] for x in fs
                                    if x["status"] == "定投中" and x["channelMark"] == "直"
                                    and x["maxDaily"].endswith("元/日"))},
        })

    monthly_days = sorted({int(e.get("deductDay") or 21) for e in holdings.values()
                           if e.get("status") == "定投中" and e.get("freq") == "每月" and e.get("per")})
    monthly_today = sum(e.get("per", 0) for e in holdings.values()
                        if e.get("status") == "定投中" and e.get("freq") == "每月"
                        and e.get("per") and int(e.get("deductDay") or 21) == now.day)
    today_amount = daily_total + monthly_today
    has_deduct = today_amount > 0
    log = [{"time": stamp, "level": "INFO", "msg": "真实公开行情采集完成：" + trade_note}]
    for ev in events:
        log.append({"time": stamp, "level": "DEDUCT", "msg": ev})
    for w in warnings:
        log.append({"time": stamp, "level": "ERROR", "msg": w})

    cum_confirmed = round(sum(float(e.get("cost") or 0) for e in holdings.values()), 2)
    cum_pending = round(sum(float(e.get("pendingAmount") or 0) for e in holdings.values()), 2)
    meta = {
        "isTestData": False,
        "cumulativeInvested": round(cum_confirmed + cum_pending, 2),
        "cumulativeConfirmedCost": cum_confirmed,
        "cumulativePending": cum_pending,
        "requirePasscode": ledger.get("requirePasscode", True),
        "passcodeHash": ledger.get("passcodeHash", ""),
        "updatedAt": stamp,
        "tradeDay": True,
        "todayIsInvestDay": has_deduct,
        "collectStatus": "ok" if not warnings else "partial",
        "collectNote": "真实公开行情（新浪估值 + 腾讯净值/指数）；费率、限额、确认份额与成本需人工复核",
        "frequencyNote": "交易日 9:20、14:00（北京时间）后台自动采集；非交易日自动跳过；页面 60 秒刷新仅重读快照",
        "snapshotLabel": "真实快照 · " + today_str,
        "asOf": stamp,
    }
    return {
        "meta": meta,
        "market": index_list,
        "groups": out_groups,
        "plans": {
            "main": {
                "name": "主账户 · 长期养老底仓定投（真实计划）",
                "isInvestDay": has_deduct,
                "totalAmount": today_amount,
                "todayAmount": today_amount,
                "dailyAmount": daily_total,
                "monthlyAmount": monthly_total,
                "monthlyDays": monthly_days,
                "rule": "每日定投仅交易日扣款、不顺延；每月按扣款日；长期持有吃股息，不赚价差",
                "items": main_items,
                "takeProfit": "不设常规止盈线；退出只看分红逻辑是否破坏",
                "distanceText": "每日定投 " + str(daily_total) + " 元/交易日 + 每月定投 "
                                + str(monthly_total) + " 元（两笔红利，每月 "
                                + "/".join(str(d) for d in monthly_days) + " 日）",
            },
            "wife": {
                "name": "妻子账户 · 微笑曲线波段仓（待补充真实计划）",
                "isInvestDay": False,
                "totalAmount": 0,
                "rule": "【待用户提供真实基金清单、金额与梯度规则】当前不填虚构数据",
                "items": [],
                "takeProfit": "—",
                "distanceText": "—",
                "restart": "—",
            },
        },
        "notices": [
            "QDII 存在净值时差：扣款日 ≠ 确认日 ≠ 成交净值日（常见 T+2），叠加美股时差与汇率波动，页面估值仅供参考。",
            "费率、公示单日申购限额、实际剩余额度公开接口无法获取，统一标【无法自动获取，请人工复核】；妻子账户真实计划待补充。",
            "份额、成本、在途、确认入账维持用户核对后人工回填；每日定投在途按交易日自动累加，确认后可用 refresh.py --confirm 冲销。",
            "非交易日自动跳过采集与定投校验，保留上次快照；本页与前端口令仅防误看，公网链接无强鉴权。",
        ],
        "log": log,
    }


def main():
    tz_bj = dt.timezone(dt.timedelta(hours=8))
    now = dt.datetime.now(tz_bj)
    today_str = now.strftime("%Y-%m-%d")
    ledger = core.load_ledger()
    core.migrate(ledger)
    holidays = set(ledger.get("holidays", []))

    # 非交易日：保留上次快照，仅追加一条 SKIP 记录
    if not core.is_trade_day(now.date(), holidays):
        if os.path.exists(MONITOR_JSON):
            with open(MONITOR_JSON, encoding="utf-8") as f:
                d = json.load(f)
            d["meta"]["tradeDay"] = False
            d["meta"]["todayIsInvestDay"] = False
            d["meta"]["collectStatus"] = "skip"
            d["meta"]["frequencyNote"] = "非交易日，未更新；保留上次快照"
            d.setdefault("log", []).append({"time": now.strftime("%Y-%m-%d %H:%M:%S"),
                                            "level": "SKIP", "msg": "非交易日，自动跳过采集与定投校验"})
            d["log"] = d["log"][-60:]
            with open(MONITOR_JSON, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
        print("非交易日，监控看板跳过采集，保留上次快照")
        return

    events, trade_note = core.advance_deductions(ledger, today_str, now.date())
    core.save_ledger(ledger)
    warnings = []
    sina = {}
    try:
        sina = core.parse_sina(core.fetch("https://hq.sinajs.cn/list=" +
                                          ",".join("fu_" + m[0] for m in core.META),
                                          referer="https://finance.sina.com.cn/", encoding="gbk"))
    except Exception as e:
        warnings.append("新浪盘中估值请求失败：%s" % e)
    tx_nav = {}
    try:
        tx_nav = core.parse_tencent_jj(core.fetch("https://qt.gtimg.cn/q=" +
                                                  ",".join("jj" + m[0] for m in core.META),
                                                  encoding="gbk"))
    except Exception as e:
        warnings.append("腾讯净值请求失败：%s" % e)
    index_list = fetch_indexes()
    if not index_list:
        warnings.append("指数行情请求失败")

    payload = build_monitor(ledger, sina, tx_nav, index_list, now, warnings, events, trade_note)
    with open(MONITOR_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print("监控看板采集完成 %s | 指数 %d | 估值 %d/27 | 新增在途 %d 笔 | 警告 %d" % (
        payload["meta"]["updatedAt"], len(index_list), len(sina), len(events), len(warnings)))


if __name__ == "__main__":
    main()
