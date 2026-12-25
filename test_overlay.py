"""Offline synthetic tests only. Run python -m unittest -v."""
import unittest
from dataclasses import replace
from decimal import Decimal as D
from overlay import (Bar, State, STEP, NORMAL, TRAP, FLUSH, RIDE, DataError,
                     step, rank, replay, carry24)

base = Bar(STEP, *map(D, "100 98 0 0 50 50 .00008 .00008 50 0 0 50".split()))
trap = replace(base, doi24=D(".01"), oi_level_rank=D(85), fr_rank=D(85),
               fr24=D(".00015"), norm=D(1), cvd=D(1))
arm = replace(base, doi24=D("-.03"), oi_change_rank=D(10), norm=D(-1),
              fr24=D(".0001"), doi4=D("-.0025"))
rise = replace(base, norm=D(1), cvd=D("0.1"), fr_rank=D(70), oi_change_rank=D(40))
knife = replace(base, close=D(97), doi4=D(".0051"))


def seq(*bars):
    return [replace(b, end=i*STEP) for i,b in enumerate(bars, 1)]


def last(*bars):
    return replay(seq(*bars), len(bars)*STEP)[-1]


class Rules(unittest.TestCase):
    def test_normal(self):
        self.assertEqual(last(base).name, NORMAL)

    def test_trap_edges(self):
        self.assertEqual(last(trap).name, TRAP)
        for k,v in (("fr24",".000149"),("fr_rank","84.99"),("oi_level_rank","84"),
                    ("doi24","0"),("norm","1.001")):
            self.assertEqual(last(replace(trap, **{k:D(v)})).name, NORMAL)

    def test_trap_reset_requires_both(self):
        self.assertEqual(last(trap, replace(base,fr_rank=D(61))).name,TRAP)
        self.assertEqual(last(trap, replace(base,oi_change_rank=D(51))).name,TRAP)
        self.assertEqual(last(trap, replace(base,fr_rank=D(60))).name,NORMAL)

    def test_arm_cannot_activate_same_bar(self):
        self.assertEqual(last(arm).display,"PENDING")
        self.assertEqual(last(arm,arm).age_flush,1)

    def test_retain_arm_from_trap(self):
        a = replace(arm,fr_rank=D(90))
        self.assertEqual(last(trap,a).name, TRAP)
        self.assertEqual(last(trap,a,base).name,FLUSH)

    def test_third_close_allowed(self):
        falling = replace(arm,doi4=D("-.01"))
        self.assertEqual(last(arm,falling,falling,base).name,FLUSH)

    def test_expire_without_refresh(self):
        f = replace(arm,doi4=D("-.01"))
        self.assertEqual(last(arm,f,f,f).reason,"ARM_EXPIRED")
        self.assertEqual(last(arm,f,f,f,base).name,NORMAL)

    def test_equality_price_and_oi(self):
        stable = replace(base,close=base.prev_low,doi4=D("-.0025"))
        self.assertEqual(last(arm,stable).name,FLUSH)

    def test_active_or_pending_abort(self):
        self.assertEqual(last(arm,knife).name,TRAP)
        self.assertEqual(last(arm,base,knife).name,TRAP)
        self.assertEqual(last(arm,base,replace(knife,doi4=D(".005"))).name,NORMAL)

    def test_window(self):
        self.assertEqual(last(arm,*[base]*12).age_flush,12)
        self.assertEqual(last(arm,*[base]*13).name,NORMAL)

    def test_expired_flush_does_not_abort(self):
        self.assertEqual(last(arm,*[base]*11,knife).name,TRAP)
        self.assertEqual(last(arm,*[base]*11,knife).reason,"NEW_LOW_WITH_OI_REBUILD")
        bar13 = last(arm,*[base]*12,knife)
        self.assertEqual(bar13.name,NORMAL)
        self.assertEqual(bar13.reason,"WINDOW_ENDED")

    def test_trend_thresholds(self):
        self.assertEqual(last(rise).name,RIDE)
        self.assertEqual(last(replace(rise,basis_rank=D(85))).name,NORMAL)
        self.assertEqual(last(replace(rise,cvd=D(0))).name,NORMAL)

    def test_weak_buffer(self):
        self.assertEqual(last(rise,base).weak,1)
        self.assertEqual(last(rise,base,base).name,NORMAL)
        self.assertEqual(last(rise,base,rise,base).name,RIDE)

    def test_high_rank_alone_is_not_trap(self):
        self.assertEqual(last(rise,replace(rise,fr_rank=D(90))).name,RIDE)
        self.assertEqual(last(rise,trap).name,TRAP)

    def test_missing_and_nonfinite(self):
        for v in (None, D("NaN"), D("Infinity"), D("101")):
            with self.assertRaises(DataError):
                last(replace(base,fr_rank=v))

    def test_time_integrity(self):
        for t in (STEP,STEP*3,STEP*2+1):
            with self.assertRaises(DataError):
                step(last(base),replace(base,end=t))
        for end in (0,STEP*2):
            with self.assertRaises(DataError):
                replay([base],end)

    def test_prefix_invariance(self):
        bars = seq(trap,arm,base,knife,base,rise)
        full = replay(bars,bars[-1].end)
        for i in range(1,len(bars)+1):
            self.assertEqual(full[:i],replay(bars[:i],bars[i-1].end))

    def test_rank_ties(self):
        self.assertEqual(rank(D(4),[D(4)]*540),50)
        self.assertEqual(rank(D(4),[D(1)]*540),100)
        with self.assertRaises(DataError):
            rank(D(4),[D(1)]*539)

    def test_mixed_settlement_lengths(self):
        rows = [(0,28800,D(".0003")),(28800,57600,D(".0003"))]
        rows += [(t,t+3600,D(".00001")) for t in range(57600,86400,3600)]
        self.assertEqual(carry24(rows,86400),D(".00068")/3)
        with self.assertRaises(DataError):
            carry24(rows[1:],86400)
        with self.assertRaises(DataError):
            carry24(rows[:3]+rows[4:],86400)


if __name__ == "__main__":
    unittest.main()
