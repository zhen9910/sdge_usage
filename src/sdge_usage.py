import csv
import openpyxl
import holidays
import datetime
import sys
import math

us_holidays = holidays.US()

def get_time_periods(date, time):

    hour = time.hour
    weekend = date.weekday() >= 5
    holiday = date in us_holidays

    match hour:
        case hour if hour >= 0 and hour < 6:
            time_period = "Super Off Peak"
        case hour if hour >= 6 and hour < 10:
            time_period = "Super Off Peak" if (weekend or holiday) else "Off Peak"
        case hour if hour >= 10 and hour < 14:
            time_period = "Super Off Peak"
        case hour if hour >= 16 and hour < 21:
            time_period = "On Peak"
        case _:
            time_period = "Off Peak"

    return time_period


def parse_date(value):
    if isinstance(value, str):
        return datetime.datetime.strptime(value.strip(), "%m/%d/%Y")
    return value


def parse_time(value):
    if isinstance(value, str):
        return datetime.datetime.strptime(value.strip(), "%I:%M %p").time()
    return value


def iter_rows_xlsx(filename):
    wb = openpyxl.load_workbook(filename)
    sheet = wb.active
    for row in sheet.iter_rows(values_only=True):
        yield [cell for cell in row]


def iter_rows_csv(filename):
    with open(filename, newline='', encoding='utf-8-sig') as f:
        reader = csv.reader(f)
        for row in reader:
            while len(row) < 7:
                row.append(None)
            yield row


def iter_rows_csv_stream(stream):
    text = stream.read().decode('utf-8-sig')
    reader = csv.reader(text.splitlines())
    for row in reader:
        while len(row) < 7:
            row.append(None)
        yield row


def iter_rows_xlsx_stream(stream):
    wb = openpyxl.load_workbook(stream)
    sheet = wb.active
    for row in sheet.iter_rows(values_only=True):
        yield [cell for cell in row]


def process(rows):
    """Process rows and return a result dict, or raise ValueError on bad input."""
    meter_number = None
    total_usage = 0
    reading_start = ""
    reading_end = ""
    super_off_peak_kwh = 0
    off_peak_kwh = 0
    on_peak_kwh = 0

    all_rows = list(rows)

    # Pass 1: metadata
    for row in all_rows:
        key = str(row[0]).strip() if row[0] is not None else ""
        match key:
            case "Meter Number":
                val = str(row[1]).strip() if row[1] is not None else ""
                if val != "Date":
                    meter_number = val.lstrip("0") or val
            case "Reading Start":
                reading_start = row[1]
            case "Reading End":
                reading_end = row[1]
            case "Total Usage":
                total_usage = float(row[1])

    if meter_number is None:
        raise ValueError("Could not find Meter Number in file")

    # Pass 2: usage data
    for row in all_rows:
        val = str(row[0]).strip().lstrip("0") if row[0] is not None else ""
        if val == meter_number:
            date = parse_date(row[1])
            time = parse_time(row[2])
            kwh = float(row[6])
            time_period = get_time_periods(date, time)
            match time_period:
                case "Super Off Peak":
                    super_off_peak_kwh += kwh
                case "Off Peak":
                    off_peak_kwh += kwh
                case "On Peak":
                    on_peak_kwh += kwh

    total_kwh = super_off_peak_kwh + off_peak_kwh + on_peak_kwh
    warning = None
    if not math.isclose(total_kwh, total_usage, rel_tol=1e-6):
        warning = f"Categorized total {total_kwh:.4f} kWh does not match reported total {total_usage:.4f} kWh"

    return {
        "meter_number": meter_number,
        "reading_start": reading_start,
        "reading_end": reading_end,
        "super_off_peak_kwh": round(super_off_peak_kwh, 4),
        "off_peak_kwh": round(off_peak_kwh, 4),
        "on_peak_kwh": round(on_peak_kwh, 4),
        "total_kwh": round(total_kwh, 4),
        "warning": warning,
    }


_PERIOD_KEYS = {
    "Super Off Peak": "super_off_peak_kwh",
    "Off Peak": "off_peak_kwh",
    "On Peak": "on_peak_kwh",
}


