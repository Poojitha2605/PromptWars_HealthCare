import unittest
from datetime import date, timedelta

from medsupply.data import Batch, Dataset, Facility, Medicine, simulate, simulate_challenge
from medsupply.engine import analyze
from medsupply.expiry import expiry_risks
from medsupply.forecast import days_of_cover, forecast_demand, forecast_wma
from medsupply.procurement import plan_procurement
from medsupply.redistribution import approve_transfer, propose_transfers

TODAY = date(2026, 12, 6)


def scenario(b_expiry_days=40):
    """The challenge example: A is nearly out of Medicine X, B has surplus."""
    facilities = [Facility("A", "Facility A", 0, 0), Facility("B", "Facility B", 30, 0), Facility("C", "Facility C", 60, 0)]
    medicines = [Medicine("Medicine X", 5)]
    batches = [
        Batch("Medicine X", "A", 5, TODAY + timedelta(days=120)),
        Batch("Medicine X", "B", 100, TODAY + timedelta(days=b_expiry_days)),
        Batch("Medicine X", "C", 20, TODAY + timedelta(days=120)),
    ]
    history = {
        ("A", "Medicine X"): [1.25] * 90,
        ("B", "Medicine X"): [2.0] * 90,
        ("C", "Medicine X"): [1.0] * 90,
    }
    return Dataset(TODAY, facilities, medicines, batches, history)


class ForecastTests(unittest.TestCase):
    def test_flat_history(self):
        f = forecast_demand([4.0] * 60)
        self.assertAlmostEqual(f.daily_demand, 4.0, places=2)
        self.assertEqual(f.trend_ratio, 1.0)

    def test_rising_demand_forecasts_higher(self):
        rising = [2.0] * 40 + [6.0] * 14 + [8.0] * 14
        self.assertGreater(forecast_demand(rising).daily_demand, 5.0)
        self.assertGreater(forecast_demand(rising).trend_ratio, 1.0)

    def test_empty_and_zero_demand(self):
        self.assertEqual(forecast_demand([]).daily_demand, 0.0)
        self.assertEqual(days_of_cover(10, 0), float("inf"))

    def test_days_of_cover(self):
        self.assertEqual(days_of_cover(5, 1.25), 4.0)

    def test_seasonal_captures_weekday_pattern(self):
        pattern = [10.0, 10.0, 10.0, 10.0, 10.0, 2.0, 2.0] * 6
        weekday_forecast = forecast_demand(pattern).daily_demand
        weekend_forecast = forecast_demand(pattern + [10.0] * 5).daily_demand
        self.assertAlmostEqual(weekday_forecast, 10.0, places=1)
        self.assertAlmostEqual(weekend_forecast, 2.0, places=1)

    def test_short_or_zero_history_falls_back_to_wma(self):
        short = [3.0, 4.0, 5.0, 6.0, 7.0]
        self.assertEqual(forecast_demand(short), forecast_wma(short))
        zero_start = [0.0] * 7 + [5.0] * 14
        self.assertEqual(forecast_demand(zero_start), forecast_wma(zero_start))
        self.assertGreater(forecast_demand(zero_start).daily_demand, 0.0)
        long_series = [4.0] * 30
        self.assertEqual(forecast_demand(long_series, use_seasonal=False), forecast_wma(long_series))


class ExpiryTests(unittest.TestCase):
    def test_detects_waste(self):
        batch = Batch("Medicine X", "B", 100, TODAY + timedelta(days=40))
        risks = expiry_risks([batch], 2.0, TODAY)
        self.assertEqual(risks[0].projected_waste, 20)

    def test_no_waste_when_consumed_in_time(self):
        batch = Batch("Medicine X", "B", 50, TODAY + timedelta(days=60))
        self.assertEqual(expiry_risks([batch], 2.0, TODAY)[0].projected_waste, 0)

    def test_expired_batch_flagged(self):
        batch = Batch("Medicine X", "B", 10, TODAY - timedelta(days=1))
        self.assertEqual(expiry_risks([batch], 2.0, TODAY)[0].action, "DISCARD_EXPIRED")


