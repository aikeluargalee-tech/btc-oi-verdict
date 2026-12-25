import argparse, hashlib, json, os, time, uuid
from pathlib import Path
from datetime import datetime
from dataclasses import asdict
from feeds import archive, fetch, OK, SW, FEEDS, H, DAY, must, DataError
from engine import calculate, diagnostics, utc, pair
from overlay import State, NORMAL, TRAP, RIDE, FLUSH, D

LINES = {
    NORMAL: (
        "No extra adjustment",
        "Baseline rules still apply.",
        "Baseline rules still apply.",
        "Recheck positioning at the next close.",
    ),
    TRAP: (
        "Review buy orders",
        "Review breakout bids and support exposure.",
        "Review targets under the original plan.",
        "Watch for funding rank ≤60 and OI change rank ≤50 together, or confirmed recovery.",
    ),
    "PENDING": (
        "Wait for stabilization",
        "Review after a later qualifying close.",
        "Independent exits still apply.",
        "Within three closes, look for a close at or above the previous low with OI change ≥−0.25%.",
    ),
    FLUSH: (
        "Recheck support",
        "Look for a planned support hold or reclaim. No automatic buy.",
        "Reassess the original exit plan.",
        "Watch the previous low and 12-bar expiry.",
    ),
    RIDE: (
        "Review early sells",
        "Normal pullback criteria still apply.",
        "Review nearby targets before trimming.",
        "Check for two consecutive weak closes or a higher priority rule.",
    ),
}
PROMPT = """Help me protect capital in manual, unleveraged BTC/USDT spot review. Separate observed evidence from interpretation. Respect data health, freshness and missing coverage. If expired, blocked or warming up, discuss data quality only. No directional predictions, trade instructions, sizing or price targets. This shadow rule has no proven edge. OKX BTC-USDT-SWAP is a single-venue proxy. Binance BTCUSDT is the spot reference. Independent risk stops take precedence. Ask about my baseline plan if needed."""
RULES = """540 prior observations per midrank (0–100). close and prev_low USDT, cvd signed 24h BTC, norm in daily ATRs. doi4, doi24, basis and ATR are fractions. fr24 is settled 24h funding normalized to a fraction per 8h; fr_prev is the previous distinct 8h settlement window's normalized funding (t − 8h). L = OI level rank, C = 24h OI change rank, R = funding rank. Spot proxy S requires cvd > 0 and basis rank <85.
Pending or recovery abort on close below previous low with doi4 >0.005. Recovery holds up to 12 bars unless lower. Arm C≤10, doi24≤−0.03, norm≤−1, funding falling or ≤0.0001. Next 3 bars only confirm if doi4≥−0.0025 and close≥previous low.
Trap requires L or C ≥85, doi24>0, R≥85, funding≥0.00015 and (norm≤1 or no S). Reset R≤60 and C≤50 together, or confirmed recovery. Trend requires norm≥1, S, R≤70 and C≥40. Weak if no S or norm≤0, exit after two consecutive weak bars. Higher priorities override."""


def encode(x):
    return json.dumps(x, default=str, allow_nan=False, ensure_ascii=False, indent=2)


def write(path, text):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(text, encoding="utf8")
    os.replace(temp, path)


def demo(end):
    out = {k: {} for k in FEEDS}
    for i in range(1100):
        t = end - (1099 - i) * H
        for k, v in dict(
            spot=(D(101), D(99), D(100), D(0)), oi=D(10), swap=D(100), fund=D(".00005")
        ).items():
            if t % FEEDS[k][-1] == 0:
                out[k][t] = v
    for i in range(320):
        out["daily"][end - end % DAY - i * DAY] = (D(101), D(99), D(100), D(0))
    out["daily"] = dict(sorted(out["daily"].items()))
    return out


