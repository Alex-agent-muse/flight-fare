#!/usr/bin/env python3
"""Generic flight fare query + price-drop monitoring.

Query the cheapest fare for a route over a date window, and watch routes
for prices below a threshold. Uses the local `flights search` CLI
(connectors priced in AUD for this account).

Examples:
  flight-fare query CAI PVG,PKX,CAN,SZX 2027-01-07 2027-01-14
  flight-fare query CAI PVG 2027-01-10 --cabin business
  flight-fare query CAI PVG 2027-01-08 2027-01-12 --roundtrip-days 14
  flight-fare watch-add cai-china --origin CAI --dest PVG,PKX,CAN,SZX,HKG,XMN \
      --from 2027-01-07 --to 2027-01-14 --below 577.10
  flight-fare watch-check          # for hooks; JSON {alerts, watched, errors}
  flight-fare watch-list
  flight-fare watch-remove cai-china
  flight-fare watch-ack

State lives in $FLIGHT_FARE_STATE_DIR (default: alongside this script):
watchlist.json, pending-alerts.json.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

FLIGHTS_BIN = os.environ.get("FLIGHTS_BIN", "/opt/hatch/bin/flights")
STATE_DIR = os.environ.get(
    "FLIGHT_FARE_STATE_DIR", os.path.dirname(os.path.abspath(__file__))
)
WATCHLIST = os.path.join(STATE_DIR, "watchlist.json")
PENDING = os.path.join(STATE_DIR, "pending-alerts.json")
CURRENCY = os.environ.get("FLIGHT_FARE_CURRENCY", "AUD")
COUNTRY = os.environ.get("FLIGHT_FARE_COUNTRY", "au")


def search(origin, dests, date, cabin="economy", return_date=None, adults=1):
    """One flights-search call; returns merge lines (cheapest first)."""
    args = [FLIGHTS_BIN, "search", "--origin", origin, "--destination", dests,
            "--departure-date", date, "--adults", str(adults),
            "--cabin", cabin, "--currency", CURRENCY, "--country", COUNTRY]
    if return_date:
        args += ["--return-date", return_date]
    r = subprocess.run(args, capture_output=True, text=True, timeout=90)
    d = json.loads(r.stdout)
    return d["merge"]["lines"]


def parse_price(line):
    # "/offers/0 · Airline · duffel · 577.10 AUD · ..."
    return float(line.split("·")[3].strip().split()[0])


def date_range(start, end):
    d = start
    while d <= end:
        yield d
        d += datetime.timedelta(days=1)


def scan(origin, dests, start, end, cabin="economy", roundtrip_days=None,
         adults=1, per_day=False):
    """Cheapest fare across the window. Returns (best, errors, daily)."""
    best = None
    daily = []
    errors = 0
    # flights search takes up to 3 destinations per call
    dest_list = [x.strip() for x in dests.split(",") if x.strip()]
    chunks = [",".join(dest_list[i:i + 3]) for i in range(0, len(dest_list), 3)]
    for dt in date_range(start, end):
        if dt < datetime.date.today():
            continue
        ret = None
        if roundtrip_days:
            ret = (dt + datetime.timedelta(days=roundtrip_days)).isoformat()
        day_best = None
        for chunk in chunks:
            try:
                lines = search(origin, chunk, dt.isoformat(), cabin, ret, adults)
            except Exception:
                errors += 1
                continue
            if not lines:
                continue
            price = parse_price(lines[0])
            entry = {"price": price, "date": dt.isoformat(),
                     "return_date": ret, "destinations": chunk,
                     "line": lines[0]}
            if day_best is None or price < day_best["price"]:
                day_best = entry
            if best is None or price < best["price"]:
                best = entry
        if per_day and day_best:
            daily.append(day_best)
    return best, errors, daily


def load_watchlist():
    try:
        return json.load(open(WATCHLIST))
    except Exception:
        return []


def save_watchlist(items):
    os.makedirs(STATE_DIR, exist_ok=True)
    json.dump(items, open(WATCHLIST, "w"), ensure_ascii=False, indent=1)


def cmd_query(a):
    start = datetime.date.fromisoformat(a.start)
    end = datetime.date.fromisoformat(a.end) if a.end else start
    best, errors, daily = scan(a.origin, a.dest, start, end, a.cabin,
                               a.roundtrip_days, a.adults, per_day=a.daily)
    if a.daily:
        for d in daily:
            print(f"{d['date']}  {d['price']:.2f} {CURRENCY}  {d['line']}")
    if best is None:
        print("没有查到票价" + (f"（{errors} 次查询失败）" if errors else ""))
        return 1
    kind = f"往返（+{a.roundtrip_days}天）" if a.roundtrip_days else "单程"
    print(f"最低 {kind} {a.origin}→{a.dest} {a.start}~{end.isoformat()} "
          f"{a.cabin}: {best['price']:.2f} {CURRENCY} @ {best['date']}")
    print(best["line"])
    if errors:
        print(f"（{errors} 次查询失败，结果可能不全）")
    return 0


def cmd_watch_add(a):
    items = [w for w in load_watchlist() if w["id"] != a.id]
    items.append({
        "id": a.id, "origin": a.origin, "dest": a.dest,
        "from": a.from_date, "to": a.to_date, "cabin": a.cabin,
        "below": a.below, "roundtrip_days": a.roundtrip_days,
        "alerted_below": a.below, "done": False,
        "created": datetime.date.today().isoformat(),
    })
    save_watchlist(items)
    print(f"已添加监控 {a.id}: {a.origin}→{a.dest} {a.from_date}~{a.to_date} "
          f"{a.cabin} 低于 {a.below} {CURRENCY} 通知")
    return 0


def cmd_watch_check(a):
    items = load_watchlist()
    alerts, watched, errors = [], 0, 0
    today = datetime.date.today()
    for w in items:
        if w.get("done"):
            continue
        end = datetime.date.fromisoformat(w["to"])
        if end < today:
            w["done"] = True
            continue
        watched += 1
        start = max(datetime.date.fromisoformat(w["from"]), today)
        best, errs, _ = scan(w["origin"], w["dest"], start, end,
                             w.get("cabin", "economy"),
                             w.get("roundtrip_days"))
        errors += errs
        if best and best["price"] < w.get("alerted_below", w["below"]) - 0.01:
            alerts.append({"id": w["id"], "origin": w["origin"],
                           "dest": w["dest"], "cabin": w.get("cabin", "economy"),
                           "baseline": w["below"], **best})
            if not a.dry_run:
                w["alerted_below"] = best["price"]
    if not a.dry_run:
        save_watchlist(items)
        if alerts:
            os.makedirs(STATE_DIR, exist_ok=True)
            json.dump(alerts, open(PENDING, "w"), ensure_ascii=False, indent=1)
    print(json.dumps({"alerts": alerts, "watched": watched, "errors": errors},
                     ensure_ascii=False))
    return 0


def cmd_watch_list(a):
    for w in load_watchlist():
        state = "已结束" if w.get("done") else "监控中"
        print(f"{w['id']}: {w['origin']}→{w['dest']} {w['from']}~{w['to']} "
              f"{w.get('cabin', 'economy')} 低于 {w['below']} {CURRENCY} [{state}]")
    return 0


def cmd_watch_remove(a):
    items = [w for w in load_watchlist() if w["id"] != a.id]
    save_watchlist(items)
    print(f"已移除 {a.id}")
    return 0


def cmd_watch_ack(a):
    try:
        os.remove(PENDING)
    except FileNotFoundError:
        pass
    print("已确认")
    return 0


def main():
    p = argparse.ArgumentParser(description="机票低价查询与监控")
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("query", help="查窗口内最低价")
    q.add_argument("origin", help="出发机场代码，如 CAI")
    q.add_argument("dest", help="目的地代码，逗号分隔，如 PVG,PKX,CAN")
    q.add_argument("start", help="起始日期 YYYY-MM-DD")
    q.add_argument("end", nargs="?", help="结束日期，省略=单日")
    q.add_argument("--cabin", default="economy",
                   choices=["economy", "premium_economy", "business", "first"])
    q.add_argument("--roundtrip-days", type=int,
                   help="往返停留天数，给了就查往返总价")
    q.add_argument("--adults", type=int, default=1)
    q.add_argument("--daily", action="store_true", help="逐日列出最低价")
    q.set_defaults(fn=cmd_query)

    wa = sub.add_parser("watch-add", help="添加降价监控")
    wa.add_argument("id", help="监控名，如 cai-china")
    wa.add_argument("--origin", required=True)
    wa.add_argument("--dest", required=True)
    wa.add_argument("--from", dest="from_date", required=True)
    wa.add_argument("--to", dest="to_date", required=True)
    wa.add_argument("--below", type=float, required=True,
                    help="低于此价（AUD）通知")
    wa.add_argument("--cabin", default="economy",
                    choices=["economy", "premium_economy", "business", "first"])
    wa.add_argument("--roundtrip-days", type=int)
    wa.set_defaults(fn=cmd_watch_add)

    wc = sub.add_parser("watch-check", help="跑一轮监控（hook 用）")
    wc.add_argument("--dry-run", action="store_true")
    wc.set_defaults(fn=cmd_watch_check)

    sub.add_parser("watch-list", help="列出监控").set_defaults(fn=cmd_watch_list)
    wr = sub.add_parser("watch-remove", help="移除监控")
    wr.add_argument("id")
    wr.set_defaults(fn=cmd_watch_remove)
    sub.add_parser("watch-ack", help="确认已上报").set_defaults(fn=cmd_watch_ack)

    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
