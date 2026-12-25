import json, threading, time, urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor

from overlay import STEP as H, D, DataError

DAY = 6 * H
OK = "https://www.okx.com/api/v5/"
BN = "https://data-api.binance.vision/api/v3/klines"
SW = "BTC-USDT-SWAP"
FEEDS = {
    "oi": (
        OK + "rubik/stat/contracts/open-interest-history",
        dict(instId=SW, period="4H", limit=100),
        "end",
        H,
    ),
    "fund": (
        OK + "public/funding-rate-history",
        dict(instId=SW, limit=100),
        "after",
        2 * H,
    ),
    "swap": (
        OK + "market/history-candles",
        dict(instId=SW, bar="4H", limit=100),
        "after",
        H,
    ),
    "spot": (BN, dict(symbol="BTCUSDT", interval="4h", limit=1000), "endTime", H),
    "daily": (BN, dict(symbol="BTCUSDT", interval="1d", limit=1000), "endTime", DAY),
}


def fetch(url, params):
    for i in range(3):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(
                    url + "?" + urllib.parse.urlencode(params),
                    headers={"User-Agent": "btc-oi-verdict/1.0"},
                ),
                timeout=15,
            ) as r:
                obj = json.load(r)
                if url.startswith(OK):
                    if obj["code"] != "0":
                        raise DataError(str(obj["code"]))
                    obj = obj["data"]
                if type(obj) != list:
                    raise DataError("schema")
                return obj
        except OSError as e:
            if i == 2 or getattr(e, "code", 500) not in (408, 429, 500, 502, 503, 504):
                raise
            delay = int((getattr(e, "headers", {}) or {}).get("Retry-After", 2**i))
            if delay > 60:
                raise
            time.sleep(delay)


def stamp(k, r):
    return int(r["fundingTime"] if k == "fund" else r[0])


def collect(k, stop=0, report=print):
    url, p, key, h = FEEDS[k]
    p = p.copy()
    if stop and time.time()-stop < 5*h:
        p["limit"] = 8
    for i in range(100):
        rows = fetch(url, p)
        received = int(time.time())
        report(k, received, p.copy(), rows)
        if not rows:
            return
        first = min(stamp(k, r) for r in rows)
        if first <= stop * 1000:
            return
        cursor = first - int(key != "after")
        if cursor >= p.get(key, 10**14):
            raise DataError("cursor")
        p[key] = cursor
        time.sleep(0.45)
    raise DataError("page limit")


def must(ok, reason):
    if not ok:
        raise DataError(reason)


def num(x):
    v = D(str(x))
    must(v.is_finite(), "nonfinite")
    return v


def normalize(k, r):
    h = FEEDS[k][-1]
    ms = stamp(k, r)
    must(10**12 <= ms < 10**13 and ms % (1000 * h) == 0, k + " clock or schedule")
    t = ms // 1000
    if k == "fund":
        must(r["instId"] == SW and r["instType"] == "SWAP", "wrong contract")
        return t, num(r["realizedRate"])
    if k == "oi":
        must(len(r) == 4, "OI schema")
        contracts, btc, usd = map(num, r[1:])
        must(
            min(contracts, btc, usd) > 0
            and abs(contracts / 100 - btc) < D("0.00000001"),
            "OI units",
        )
        return t + h, btc
    op, hi, lo, c, vol = map(num, r[1:6])
    must(0 < lo <= min(op, c) <= max(op, c) <= hi and vol >= 0, "OHLCV")
    if k == "swap":
        must(len(r) == 9 and r[8] == "1", "unconfirmed swap")
        return t + h, c
    must(len(r) == 12 and r[6] + 1 == ms + h * 1000, "Binance close")
    buy = num(r[9])
    must(0 <= buy <= vol, "taker")
    return t + h, (hi, lo, c, 2 * buy - vol)


def archive(root, end, online):
    root.mkdir(exist_ok=True)
    data = {}
    stats = {}
    quarantine_lock = threading.Lock()
    quarantine_file = root / "quarantine.jsonl"

    def load(k):
        file = root / (k + ".jsonl")
        h = FEEDS[k][-1]

        def row_end(r):
            return stamp(k, r) // 1000 + (0 if k == "fund" else h)

        def read():
            seen = {}
            dup = 0
            if file.exists():
                with file.open() as f:
                    for line in f:
                        at, p, rows = json.loads(line)
                        for r in rows:
                            t = row_end(r)
                            if t > end or t > at:
                                continue
                            if k == "swap" and r[-1] == "0":
                                continue
                            nt, val = normalize(k, r)
                            must(nt == t, k + " timestamp mismatch")
                            if t in seen:
                                must(seen[t] == val, k + " conflicting revisions")
                                dup += 1
                            else:
                                seen[t] = val
            series = dict(sorted(seen.items()))
            if series:
                stats[k] = dict(
                    first=min(series),
                    last=max(series),
                    count=len(series),
                    duplicates=dup,
                    gaps=(max(series) - min(series)) // h + 1 - len(series),
                )
            data[k] = series
            return series

        old = read()
        if online:
            fetched = []

            def save(key, at, p, rows):
                fetched.append((at, p, rows))

            collect(
                k,
                max(old) - h if old else end - (300 if k == "daily" else 184) * DAY,
                save,
            )
            latest = fetched[0][2] if fetched else []
            to_append = []
            try:
                seen_new = {}
                for at, p, rows in fetched:
                    filtered = []
                    for r in rows:
                        t = row_end(r)
                        if t > end or t > at:
                            continue
                        if k == "swap" and r[-1] == "0":
                            continue
                        nt, val = normalize(k, r)
                        must(nt == t, k + " timestamp mismatch")
                        if t in old:
                            must(old[t] == val, k + " conflicting revisions")
                            continue
                        if t in seen_new:
                            must(seen_new[t] == val, k + " conflicting revisions")
                            continue
                        seen_new[t] = val
                        filtered.append(r)
                    if filtered:
                        to_append.append((at, p, filtered))
            except DataError as e:
                with quarantine_lock:
                    with quarantine_file.open("a", encoding="utf-8") as qf:
                        print(json.dumps([int(time.time()), k, str(e), fetched]), file=qf)
                raise
            if to_append:
                with file.open("a", encoding="utf-8") as f:
                    for at, p, filtered in to_append:
                        print(json.dumps([at, p, filtered]), file=f)
            read()
            due = end - end % h
            must(
                any(
                    stamp(k, r) == (due if k == "fund" else due - h) * 1000
                    and (k != "swap" or r[8] == "1")
                    for r in latest
                ),
                k + " latest missing",
            )

    errors = []
    with ThreadPoolExecutor(5) as pool:
        tasks = {k: pool.submit(load, k) for k in FEEDS}
        for k, task in tasks.items():
            try:
                task.result()
            except Exception as e:
                errors.append(
                    k + " " + (str(e) if isinstance(e, DataError) else type(e).__name__)
                )
    return data, stats, errors