def run(root=Path("."), mode="SHADOW", cutoff=None, now=None):
    clock = time.time if now is None else lambda: now
    start = int(clock())
    end = cutoff or start // H * H
    live = mode == "SHADOW"
    must(end <= start and end % H == 0, "bad cutoff")
    private = root / "private"
    ledger = private / "ledger.json"
    old = json.loads(ledger.read_text()) if live and ledger.exists() else {}
    epoch = old.get("pack_epoch",end)
    if end < epoch:
        raise DataError("clock before series origin")
    pack = 1+(end-epoch)//H
    enabled=live and os.getenv("BTC_SCHEDULE")=="enabled"
    cov = dict(expected_4h=540, valid_4h=0, unavailable_4h=540)
    obj = dict(
        schema="btc_positioning_v1",
        rules_version="1.0",
        mode=mode,
        run_id=uuid.uuid4().hex,
        prompt=PROMPT,
        pack=pack,pack_epoch_utc=utc(epoch),schedule_enabled=enabled,
        expected_end_utc=utc(end),
        close_time=pair(end),
        next_close=pair(end + H),
        configured_next_run=pair(end + H + 180),
        schedule=("Scheduled" if enabled else "Proposed only") + " • UTC +3 min, retry +7 and +15 if needed • may be late",
        last_valid_end_utc=old.get("last_valid"),
        coverage=cov,
        state=None,
        display=None,
        proof=None,
        occupancy=None,
        transitions=[],
        since_utc=None,
        spot_usdt=None,
        pending=None,
        source_times={},
        rules=RULES,
        history="Left-censored reconstructed history • assumed availability +15 min for backfill • actual arrival unknown",
    )
    stats = {}
    checkpoint = None
    try:
        must(
            start >= old.get("generated", 0) and end >= old.get("end", 0),
            "clock rollback",
        )
        if mode == "DEMO":
            data = demo(end)
        else:
            data, stats, errors = archive(private, end, live)
            obj["source_times"] = {k: utc(v["last"]) for k, v in stats.items()}
            obj["source_counts"] = {k: v["count"] for k, v in stats.items()}
            must(not errors, ", ".join(errors))
            if live:
                schedule_rows = fetch(OK + "public/funding-rate", dict(instId=SW))
                must(
                    bool(schedule_rows) and isinstance(schedule_rows[0], dict),
                    "unverified funding schedule",
                )
                schedule = schedule_rows[0]
                ft_raw = str(schedule.get("fundingTime", ""))
                nft_raw = str(schedule.get("nextFundingTime", ""))
                must(ft_raw.isdigit() and nft_raw.isdigit(), "unverified funding schedule")
                due = (end // (2 * H) + 1) * 2 * H * 1000
                must(
                    schedule.get("instId") == SW
                    and int(ft_raw) == due
                    and int(nft_raw) == due + 2 * H * 1000,
                    "unverified funding schedule",
                )
        origin = {k: min(v, default=None) for k, v in data.items()}
        must("origin" not in old or old["origin"] == origin, "archive origin changed")

        def digest(limit):
            return hashlib.sha256(
                repr(
                    [
                        (k, t, v)
                        for k in sorted(data)
                        for t, v in data[k].items()
                        if t <= limit
                    ]
                ).encode()
            ).hexdigest()

        if "digest" in old:
            must(digest(old["through"]) == old["digest"], "archive changed")
        events, proof = calculate(
            data,
            end,
            cov,
            State(**old["checkpoint"]) if old.get("checkpoint") else None,
        )
        obj["origin"] = {k: utc(t) for k, t in origin.items()}
        if events:
            s = events[-1]
            checkpoint = asdict(s)
            title, bids, asks, check = LINES[s.display]
            obj.update(
                health="OK",
                state=s.name,
                display=s.display,
                reason=s.reason,
                since_utc=utc(s.since),
                situation=title,
                bids=bids,
                asks=asks,
                next_check=check,
                proof=proof,
                spot_usdt=proof["close"],
                pending=bool(s.armed_at),
                last_valid_end_utc=utc(end),
                **diagnostics(events),
            )
        else:
            obj.update(health="WARMING_UP", reason="Insufficient consecutive history")
    except Exception as e:
        obj.update(
            health="UPDATING"
            if 0 <= clock() - end < 900
            and ("missing" in str(e) or isinstance(e, OSError))
            else "DATA_STALE",
            reason=str(e) if isinstance(e, DataError) else type(e).__name__,
        )
    generated = int(clock())
    if live and (generated // H * H != end or generated < start):
        raise DataError("clock boundary changed • retry")
    if obj["health"] != "OK":
        obj.update(
            display=obj["health"],
            situation="Stand down",
            bids="Guidance unavailable.",
            asks="Guidance unavailable.",
            next_check="Review exposed orders manually. Recheck after data validation.",
        )
    if live and generated >= old.get("generated", 0):
        if obj["health"] in ("OK", "WARMING_UP"):
            old.update(
                checkpoint=checkpoint,
                origin=origin,
                digest=digest(end),
                through=end,
                last_valid=obj["last_valid_end_utc"],
            )
        old.update(end=end, generated=generated,pack_epoch=epoch,health=obj["health"])
        write(ledger, encode(old))
    obj.update(
        generated=pair(generated),
        generated_utc=utc(generated),
        data_age_seconds_at_generation=generated - end,
    )
    obj["configured_next_run"] = next(
        (pair(end + n * 60) for n in (3, 7, 15) if obj["health"] not in ("OK","WARMING_UP") and generated < end + n * 60),
        pair(end + H + 180),
    )
    base = root if live else root / mode.lower()
    payload = encode(obj)
    if live:
        with (private / "audit.jsonl").open("a") as f:
            print(
                json.dumps(
                    [
                        obj["run_id"],
                        generated,
                        obj["rules_version"],
                        stats,
                        old,
                        obj["health"],
                        obj["reason"],
                    ]
                ),
                file=f,
            )
    write(base / "output/verdict.json", payload)
    write(
        base / "docs/index.html",
        Path(__file__).with_name("index.html").read_text(encoding="utf8"),
    )
    write(base / "docs/verdict.json", payload)
    return json.loads(payload)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    m = p.add_mutually_exclusive_group()
    m.add_argument("--demo", action="store_true")
    m.add_argument("--replay", metavar="UTC")
    p.add_argument("--json", action="store_true")
    a = p.parse_args()
    if a.replay and not a.replay.endswith("Z"):
        p.error("Use UTC ending Z")
    x = run(
        mode="DEMO" if a.demo else "RECONSTRUCTED" if a.replay else "SHADOW",
        cutoff=int(datetime.fromisoformat(a.replay).timestamp()) if a.replay else None,
    )
    if a.json:
        print(encode(x), end="")
    else:
        print(
            x["mode"],
            "OKX swap proxy / Binance spot",
            x["health"],
            "#",
            x["pack"],
            x["expected_end_utc"],
            x["spot_usdt"],
            "USDT",
        )
        print(x["display"], x["situation"], x["reason"], "since", x["since_utc"])
        print("Buy", x["bids"])
        print("Sell", x["asks"])
        print(x["next_check"])
        print(x["coverage"])
        print(x["proof"])
    raise SystemExit(0 if x["health"] == "OK" else 2)
