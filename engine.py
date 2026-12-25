from collections import Counter
from itertools import groupby
from statistics import median
from datetime import datetime, timezone, timedelta
from feeds import DAY, H, must, FEEDS
from overlay import D, rank, carry24, State, Bar, step, WINDOW


def utc(t):
    return (
        datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if t
        else None
    )


def pair(t):
    return dict(utc=utc(t), sgt_myt=utc(t + 28800).replace("Z", "+08:00"))


def atr_series(daily):
    prev = None
    a = D(0)
    result = {}
    for i, (t, (hi, lo, c, _)) in enumerate(sorted(daily.items())):
        if i:
            tr = max(hi - lo, abs(prev - hi), abs(prev - lo))
            a = (13 * a + tr) / 14 if i > 14 else a + tr
            if i == 14:
                a /= 14
        if i >= 119:
            must(a > 0, "zero ATR")
            result[t] = a / c
        prev = c
    return result


def calculate(data, end, coverage, checkpoint=None):
    must(end % H == 0, "unaligned cutoff")
    for k, (_, _, _, h) in FEEDS.items():
        rows = data[k]
        must(rows and max(rows) == end - end % h, k + " latest missing or future")
        must(
            list(rows) == list(range(min(rows), max(rows) + h, h)), k + " gap or order"
        )
    spot, oi, fund, swap = (data[k] for k in ("spot", "oi", "fund", "swap"))
    atr = atr_series(data["daily"])
    start = max(map(min, (spot, oi, swap)))
    first = max(start + 6 * H, min(fund) + DAY)
    ready = max(first + WINDOW * H, min(data["daily"]) + 119 * DAY)
    coverage.update(
        aligned_4h=(end - start) // H + 1,
        feature_rows=max(0, (end - first) // H + 1),
        daily=len(data["daily"]),
        settlements=len(fund),
        first_possible=utc(ready),
        full_possible=utc(ready + 539 * H),
        missing_to_first=max(0, (ready - end) // H),
    )
    events = []
    history = []
    s = State()
    proof = None
    incremental = checkpoint
    for t in range(first, end + 1, H):
        T = t - t % (2 * H)
        F = carry24(
            [(b - 2 * H, b, fund[b]) for b in range(T - 4 * H, T + 1, 2 * H)], T
        )
        c = spot[t][2]
        values = (oi[t], oi[t] / oi[t - 6 * H] - 1, F, swap[t] / c - 1)
        if t >= ready:
            L, C, R, B = [
                rank(x, col) for x, col in zip(values, zip(*history[-WINDOW:]))
            ]
            a = atr[t - t % DAY]
            b = Bar(
                t,
                c,
                spot[t - H][1],
                oi[t] / oi[t - H] - 1,
                values[1],
                L,
                C,
                F,
                # Previous distinct 8h settlement window (t - 8h) on both even and odd 4h closes.
                history[-2][2],
                R,
                (c / spot[t - 6 * H][2] - 1) / a,
                sum(spot[t - i * H][3] for i in range(6)),
                B,
            )
            s = step(s, b)
            if incremental and t > incremental.end:
                incremental = step(incremental, b)
            events.append(s)
            proof = dict(
                vars(b),
                oi_btc=oi[t],
                basis=values[3],
                atr_fraction=a,
                spot_proxy=b.lead,
                funding_age_hours=(t - T) // 3600,
                pending_age=(t - s.armed_at) // H if s.armed_at else None,
                flush_age=s.age_flush,
                weak=s.weak,
            )
        history.append(values)
    if checkpoint:
        must(incremental == s, "restart mismatch")
    coverage["valid_4h"] = min(len(events), 540)
    coverage["unavailable_4h"] = 540 - coverage["valid_4h"]
    return events, proof


def diagnostics(events):
    window = events[-540:]
    counts = Counter(x.name for x in window)
    holds = [len(list(g)) for _, g in groupby(window, key=lambda x: x.name)]
    changes = [
        dict(
            time=utc(x.end),
            state=x.name,
            display=x.display,
            reason=x.reason,
            underlying_changed=i > 0 and x.name != events[i - 1].name,
        )
        for i, x in enumerate(events)
        if not i or (x.name, x.display) != (events[i - 1].name, events[i - 1].display)
    ]
    return dict(
        transitions=changes[-20:],
        display_since=next(
            utc(x.end)
            for i, x in reversed(list(enumerate(events)))
            if i == 0 or events[i - 1].display != x.display
        ),
        occupancy=dict(
            n=len(window),
            counts=counts,
            pending=sum(bool(x.armed_at) for x in window),
            percent={k: v * 100 / 540 for k, v in counts.items()}
            if len(window) == 540
            else None,
            changes=sum(a.name != b.name for a, b in zip(window, window[1:])),
            median_hold_bars=median(holds),
            longest_hold_bars=max(holds),
            edge_holds_censored=True,
        ),
    )
