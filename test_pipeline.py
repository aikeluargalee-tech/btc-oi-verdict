import json, unittest, tempfile
from pathlib import Path
from unittest.mock import patch
from feeds import normalize, DataError, SW, H, DAY, archive, fetch, collect
from verdict import run, demo, write
from engine import calculate, diagnostics, utc
from overlay import D

END = 1798156800


def fixture(n=547):
    data = demo(END)
    for k in ("oi", "spot", "swap"):
        data[k] = dict(list(data[k].items())[-n:])
    return data


class Pipeline(unittest.TestCase):
    def test_units(self):
        for usd in (60000000, 120000000):
            self.assertEqual(
                normalize("oi", [END * 1000, 120000, 1200, usd]), (END + H, D(1200))
            )
        self.assertEqual(
            normalize(
                "spot",
                [END * 1000, 2, 3, 1, 2, 100, (END + H) * 1000 - 1, 0, 0, 60, 0, 0],
            )[1][-1],
            20,
        )
        self.assertEqual(
            normalize(
                "fund",
                dict(
                    instId=SW,
                    instType="SWAP",
                    fundingTime=END * 1000,
                    realizedRate=".01",
                    fundingRate=".99",
                ),
            )[1],
            D(".01"),
        )

    def test_bad_inputs(self):
        for k, row in [
            ("oi", [END * 1000 + 1, 100, 1, 200]),
            ("oi", [END * 1000, 100, "NaN", 200]),
            ("swap", [END * 1000, 2, 3, 1, 2, 100, 1, 2, "0"]),
            (
                "spot",
                [END * 1000, 2, 3, 1, 2, 100, (END + H) * 1000 - 1, 0, 0, 101, 0, 0],
            ),
        ]:
            with self.assertRaises(DataError):
                normalize(k, row)

    def test_bounds(self):
        for n, m in [(546, 0), (547, 1), (1085, 539), (1086, 540)]:
            states, proof = calculate(fixture(n), END, {})
            self.assertEqual(len(states), m)
            if states:
                self.assertEqual(proof["fr_rank"], 50)
                self.assertEqual(
                    diagnostics(states)["occupancy"]["percent"] is None, m < 540
                )

    def test_gap(self):
        for k in fixture():
            d = fixture()
            del d[k][END - DAY]
            with self.assertRaises(DataError):
                calculate(d, END, {})

    def test_future(self):
        d = fixture()
        d["fund"][END + 2 * H] = D(1)
        with self.assertRaises(DataError):
            calculate(d, END, {})

    def test_causal(self):
        d = fixture(550)

        def prefix():
            return calculate(
                {k: {t: v for t, v in a.items() if t <= END - H} for k, a in d.items()},
                END - H,
                {},
            )

        past = prefix()
        d["fund"][END] = D("0.5")
        self.assertEqual(prefix(), past)
        self.assertEqual(calculate(d, END, {}, past[0][-1])[0][:-1], past[0])

    def test_conflict(self):
        with tempfile.TemporaryDirectory() as a:
            p = Path(a)
            (p / "oi.jsonl").write_text(
                json.dumps(
                    [END, {}, [[(END - H) * 1000, c, b, u] for c, b, u in ((100, 1, 100), (200, 2, 200))]]
                )
                + "\n"
            )
            self.assertTrue(archive(p, END, False)[2])

    def test_unused_oi_usd_not_conflict(self):
        with tempfile.TemporaryDirectory() as a:
            p = Path(a)
            (p / "oi.jsonl").write_text(
                json.dumps(
                    [END, {}, [[(END - H) * 1000, 100, 1, x] for x in (100, 200)]]
                )
                + "\n"
            )
            data, _, errors = archive(p, END, False)
            self.assertFalse(errors)
            self.assertEqual(data["oi"][END], D(1))

    def test_online_quarantine_and_recovery(self):
        with tempfile.TemporaryDirectory() as a:
            p = Path(a)
            orig = [[(END - 2 * H) * 1000, 100, 1, 100]]
            (p / "oi.jsonl").write_text(json.dumps([END - H, {}, orig]) + "\n")
            conflict_row = [(END - 2 * H) * 1000, 200, 2, 200]
            valid_row = [(END - H) * 1000, 150, "1.5", 150]

            def bad_collect(k, stop=0, report=print):
                if k == "oi":
                    report(k, END, {}, [conflict_row, valid_row])
                else:
                    report(k, END, {}, [])

            with patch("feeds.collect", side_effect=bad_collect):
                _, _, errors = archive(p, END, True)
            self.assertTrue(any("oi conflicting revisions" in e for e in errors))
            q_lines = (p / "quarantine.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(q_lines), 1)
            self.assertEqual(json.loads(q_lines[0])[1], "oi")
            # Primary log remains unpoisoned and still loads cleanly offline.
            oi_text = (p / "oi.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("200", oi_text)
            self.assertEqual(len(oi_text.splitlines()), 1)

            def good_collect(k, stop=0, report=print):
                if k == "oi":
                    report(k, END, {}, orig + [valid_row])
                else:
                    report(k, END, {}, [])

            with patch("feeds.collect", side_effect=good_collect):
                data, _, errors = archive(p, END, True)
            self.assertFalse(any(e.startswith("oi ") for e in errors))
            self.assertEqual(data["oi"][END - H], D(1))
            self.assertEqual(data["oi"][END], D("1.5"))
            # Deduplication kept only the new bar in the appended line.
            lines = (p / "oi.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(len(json.loads(lines[1])[2]), 1)

    @patch("feeds.time.sleep")
    def test_timeout(self, sleep):
        with patch("urllib.request.urlopen", side_effect=TimeoutError) as m:
            with self.assertRaises(TimeoutError):
                fetch("https://example.org", {})
            self.assertEqual(m.call_count, 3)

    def test_atomic(self):
        with tempfile.TemporaryDirectory() as a:
            p = Path(a) / "x"
            write(p, "one")
            with patch("os.replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    write(p, "two")
            self.assertEqual(p.read_text(), "one")

    @patch(
        "verdict.fetch",
        return_value=[
            dict(
                instId=SW,
                fundingTime=(END + 2 * H) * 1000,
                nextFundingTime=(END + 4 * H) * 1000,
            )
        ],
    )
    @patch("verdict.archive")
    def test_cycle(self, m, f):
        with tempfile.TemporaryDirectory() as a:
            root = Path(a)
            d = fixture()

            def call(n):
                return run(root, now=END + n)

            m.return_value = d, {}, []
            x = call(180)
            self.assertEqual(x["health"], "OK")
            m.return_value = d, {}, ["oi latest missing"]
            self.assertEqual(call(420)["health"], "UPDATING")
            y = call(900)
            self.assertEqual(y["health"], "DATA_STALE")
            self.assertIsNone(y["proof"])
            self.assertEqual(y["last_valid_end_utc"], utc(END))
            m.return_value = d, {}, []
            z = call(960)
            self.assertEqual(x["proof"], z["proof"])
            self.assertEqual(z["pack"], y["pack"])
            self.assertEqual(z["pack"],1)
            self.assertEqual(
                (root / "docs/verdict.json").read_bytes(),
                (root / "output/verdict.json").read_bytes(),
            )
            self.assertEqual(call(901)["health"], "DATA_STALE")
            self.assertEqual(call(H + 180)["pack"], x["pack"] + 1)


class Safety(unittest.TestCase):
    @patch("feeds.time.sleep")
    @patch("feeds.fetch", return_value=[[END * 1000, 100, 1, 100]])
    def test_stuck(self, fetch, sleep):
        with self.assertRaises(DataError):
            collect("oi", 0, lambda *args: None)

    @patch(
        "verdict.fetch",
        return_value=[
            dict(
                instId=SW,
                fundingTime=(END + 2 * H) * 1000,
                nextFundingTime=(END + 4 * H) * 1000,
            )
        ],
    )
    @patch("verdict.archive")
    def test_warmup(self, source, schedule):
        with tempfile.TemporaryDirectory() as a:
            source.return_value = fixture(546), {}, []
            x = run(Path(a), now=END + 1000)
            self.assertEqual(x["health"], "WARMING_UP")
            self.assertIsNone(x["proof"])
            self.assertEqual(x["coverage"]["missing_to_first"], 1)

    def test_daily_seed(self):
        d = fixture()
        d["daily"] = dict(list(d["daily"].items())[-119:])
        self.assertEqual(calculate(d, END, {}), ([], None))
        self.assertEqual(calculate(fixture(), END, {})[1]["atr_fraction"], D(".02"))

    def test_odd_bar_fr_prev_distinct_settlement(self):
        odd_end = END + H
        d = demo(odd_end)
        for k in ("oi", "spot", "swap"):
            d[k] = dict(list(d[k].items())[-548:])
        d["fund"][END] = D("0.00001")
        _, proof = calculate(d, odd_end, {})
        self.assertLess(proof["fr24"], proof["fr_prev"])

    @patch(
        "verdict.fetch",
        return_value=[
            dict(
                instId=SW,
                fundingTime=(END + 2 * H) * 1000,
                nextFundingTime=(END + 4 * H) * 1000,
            )
        ],
    )
    @patch("verdict.archive")
    def test_grace_window_transient_vs_conflict(self, m, f):
        with tempfile.TemporaryDirectory() as a:
            root = Path(a)
            m.side_effect = TimeoutError("timed out")
            x = run(root, now=END + 180)
            self.assertEqual(x["health"], "UPDATING")
            self.assertEqual(x["reason"], "TimeoutError")

            m.side_effect = None
            m.return_value = fixture(), {}, ["oi conflicting revisions"]
            y = run(root, now=END + 200)
            self.assertEqual(y["health"], "DATA_STALE")
            self.assertEqual(y["reason"], "oi conflicting revisions")

    @patch(
        "verdict.fetch",
        return_value=[
            dict(
                instId=SW,
                fundingTime=(END + 2 * H) * 1000,
                nextFundingTime="",
            )
        ],
    )
    @patch("verdict.archive")
    def test_empty_next_funding_time(self, m, f):
        with tempfile.TemporaryDirectory() as a:
            m.return_value = fixture(), {}, []
            x = run(Path(a), now=END + 180)
            self.assertEqual(x["health"], "DATA_STALE")
            self.assertEqual(x["reason"], "unverified funding schedule")
