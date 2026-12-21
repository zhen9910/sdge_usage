import unittest
import datetime
from sdge_usage import get_time_periods, get_charging_recommendation, parse_readings, summarize

date_format = "%m/%d/%Y"

class UnitTest(unittest.TestCase):
    def test_1(self):
        date_string = "04/06/2023"
        time_string = "03:40 PM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "Off Peak")

    def test_2(self):
        date_string = "04/06/2023"
        time_string = "10:40 AM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "Super Off Peak")

    def test_3(self):
        date_string = "04/06/2023"
        time_string = "8:40 PM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "On Peak")

    def test_4(self):   # holiday super off peak
        date_string = "07/04/2023"
        time_string = "08:40 AM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "Super Off Peak")

    def test_5(self):   # weenend super off peak
        date_string = "04/08/2023"
        time_string = "08:40 AM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "Super Off Peak")

    def test_6(self):   # weekday July (not March/April), midday 10am-2pm should be Super Off Peak year-round
        date_string = "07/05/2023"
        time_string = "11:00 AM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "Super Off Peak")

    def test_7(self):   # weekday November (not March/April), midday 10am-2pm should be Super Off Peak year-round
        date_string = "11/15/2023"
        time_string = "01:30 PM"
        datetime_object = datetime.datetime.strptime(date_string, date_format)
        time_obj = datetime.datetime.strptime(time_string, '%I:%M %p').time()
        self.assertEqual(get_time_periods(datetime_object, time_obj), "Super Off Peak")


class TestChargingRecommendation(unittest.TestCase):
    def test_super_off_peak_surplus(self):
        result = {"super_off_peak_kwh": -142.3, "off_peak_kwh": 10.0}
        rec = get_charging_recommendation(result)
        self.assertEqual(rec["recommended_period"], "Super Off-Peak")
        self.assertEqual(rec["charge_start"], 0)
        self.assertEqual(rec["charge_end"], 6)
        self.assertGreater(rec["surplus_kwh"], 0)

    def test_off_peak_surplus_when_sop_positive(self):
        result = {"super_off_peak_kwh": 10.0, "off_peak_kwh": -38.1}
        rec = get_charging_recommendation(result)
        self.assertEqual(rec["recommended_period"], "Off-Peak")
        self.assertEqual(rec["charge_start"], 21)
        self.assertEqual(rec["charge_end"], 24)
        self.assertGreater(rec["surplus_kwh"], 0)

    def test_no_surplus_defaults_to_super_off_peak(self):
        result = {"super_off_peak_kwh": 50.0, "off_peak_kwh": 30.0}
        rec = get_charging_recommendation(result)
        self.assertEqual(rec["recommended_period"], "Super Off-Peak")
        self.assertEqual(rec["surplus_kwh"], 0.0)

READINGS_ROWS = [
    ["Name", "Test User", None, None, None, None, None],
    ["Meter Number", "0012345", None, None, None, None, None],
    ["Reading Start", "12/16/2026", None, None, None, None, None],
    ["Reading End", "12/16/2026", None, None, None, None, None],
    ["Total Usage", "1.0", None, None, None, None, None],
    ["Meter Number", "Date", "Start Time", "Duration", "Consumption", "Generation", "Net"],
    ["0012345", "12/16/2026", "11:00 AM", "15", "0", "1.5", "-1.5"],
    ["0012345", "12/16/2026", "5:00 PM", "15", "2.0", "0", "2.0"],
    ["0012345", "12/16/2026", "10:00 PM", "15", "0.5", "0", "0.5"],
]


class TestReadings(unittest.TestCase):
    def test_parse_readings_strips_meter_zeros(self):
        meter, readings = parse_readings(READINGS_ROWS)
        self.assertEqual(meter, "12345")
        self.assertEqual(len(readings), 3)
        self.assertEqual(readings[0], (datetime.datetime(2026, 12, 16, 11, 0), -1.5))

    def test_parse_readings_requires_meter(self):
        with self.assertRaises(ValueError):
            parse_readings([["foo", "bar", None, None, None, None, None]])

    def test_summarize_buckets_by_period(self):
        _, readings = parse_readings(READINGS_ROWS)
        s = summarize(readings)
        self.assertEqual(s["super_off_peak_kwh"], -1.5)
        self.assertEqual(s["on_peak_kwh"], 2.0)
        self.assertEqual(s["off_peak_kwh"], 0.5)
        self.assertEqual(s["total_kwh"], 1.0)
        self.assertEqual(len(s["daily"]), 1)
        self.assertEqual(s["daily"][0]["date"], "2026-12-16")
        self.assertEqual(s["daily"][0]["total_kwh"], 1.0)

    def test_summarize_empty(self):
        s = summarize([])
        self.assertEqual(s["total_kwh"], 0.0)
        self.assertEqual(s["super_off_peak_kwh"], 0.0)
        self.assertEqual(s["daily"], [])


if __name__ == '__main__':
    unittest.main()
