#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""市场 + 高股息观察池 / 模拟仓监控看板 · 公开行情采集器

数据口径（全部为公开行情，不编造）：
  - 大盘指数：腾讯 qt.gtimg.cn（A股/港股/美股指数）+ 新浪 hq.sinajs.cn（日经/欧股/越南/印度/韩国、外盘商品）
  - 较上月：腾讯日线 web.ifzq.gtimg.cn，取行情日往前 30 天最近收盘为基准
  - 高股息观察池：watchlist.json（来自 高股息观察池.xlsx 的档位）+ 腾讯 A 股实时行情
  - 模拟仓：sim_portfolio.json（模拟建仓台账）+ 同上实时行情，算浮动盈亏与股息率
  - 基金明细不再在本页展示（避免与主仓看板重复）
  - 非交易日自动跳过，保留上次快照并标「非交易日，未更新」
"""
import datetime as dt
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import refresh as core

BASE = os.path.dirname(os.path.abspath(__file__))
MONITOR_JSON = os.path.join(BASE, "monitor.json")
WATCHLIST = os.path.join(BASE, "watchlist.json")
SIM = os.path.join(BASE, "sim_portfolio.json")

TZ_BJ = dt.timezone(dt.timedelta(hours=8))


# ---------------------------------------------------------------- 工具
def _ref_date(quote_time, fallback_day):
    """把行情时间转成 YYYY-MM-DD（兼容 2026/12/24、2026-12-24、20261224）"""
    qt = str(quote_time or "")
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", qt)
    if m:
        return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"(\d{4})(\d{2})(\d{2})", qt)
    if m:
        return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
    return fallback_day


# 各标的的历史日线来源（未列出的默认腾讯 kline）
#   tx       腾讯日线；sina_cn 新浪 A 股指数；sina_gi 新浪全球指数；sina_hf 新浪外盘期货
HIST_SRC = {
    "bj899050": ("sina_cn", "bj899050"),
    "znb_NKY": ("sina_gi", "NKY"), "znb_DAX": ("sina_gi", "DAX"),
    "znb_CAC": ("sina_gi", "CAC"), "znb_FTSE": ("sina_gi", "UKX"),
    "znb_VN30": ("sina_gi", "VN30"), "znb_SENSEX": ("sina_gi", "SENSEX"),
    "znb_KOSPI": ("sina_gi", "KOSPI"),
    "hf_GC": ("sina_hf", "GC"), "hf_SI": ("sina_hf", "SI"), "hf_CL": ("sina_hf", "CL"),
}


def fetch_history(src, code, limit=45):
    """取历史日线，返回按日期升序的 [(YYYY-MM-DD, close)]"""
    rows = []
    if src == "tx":
        raw = core.fetch("https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param="
                         + code + ",day,,," + str(limit), referer="https://gu.qq.com/")
        d = json.loads(raw)["data"]
        node = d.get(code) or next(iter(d.values()))
        for x in (node.get("day") or node.get("qfqday") or []):
            if len(x) > 2 and x[0] and x[2]:
                rows.append((x[0][:10], float(x[2])))
    elif src == "sina_cn":
        raw = core.fetch("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                         "CN_MarketData.getKLineData?symbol=" + code + "&scale=240&ma=no&datalen=" + str(limit),
                         referer="https://finance.sina.com.cn/")
        for x in json.loads(raw) or []:
            rows.append((str(x["day"])[:10], float(x["close"])))
    elif src == "sina_gi":
        raw = core.fetch("https://gi.finance.sina.com.cn/hq/daily?symbol=" + code
                         + "&num=" + str(limit), referer="https://finance.sina.com.cn/")
        for x in ((json.loads(raw).get("result") or {}).get("data") or []):
            if x.get("d") and x.get("c"):
                rows.append((str(x["d"])[:10], float(x["c"])))
    elif src == "sina_hf":
        raw = core.fetch("https://stock.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
                         "GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=" + code,
                         referer="https://finance.sina.com.cn/")
        m = re.search(r"\[.*\]", raw, re.S)
        for x in (json.loads(m.group(0))[-limit:] if m else []):
            if x.get("date") and x.get("close"):
                rows.append((str(x["date"])[:10], float(x["close"])))
    rows.sort(key=lambda t: t[0])
    return rows


def attach_history(item, code, fallback_day):
    """补「较上月」与近一月走势 spark：基准取行情日往前 30 天当日或之前最近收盘"""
    try:
        src, hcode = HIST_SRC.get(code, ("tx", code))
        rows = fetch_history(src, hcode, 45)
        if not rows:
            return
        cur = float(item["value"])
        ref = dt.date.fromisoformat(_ref_date(item.get("quoteTime"), fallback_day))
        ref_s = ref.isoformat()
        target = (ref - dt.timedelta(days=30)).isoformat()
        base_day, base_close = None, None
        for d0, c0 in rows:
            if d0 <= target:
                base_day, base_close = d0, c0
        if base_close:
            item["monthAgo"] = round(base_close, 2)
            item["monthAgoDate"] = base_day
            item["monthChangePct"] = round((cur / base_close - 1) * 100, 2)
        # 近一月曲线：最近 22 个交易日，末端对齐最新价
        ser = [c for d0, c in rows if d0 <= ref_s][-22:]
        if ser:
            if rows[-1][0] == ref_s or abs(cur - ser[-1]) / max(cur, 1e-9) < 0.02:
                ser[-1] = cur
            else:
                ser.append(cur)
        if len(ser) >= 2:
            item["spark"] = [round(x, 2) for x in ser]
    except Exception:
        return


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
    rows.sort(key=lambda t: t[0])
    ser = [c for d0, c in rows if d0 <= day][-22:]
    if ser:
        if rows[-1][0] == day or abs(price - ser[-1]) / max(price, 1e-9) < 0.02:
            ser[-1] = price
        else:
            ser.append(price)
    if len(ser) >= 2:
        item["spark"] = [round(x, 2) for x in ser]
    return item


# ---------------------------------------------------------------- 行情
def fetch_tencent_quotes(codes):
    """批量取腾讯行情，返回 {code: {name, price, changePct, quoteTime}}"""
    out = {}
    if not codes:
        return out
    raw = core.fetch("https://qt.gtimg.cn/q=" + ",".join(codes), encoding="gbk")
    for line in raw.split(";"):
        if "=" not in line or '="' not in line:
            continue
        key = line.split("=")[0].strip().replace("v_", "")
        p = line.split('="', 1)[1].split("~")
        if len(p) > 32 and p[3]:
            try:
                out[key] = {"name": p[1], "price": float(p[3]),
                            "changePct": float(p[32]), "quoteTime": p[30]}
            except ValueError:
                continue
    return out


def fetch_sina_znb(symbols):
    """新浪全球指数：znb_XXX（日经/德国/法国/英国/越南/印度/韩国）"""
    out = {}
    if not symbols:
        return out
    raw = core.fetch("https://hq.sinajs.cn/list=" + ",".join(s for _, s in symbols),
                     referer="https://finance.sina.com.cn/", encoding="gbk")
    for name, sym in symbols:
        m = re.search(r"hq_str_" + re.escape(sym) + r'="([^"]*)"', raw)
        if not m or not m.group(1):
            continue
        p = m.group(1).split(",")
        if len(p) < 4:
            continue
        try:
            val = float(p[1]); pct = float(p[3])
        except ValueError:
            continue
        qt = ""
        if len(p) > 7 and p[6] and p[7]:
            qt = p[6] + " " + p[7]
        out[sym] = {"name": name, "price": val, "changePct": pct, "quoteTime": qt}
    return out


def fetch_sina_hf(symbols):
    """新浪外盘期货：纽约黄金/白银、NYMEX原油"""
    out = {}
    if not symbols:
        return out
    raw = core.fetch("https://hq.sinajs.cn/list=" + ",".join(s for _, s in symbols),
                     referer="https://finance.sina.com.cn/", encoding="gbk")
    for name, sym in symbols:
        m = re.search(r"hq_str_" + re.escape(sym) + r'="([^"]*)"', raw)
        if not m or not m.group(1):
            continue
        p = m.group(1).split(",")
        if len(p) < 14:
            continue
        try:
            price = float(p[0]); prev = float(p[7])
        except ValueError:
            continue
        qt = (p[12] + " " + p[6]) if p[12] else ""
        out[sym] = {"name": name, "price": price,
                    "changePct": round((price / prev - 1) * 100, 2) if prev else 0.0,
                    "quoteTime": qt}
    return out


# 腾讯行情分组配置：(代码, 名称, 是否补「较上月」)
MARKET_GROUPS = [
    ("美股（QDII 可买）", [
        ("us.NDX", "纳斯达克100", True), ("us.INX", "标普500", True),
        ("us.DJI", "道琼斯", True), ("us.HXC", "纳斯达克中国金龙", True),
    ]),
    ("A股宽基", [
        ("sh000001", "上证指数", True), ("sz399001", "深证成指", True),
        ("sz399006", "创业板指", True), ("sh000688", "科创50", True),
        ("bj899050", "北证50", True), ("sh000016", "上证50", True),
        ("sh000300", "沪深300", True), ("sh000510", "中证A500", True),
        ("sh000905", "中证500", True), ("sh000852", "中证1000", True),
    ]),
    ("红利与价值", [
        ("sh000015", "红利指数", True), ("sh000922", "中证红利", True),
        ("sz399324", "深证红利", True), ("sh000825", "央企红利", True),
    ]),
    ("行业主题（A股ETF可买）", [
        ("sh000685", "科创芯片", True), ("sz399363", "国证算力", True),
        ("sh000998", "中证TMT", True), ("sz399967", "中证军工", True),
        ("sz399933", "中证医药", True), ("sz399989", "中证医疗", True),
        ("sh000932", "中证消费", True), ("sz399997", "中证白酒", True),
        ("sz399986", "中证银行", True), ("sz399975", "证券公司", True),
        ("sz399976", "CS新能车", True), ("sz399808", "中证新能", True),
        ("sh000827", "中证环保", True), ("sz399971", "中证传媒", True),
    ]),
    ("港股", [
        ("hkHSI", "恒生指数", True), ("hkHSTECH", "恒生科技", True),
        ("hkHSCEI", "恒生国企指数", True),
    ]),
    ("全球其他市场（QDII 可买）", []),
]

SINA_ZNB = [("日经225", "znb_NKY"), ("德国DAX40", "znb_DAX"), ("法国CAC40", "znb_CAC"),
            ("英国富时100", "znb_FTSE"), ("越南VN30", "znb_VN30"),
            ("印度SENSEX", "znb_SENSEX"), ("韩国KOSPI", "znb_KOSPI")]
SINA_HF = [("纽约黄金", "hf_GC"), ("纽约白银", "hf_SI"), ("NYMEX原油", "hf_CL")]
HF_UNIT = {"hf_GC": "美元/盎司", "hf_SI": "美元/盎司", "hf_CL": "美元/桶"}


def fetch_market_groups():
    """组装大盘概览全部板块（含当日涨跌与较上月）"""
    today = dt.datetime.now(TZ_BJ).strftime("%Y-%m-%d")
    tx_codes = []
    for _title, items in MARKET_GROUPS:
        tx_codes += [c for c, _n, _m in items]
    try:
        tx = fetch_tencent_quotes(tx_codes)
    except Exception:
        tx = {}
    try:
        znb = fetch_sina_znb(SINA_ZNB)
    except Exception:
        znb = {}
    try:
        hf = fetch_sina_hf(SINA_HF)
    except Exception:
        hf = {}
    gold = fetch_gold()

    tasks = []

    def build(code, name, want_month, src=None):
        q = (src or tx).get(code)
        if not q:
            return None
        it = {"name": name, "code": code, "value": round(q["price"], 2),
              "changePct": round(q["changePct"], 2), "quoteTime": q.get("quoteTime") or ""}
        if want_month:
            tasks.append((it, code))
        return it

    out_groups = []
    for title, items in MARKET_GROUPS:
        arr = [x for x in (build(c, n, m) for c, n, m in items) if x]
        if title.startswith("全球"):
            for name, sym in SINA_ZNB:
                it = build(sym, name, True, src=znb)
                if it:
                    arr.append(it)
        out_groups.append({"title": title, "items": arr})

    goods = []
    if gold:
        goods.append(gold)
    for name, sym in SINA_HF:
        it = build(sym, name, True, src=hf)
        if it:
            it["unit"] = HF_UNIT.get(sym, "")
            goods.append(it)
    out_groups.append({"title": "商品与贵金属（QDII / 积存金）", "items": goods})

    if tasks:
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(lambda t: attach_history(t[0], t[1], today), tasks))
    return out_groups


# ---------------------------------------------------------------- 观察池 + 模拟仓
def a_code(code):
    return ("sh" if code.startswith("6") else "sz") + code


def zone_of(price, s):
    if price < float(s["addLine"]):
        return "加仓区"
    if price < float(s["watch"]):
        return "试仓区"
    return "观望区"


def load_watchlist_quotes():
    with open(WATCHLIST, encoding="utf-8") as f:
        wl = json.load(f)
    stocks = wl.get("stocks", [])
    codes = [a_code(s["code"]) for s in stocks]
    try:
        q = fetch_tencent_quotes(codes)
    except Exception:
        q = {}
    return stocks, q


def build_watchlist(stocks, quotes, held_codes):
    rows = []
    for s in stocks:
        q = quotes.get(a_code(s["code"]))
        price = q["price"] if q else None
        ref = float(s["addLine"])  # 观察池股息率测算参考价（加仓线上界）
        item = {
            "code": s["code"], "name": s["name"], "sector": s.get("sector", ""),
            "watch": s["watch"], "trialLow": s["trialLow"], "addLine": s["addLine"],
            "divPer10k": s["divPer10k"], "note": s.get("note", ""),
            "price": round(price, 2) if price else None,
            "changePct": round(q["changePct"], 2) if q else None,
            "quoteTime": q.get("quoteTime", "") if q else "",
            "held": s["code"] in held_codes,
        }
        if price:
            item["zone"] = zone_of(price, s)
            item["divYield"] = round(s["divPer10k"] * ref / (10000 * price) * 100, 2)
            item["addGapPct"] = round((price / float(s["addLine"]) - 1) * 100, 2)
        else:
            item["zone"] = "—"
        rows.append(item)
    order = {"加仓区": 0, "试仓区": 1, "观望区": 2}
    rows.sort(key=lambda x: (order.get(x["zone"], 9),
                             x["addGapPct"] if x.get("addGapPct") is not None else 999))
    return rows


def build_sim(quotes, watch_rows, today):
    with open(SIM, encoding="utf-8") as f:
        cfg = json.load(f)
    zone_map = {w["code"]: w.get("zone") for w in watch_rows}
    add_map = {w["code"]: float(w["addLine"]) for w in watch_rows}
    batches = []
    for b in cfg.get("batches", []):
        hs = []
        cost = mv = day_pnl = annual_div = div_acc = 0.0
        bdate = dt.date.fromisoformat(b["date"])
        held_days = max((today - bdate).days, 0)
        for h in b.get("holdings", []):
            q = quotes.get(a_code(h["code"]))
            price = q["price"] if q else float(h["cost"])
            chg = q["changePct"] if q else 0.0
            val = round(price * h["shares"], 2)
            pnl = round(val - h["amount"], 2)
            ref = add_map.get(h["code"], float(h["cost"]))
            dps = h["divPer10k"] * ref / 10000  # 每股年化分红（观察池口径）
            ann = round(h["amount"] / 10000 * h["divPer10k"], 2)
            d_acc = round(ann * held_days / 365, 2)  # 持有期应计股息（按日计提）
            tot = round(pnl + d_acc, 2)
            hs.append({
                "code": h["code"], "name": h["name"], "buyZone": h.get("zone", ""),
                "cost": h["cost"], "shares": h["shares"], "amount": h["amount"],
                "price": round(price, 2), "changePct": round(chg, 2),
                "value": val, "pnl": pnl,
                "pnlPct": round(pnl / h["amount"] * 100, 2),
                "divAccrued": d_acc,
                "totalPnl": tot,
                "totalPct": round(tot / h["amount"] * 100, 2),
                "dayPnl": round(val * chg / 100, 2),
                "costYield": round(dps / float(h["cost"]) * 100, 2),
                "nowYield": round(dps / price * 100, 2) if price else None,
                "annualDiv": ann, "nowZone": zone_map.get(h["code"], "—"),
            })
            cost += h["amount"]; mv += val; day_pnl += val * chg / 100; annual_div += ann
            div_acc += d_acc
        review = dt.date.fromisoformat(b["reviewDate"])
        price_pnl = round(mv - cost, 2)
        tot_pnl = round(price_pnl + div_acc, 2)
        batches.append({
            "id": b["id"], "date": b["date"], "reviewDate": b["reviewDate"],
            "daysLeft": (review - today).days, "heldDays": held_days,
            "totalCost": round(cost, 2), "marketValue": round(mv, 2),
            "pnl": price_pnl,
            "pnlPct": round(price_pnl / cost * 100, 2) if cost else 0,
            "divAccrued": round(div_acc, 2),
            "totalPnl": tot_pnl,
            "totalPct": round(tot_pnl / cost * 100, 2) if cost else 0,
            "dayPnl": round(day_pnl, 2),
            "annualDiv": round(annual_div, 2),
            "costYield": round(annual_div / cost * 100, 2) if cost else 0,
            "holdings": hs,
        })
    total_cost = sum(b["totalCost"] for b in batches)
    total_mv = sum(b["marketValue"] for b in batches)
    total_div = sum(b["annualDiv"] for b in batches)
    total_acc = sum(b["divAccrued"] for b in batches)
    tp = round(total_mv - total_cost, 2)
    return {
        "note": "模拟盘验证实验，非实盘成交；每月 21 号左右新增一批 5.5 万，每批满 6 个月滚动复盘；股息收益=按预估年分红÷365×持有天数计提（应计口径，实际以到账为准）",
        "batches": batches,
        "total": {"cost": round(total_cost, 2), "marketValue": round(total_mv, 2),
                  "pnl": tp, "pnlPct": round(tp / total_cost * 100, 2) if total_cost else 0,
                  "divAccrued": round(total_acc, 2),
                  "totalPnl": round(tp + total_acc, 2),
                  "totalPct": round((tp + total_acc) / total_cost * 100, 2) if total_cost else 0,
                  "annualDiv": round(total_div, 2),
                  "costYield": round(total_div / total_cost * 100, 2) if total_cost else 0},
    }


# ---------------------------------------------------------------- 主流程
def build_payload(ledger, market_groups, watch_rows, sim, now, warnings):
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    holdings = ledger.get("holdings", {})
    cum_confirmed = round(sum(float(e.get("cost") or 0) for e in holdings.values()), 2)
    cum_pending = round(sum(float(e.get("pendingAmount") or 0) for e in holdings.values()), 2)
    daily_amount = sum(float(e.get("per") or 0) for e in holdings.values()
                       if e.get("status") == "定投中" and e.get("freq") == "每日" and e.get("per"))
    monthly_days = sorted({int(e.get("deductDay") or 21) for e in holdings.values()
                           if e.get("status") == "定投中" and e.get("freq") == "每月" and e.get("per")})
    monthly_today = sum(float(e.get("per") or 0) for e in holdings.values()
                        if e.get("status") == "定投中" and e.get("freq") == "每月" and e.get("per")
                        and int(e.get("deductDay") or 21) == now.day)
    monthly_amount = sum(float(e.get("per") or 0) for e in holdings.values()
                         if e.get("status") == "定投中" and e.get("freq") == "每月" and e.get("per"))
    today_amount = daily_amount + monthly_today
    log = [{"time": stamp, "level": "INFO",
            "msg": "公开行情采集完成：大盘 %d 项 / 观察池 %d 只 / 模拟仓 %d 只" % (
                sum(len(g["items"]) for g in market_groups), len(watch_rows),
                sum(len(b["holdings"]) for b in sim["batches"]))}]
    for w in warnings:
        log.append({"time": stamp, "level": "ERROR", "msg": w})
    meta = {
        "isTestData": False,
        "cumulativeInvested": round(cum_confirmed + cum_pending, 2),
        "cumulativeConfirmedCost": cum_confirmed,
        "cumulativePending": cum_pending,
        "updatedAt": stamp,
        "tradeDay": True,
        "todayIsInvestDay": today_amount > 0,
        "todayAmount": round(today_amount, 2),
        "dailyAmount": round(daily_amount, 2),
        "monthlyAmount": round(monthly_amount, 2),
        "monthlyDays": monthly_days,
        "collectStatus": "ok" if not warnings else "partial",
        "frequencyNote": "交易日 9:20、14:00（北京时间）后台自动采集；非交易日自动跳过；页面 60 秒刷新仅重读快照",
        "snapshotLabel": "真实行情 · " + now.strftime("%Y-%m-%d"),
        "asOf": stamp,
    }
    return {
        "meta": meta,
        "marketGroups": market_groups,
        "watchlist": watch_rows,
        "sim": sim,
        "log": log,
    }


def main():
    now = dt.datetime.now(TZ_BJ)
    today_str = now.strftime("%Y-%m-%d")
    ledger = core.load_ledger()
    core.migrate(ledger)
    holidays = set(ledger.get("holidays", []))

    if not core.is_trade_day(now.date(), holidays):
        if os.path.exists(MONITOR_JSON):
            with open(MONITOR_JSON, encoding="utf-8") as f:
                d = json.load(f)
            d["meta"]["tradeDay"] = False
            d["meta"]["collectStatus"] = "skip"
            d["meta"]["frequencyNote"] = "非交易日，未更新；保留上次快照"
            d.setdefault("log", []).append({"time": now.strftime("%Y-%m-%d %H:%M:%S"),
                                            "level": "SKIP", "msg": "非交易日，自动跳过采集"})
            d["log"] = d["log"][-60:]
            with open(MONITOR_JSON, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
        print("非交易日，监控看板跳过采集，保留上次快照")
        return

    core.advance_deductions(ledger, today_str, now.date())
    core.save_ledger(ledger)

    warnings = []
    market_groups = fetch_market_groups()
    if not any(g["items"] for g in market_groups):
        warnings.append("大盘指数行情请求失败")
    stocks, quotes = load_watchlist_quotes()
    held = set()
    with open(SIM, encoding="utf-8") as f:
        for b in json.load(f).get("batches", []):
            held |= {h["code"] for h in b.get("holdings", [])}
    watch_rows = build_watchlist(stocks, quotes, held)
    if not quotes:
        warnings.append("高股息观察池行情请求失败")
    sim = build_sim(quotes, watch_rows, now.date())

    payload = build_payload(ledger, market_groups, watch_rows, sim, now, warnings)
    with open(MONITOR_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print("监控看板采集完成 %s | 大盘 %d 项 | 观察池 %d 只 | 模拟仓 %d 只 | 警告 %d" % (
        payload["meta"]["updatedAt"], sum(len(g["items"]) for g in market_groups),
        len(watch_rows), sum(len(b["holdings"]) for b in sim["batches"]), len(warnings)))


if __name__ == "__main__":
    main()