def parse_readings(rows):
    """Return (meter_number, [(interval_start, kwh), ...]) from export rows.

    Uses the same meter detection as process(); raises ValueError when the
    file has no Meter Number.
    """
    all_rows = list(rows)
    meter_number = None
    for row in all_rows:
        key = str(row[0]).strip() if row[0] is not None else ""
        if key == "Meter Number":
            val = str(row[1]).strip() if row[1] is not None else ""
            if val != "Date":
                meter_number = val.lstrip("0") or val
    if meter_number is None:
        raise ValueError("Could not find Meter Number in file")

    readings = []
    for row in all_rows:
        val = str(row[0]).strip().lstrip("0") if row[0] is not None else ""
        if val == meter_number:
            day = parse_date(row[1])
            if isinstance(day, datetime.datetime):
                day = day.date()
            readings.append((datetime.datetime.combine(day, parse_time(row[2])), float(row[6])))
    return meter_number, readings


def _empty_totals() -> dict:
    return {key: 0.0 for key in _PERIOD_KEYS.values()}


def _rounded(totals: dict) -> dict:
    out = {key: round(value, 4) for key, value in totals.items()}
    out["total_kwh"] = round(sum(totals.values()), 4)
    return out


def summarize(readings) -> dict:
    """Sum (interval_start, kwh) readings per EV-TOU-5 period, overall and per day.

    The result can be passed straight to get_charging_recommendation().
    """
    totals = _empty_totals()
    per_day: dict[datetime.date, dict] = {}
    for ts, kwh in readings:
        key = _PERIOD_KEYS[get_time_periods(ts, ts.time())]
        totals[key] += kwh
        per_day.setdefault(ts.date(), _empty_totals())[key] += kwh

    result = _rounded(totals)
    result["daily"] = [
        {"date": day.isoformat(), **_rounded(day_totals)}
        for day, day_totals in sorted(per_day.items())
    ]
    return result


def get_charging_recommendation(result: dict) -> dict:
    """Return the best EV charging window based on solar surplus this period.

    A negative kWh value means net solar export (surplus); we prefer to charge
    during whichever period has the most surplus, because that maximises
    self-consumption and minimises grid draw.

    Super Off-Peak  midnight–6 AM   (always cheapest even without surplus)
    Off-Peak        9 PM–midnight
    """
    sop = result.get("super_off_peak_kwh", 0.0)
    op = result.get("off_peak_kwh", 0.0)

    if sop < 0:
        return {
            "recommended_period": "Super Off-Peak",
            "charge_start": 0,
            "charge_end": 6,
            "surplus_kwh": round(abs(sop), 4),
            "reason": (
                f"Super Off-Peak has {abs(sop):.1f} kWh solar surplus. "
                "Charging midnight\u20136 AM maximises self-consumption."
            ),
        }
    elif op < 0:
        return {
            "recommended_period": "Off-Peak",
            "charge_start": 21,
            "charge_end": 24,
            "surplus_kwh": round(abs(op), 4),
            "reason": (
                f"Off-Peak has {abs(op):.1f} kWh solar surplus. "
                "Charging 9\u202fPM\u2013midnight uses that surplus cheaply."
            ),
        }
    else:
        return {
            "recommended_period": "Super Off-Peak",
            "charge_start": 0,
            "charge_end": 6,
            "surplus_kwh": 0.0,
            "reason": (
                "No solar surplus yet this period. "
                "Super Off-Peak (midnight\u20136\u202fAM) is still the cheapest window."
            ),
        }


if __name__ == '__main__':

    if len(sys.argv) != 2:
        print("Usage: python src/sdge_usage.py filename")
        sys.exit(1)

    filename = sys.argv[1]
    print(f"\n\nReading file: {filename}\n\n")

    if filename.lower().endswith(".csv"):
        rows = iter_rows_csv(filename)
    elif filename.lower().endswith(".xlsx"):
        rows = iter_rows_xlsx(filename)
    else:
        print("Error: unsupported file type. Use .xlsx or .csv")
        sys.exit(1)

    result = process(rows)
    print(f"Meter Number: {result['meter_number']}")
    print(f"\n\nElectricity usage from {result['reading_start']} to {result['reading_end']}\n\n")
    print(f"Super Off Peak net usage (kwh): {result['super_off_peak_kwh']}")
    print(f"Off Peak net usage (kwh):       {result['off_peak_kwh']}")
    print(f"On Peak net usage (kwh):        {result['on_peak_kwh']}\n")
    print(f"Total net usage (kwh):          {result['total_kwh']}")
    if result['warning']:
        print(f"\nWarning: {result['warning']}")