class RedistributionTests(unittest.TestCase):
    def setUp(self):
        self.ds = scenario()
        self.demand = {k: forecast_demand(h).daily_demand for k, h in self.ds.history.items()}

    def test_challenge_example(self):
        transfers = propose_transfers(self.ds, self.demand, {("B", "Medicine X"): 20})
        self.assertEqual(len(transfers), 1)
        t = transfers[0]
        self.assertEqual((t.from_facility, t.to_facility), ("B", "A"))
        self.assertGreater(t.qty, 0)
        self.assertEqual(t.status, "PENDING_APPROVAL")
        self.assertTrue(t.arrives_before_stockout)

    def test_never_drains_donor_below_buffer(self):
        t = propose_transfers(self.ds, self.demand)[0]
        donor_reserve = 2.0 * (5 + 7)
        self.assertGreaterEqual(100 - t.qty, donor_reserve)

    def test_short_shelf_life_blocks_transfer(self):
        ds = scenario(b_expiry_days=10)
        demand = {k: forecast_demand(h).daily_demand for k, h in ds.history.items()}
        transfers = propose_transfers(ds, demand)
        # B's batch is too close to expiry to be useful on arrival, so B must not donate.
        self.assertFalse([t for t in transfers if t.from_facility == "B"])

    def test_approval_requires_named_approver(self):
        t = propose_transfers(self.ds, self.demand)[0]
        with self.assertRaises(ValueError):
            approve_transfer(t, "   ")
        approve_transfer(t, "Dr. Rao")
        self.assertEqual(t.status, "APPROVED")
        with self.assertRaises(ValueError):
            approve_transfer(t, "Dr. Rao")


class ProcurementTests(unittest.TestCase):
    def test_critical_order_for_low_stock(self):
        ds = scenario()
        demand = {k: forecast_demand(h).daily_demand for k, h in ds.history.items()}
        orders = plan_procurement(ds, demand)
        a = next(o for o in orders if o.facility == "A")
        self.assertEqual(a.urgency, "CRITICAL")
        self.assertGreater(a.qty, 0)

    def test_incoming_transfer_reduces_order(self):
        ds = scenario()
        demand = {k: forecast_demand(h).daily_demand for k, h in ds.history.items()}
        base = next(o for o in plan_procurement(ds, demand) if o.facility == "A").qty
        reduced = [o for o in plan_procurement(ds, demand, {("A", "Medicine X"): 3}) if o.facility == "A"]
        self.assertLess(reduced[0].qty, base)

    def test_large_incoming_transfer_removes_need_to_order(self):
        ds = scenario()
        demand = {k: forecast_demand(h).daily_demand for k, h in ds.history.items()}
        orders = plan_procurement(ds, demand, {("A", "Medicine X"): 10})
        self.assertFalse([o for o in orders if o.facility == "A"])


class EngineTests(unittest.TestCase):
    def test_simulation_is_reproducible(self):
        a, b = simulate(seed=7), simulate(seed=7)
        self.assertEqual(a.history, b.history)
        self.assertEqual([x.qty for x in a.batches], [x.qty for x in b.batches])

    def test_full_report_on_simulated_data(self):
        report = analyze(simulate(seed=42))
        self.assertGreater(len(report.alerts), 0)
        for alert in report.alerts:
            self.assertTrue(alert.explanation)
        for t in report.transfers:
            self.assertEqual(t.status, "PENDING_APPROVAL")
            self.assertNotEqual(t.from_facility, t.to_facility)
        self.assertIn('"alerts"', report.to_json())

    def test_validation_rejects_bad_data(self):
        ds = scenario()
        ds.batches.append(Batch("Medicine X", "A", -5, TODAY))
        with self.assertRaises(ValueError):
            ds.validate()

    def test_simulate_challenge_matches_prompt_stocks_and_risks(self):
        ds = simulate_challenge()
        self.assertEqual([f.id for f in ds.facilities], ["A", "B", "C"])
        self.assertEqual([ds.stock(fid, "Medicine X") for fid in ("A", "B", "C")], [5, 100, 20])
        self.assertEqual([ds.stock(fid, "Medicine Y") for fid in ("A", "B", "C")], [80, 10, 15])
        self.assertEqual([ds.stock(fid, "Medicine Z") for fid in ("A", "B", "C")], [20, 15, 120])
        report = analyze(ds)
        ax = next(a for a in report.alerts if a.facility == "A" and a.medicine == "Medicine X")
        self.assertAlmostEqual(ax.days_cover, 4.0, places=1)
        bx = next(e for e in report.expiry if e["facility"] == "B" and e["medicine"] == "Medicine X")
        self.assertGreater(bx["projected_waste"], 0)
        self.assertTrue(any(t.from_facility == "B" and t.to_facility == "A" and t.medicine == "Medicine X" for t in report.transfers))

    def test_default_network_simulation_has_calmer_alert_count(self):
        report = analyze(simulate(seed=42))
        self.assertGreaterEqual(len(report.alerts), 5)
        self.assertLessEqual(len(report.alerts), 8)
        self.assertGreaterEqual(len(report.orders), 1)

    def test_dataset_index_refreshes_when_batches_change(self):
        ds = scenario()
        self.assertEqual(ds.stock("A", "Medicine X"), 5)
        ds.batches.append(Batch("Medicine X", "A", 12, TODAY + timedelta(days=30)))
        self.assertEqual(ds.stock("A", "Medicine X"), 17)
        self.assertEqual(len(ds.usable_batches("A", "Medicine X")), 2)
        self.assertEqual(len(ds.group_batches()[("A", "Medicine X")]), 2)


if __name__ == "__main__":
    unittest.main()
