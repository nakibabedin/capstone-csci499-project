"""Fill the local dev user's dashboard with sample reports for testing charts.

With DISABLE_SUPABASE=true in backend/.env, every request runs as the dev user
(00000000-0000-0000-0000-000000000000; see auth.py) and saved reports are read from
backend/records/<user>.json. This parses a sample PDF from tests/ and saves it several
times with different test dates and drifting values, so the dashboard has a history
to chart. It touches nothing but the dev user's file and the PDFs it copies.

    python seed_dev_records.py              # 6 reports, refuses if the dev user has reports
    python seed_dev_records.py --replace    # remove the dev user's reports first
    python seed_dev_records.py --clear      # only remove them
    python seed_dev_records.py --count 10 --pdf ../tests/sample_09_high_ratio.pdf
"""

import argparse
import copy
import json
import random
import shutil
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from auth import DEV_USER
from lab_parser import parse_lab_report
from records import _build_record
from reports import MAX_PAGES, recompute

BACKEND = Path(__file__).resolve().parent
RECORDS = BACKEND / "records"
USER_FILE = RECORDS / f"{DEV_USER['id']}.json"
DEFAULT_PDF = BACKEND.parent / "tests" / "1724_fid.pdf"
# Fixed so the age-, sex- and BMI-based models produce values too.
PATIENT = {"age": 45, "sex": "male", "height_cm": 178, "weight_kg": 82, "bmi": 25.9}


def load():
    return json.loads(USER_FILE.read_text(encoding="utf-8")) if USER_FILE.is_file() else []


def clear(records):
    for r in records:
        (RECORDS / "pdfs" / f"{r['id']}.pdf").unlink(missing_ok=True)
    USER_FILE.parent.mkdir(parents=True, exist_ok=True)
    USER_FILE.write_text("[]", encoding="utf-8")
    print(f"Removed {len(records)} report(s) from the dev user.")


def drifted(results, step, rng, trend):
    """Copies of `results` with each number moved along its own trend plus noise.

    The lab's H/L flags are dropped, since they no longer match the new values;
    status then comes from the reference range, as it does for unflagged reports.
    """
    out = []
    for r in results:
        r = copy.deepcopy(r)
        if r.get("derived"):
            continue
        value = r.get("value")
        if isinstance(value, (int, float)) and not (r.get("value_text") or "").startswith(("<", ">")):
            slope = trend.setdefault(r["test"], rng.uniform(-0.06, 0.06))
            new = value * (1 + slope * step + rng.gauss(0, 0.03))
            decimals = len(str(value).split(".")[1]) if "." in str(value) else 0
            new = round(max(new, 0), decimals)
            new = int(new) if decimals == 0 else new
            r["value"], r["value_text"], r["flag"] = new, str(new), None
        out.append(r)
    return recompute(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--months", type=int, default=2, help="months between reports")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--clear", action="store_true")
    args = parser.parse_args()

    existing = load()
    if args.clear:
        clear(existing)
        return
    if existing and not args.replace:
        sys.exit(f"The dev user already has {len(existing)} report(s). Use --replace or --clear.")
    if existing:
        clear(existing)

    document, num_pages = parse_lab_report(args.pdf.read_bytes(), MAX_PAGES)
    if document is None:
        sys.exit(f"No text found in {args.pdf}")

    rng = random.Random(args.seed)
    trend = {}
    today = date.today()
    records = []
    for i in range(args.count):
        step = i - (args.count - 1)  # 0 for the newest report
        tested = today + timedelta(days=30 * args.months * step)
        results = drifted(document["results"], i, rng, trend)
        doc = copy.deepcopy(document)
        # The newest report has no readable date, to show how undated reports look.
        undated = i == args.count - 1 and args.count > 2
        doc["report_date"] = (
            {"label": "Date", "text": tested.strftime("%m/%d/%Y"), "iso": None}
            if undated else
            {"label": "Collected", "text": tested.strftime("%d %b %Y"), "iso": tested.isoformat()}
        )
        upload_id = uuid4().hex
        record = _build_record(DEV_USER["id"], upload_id, f"sample-{tested.isoformat()}.pdf",
                               doc, num_pages, results, PATIENT)
        record["created_at"] = datetime.combine(tested, time(12), timezone.utc).isoformat()
        (RECORDS / "pdfs").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.pdf, RECORDS / "pdfs" / f"{record['id']}.pdf")
        records.append(record)
        s = record["summary"]
        print(f"  {tested}{' (undated)' if undated else ''}: {s['tests']} tests, "
              f"{s['in_range']} in range, {s['out_of_range']} out of range, {s['no_range']} no range")

    USER_FILE.write_text(json.dumps(records), encoding="utf-8")
    print(f"Saved {len(records)} report(s) for the dev user from {args.pdf.name}.")


if __name__ == "__main__":
    main()
