import io
from uuid import UUID
from unittest.mock import Mock

import fitz
import pytest
import requests

from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError

from app import app
from db_models import Report, User, db

AUTH_HEADERS = {"Authorization": "Bearer test-token"}  # accepted by conftest.py
REPORT_LINES = [
    "Date Collected: 01/21/2025",
    "Hemoglobin 13.5 g/dL 12.0 - 15.5",
    "Glucose 130 mg/dL 70 - 99",
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "UPLOAD_FOLDER", tmp_path / "uploads")
    monkeypatch.setitem(app.config, "RECORDS_FOLDER", tmp_path / "records")
    # Bind this test's requests to a private database, even with a real .env.
    engine = create_engine("sqlite://")
    with app.app_context():
        monkeypatch.setitem(db.engines, None, engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        conn.exec_driver_sql("""CREATE TABLE users (
            id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL)""")
        conn.exec_driver_sql("""CREATE TABLE reports (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
            original_filename TEXT NOT NULL, stored_filename TEXT, test_date DATE,
            status TEXT NOT NULL, created_at DATETIME NOT NULL)""")
    yield app.test_client()
    engine.dispose()


def make_pdf(lines):
    doc = fitz.open()
    page = doc.new_page()
    for i, line in enumerate(lines):
        page.insert_text((72, 72 + 14 * i), line)
    return doc.tobytes()


def upload_and_parse(client):
    """Upload and parse without logging in, as a visitor would."""
    res = client.post("/api/upload", data={"file": (io.BytesIO(make_pdf(REPORT_LINES)), "report.pdf")})
    assert res.status_code == 201
    upload_id = res.json["upload_id"]
    res = client.post(f"/api/uploads/{upload_id}/parse")
    assert res.status_code == 200
    return upload_id, res.json["document"]


def save(client, upload_id, filename="my report.pdf", **extra):
    return client.post("/api/records", headers=AUTH_HEADERS,
                       json={"upload_id": upload_id, "filename": filename, **extra})


def test_parsing_does_not_save(client):
    upload_and_parse(client)
    assert client.get("/api/records", headers=AUTH_HEADERS).json["records"] == []


def test_save_adds_record_to_dashboard(client):
    upload_id, document = upload_and_parse(client)
    res = save(client, upload_id)
    assert res.status_code == 201
    saved = res.json["record"]

    records = client.get("/api/records", headers=AUTH_HEADERS).json["records"]
    assert [r["id"] for r in records] == [saved["id"]]
    record = records[0]
    assert record["original_filename"] == "my_report.pdf"
    assert record["test_date"] == "2025-01-21"
    assert record["report_date"]["label"] == "Collected"
    assert record["status"] == "parsed"
    assert record["summary"] == {"tests": 2, "in_range": 1, "out_of_range": 1, "no_range": 0}
    assert "document" not in record  # the list stays small

    full = client.get(f"/api/records/{record['id']}", headers=AUTH_HEADERS).json["record"]
    assert full["document"]["results"] == document["results"]
    assert full["confirmed_results"] is None


def test_save_keeps_corrected_results(client):
    upload_id, document = upload_and_parse(client)
    corrected = [dict(r) for r in document["results"] if not r.get("derived")]
    glucose = next(r for r in corrected if r["canonical"] == "Glucose")
    glucose.update(value=85, value_text="85", flag=None)

    record = save(client, upload_id, results=corrected).json["record"]
    assert record["status"] == "reviewed"
    assert record["summary"]["in_range"] == 2

    full = client.get(f"/api/records/{record['id']}", headers=AUTH_HEADERS).json["record"]
    saved_glucose = next(r for r in full["confirmed_results"] if r["canonical"] == "Glucose")
    assert saved_glucose["value"] == 85
    assert full["confirmed_analyses"] is not None


def test_save_runs_models_with_the_patient(client):
    upload_id, document = upload_and_parse(client)
    corrected = [dict(r) for r in document["results"] if not r.get("derived")]
    patient = {"age": 50, "sex": "female", "height_cm": 165, "weight_kg": 70}

    record = save(client, upload_id, results=corrected, patient=patient).json["record"]
    assert "confirmed_overall" not in record  # the list stays small

    full = client.get(f"/api/records/{record['id']}", headers=AUTH_HEADERS).json["record"]
    assert full["patient"]["age"] == 50 and full["patient"]["bmi"] == 25.7
    assert isinstance(full["confirmed_overall"], list)
    # Every charted value is a computed model output.
    outputs = full["confirmed_overall"] + [m for a in full["confirmed_analyses"] for m in a["models"]]
    assert {v["name"] for v in record["model_values"]} == {m["name"] for m in outputs if m.get("value") is not None}


def test_saving_twice_returns_the_same_record(client):
    upload_id, _ = upload_and_parse(client)
    first = save(client, upload_id).json["record"]["id"]
    res = save(client, upload_id)
    assert res.status_code == 200
    assert res.json["record"]["id"] == first
    assert len(client.get("/api/records", headers=AUTH_HEADERS).json["records"]) == 1


def test_records_newest_first(client):
    first = save(client, upload_and_parse(client)[0], "first.pdf").json["record"]["id"]
    second = save(client, upload_and_parse(client)[0], "second.pdf").json["record"]["id"]
    records = client.get("/api/records", headers=AUTH_HEADERS).json["records"]
    assert [r["id"] for r in records] == [second, first]


def test_record_pdf_is_the_original(client):
    record_id = save(client, upload_and_parse(client)[0]).json["record"]["id"]
    res = client.get(f"/api/records/{record_id}/pdf", headers=AUTH_HEADERS)
    assert res.status_code == 200
    assert res.mimetype == "application/pdf"
    assert res.data.startswith(b"%PDF-")


def test_delete_record_removes_it_and_its_pdf(client):
    record_id = save(client, upload_and_parse(client)[0]).json["record"]["id"]
    assert client.delete(f"/api/records/{record_id}", headers=AUTH_HEADERS).status_code == 200
    assert client.get("/api/records", headers=AUTH_HEADERS).json["records"] == []
    assert client.get(f"/api/records/{record_id}/pdf", headers=AUTH_HEADERS).status_code == 404
    assert list((app.config["RECORDS_FOLDER"] / "pdfs").iterdir()) == []


def test_users_only_see_their_own_records(client, monkeypatch):
    record_id = save(client, upload_and_parse(client)[0]).json["record"]["id"]

    other = Mock(status_code=200, ok=True)
    other.json.return_value = {"id": "22222222-2222-2222-2222-222222222222"}
    monkeypatch.setattr(requests, "get", Mock(return_value=other))

    assert client.get("/api/records", headers=AUTH_HEADERS).json["records"] == []
    for method in (client.get, client.delete):
        assert method(f"/api/records/{record_id}", headers=AUTH_HEADERS).status_code == 404
    assert client.get(f"/api/records/{record_id}/pdf", headers=AUTH_HEADERS).status_code == 404


def test_saving_and_records_require_login(client):
    upload_id, _ = upload_and_parse(client)
    assert client.post("/api/records", json={"upload_id": upload_id}).status_code == 401
    assert client.get("/api/records").status_code == 401


@pytest.mark.parametrize("body, status", [
    ({}, 400),
    ({"upload_id": "../../secret"}, 400),
    ({"upload_id": "0" * 32}, 404),
])
def test_save_rejects_bad_uploads(client, body, status):
    assert client.post("/api/records", headers=AUTH_HEADERS, json=body).status_code == status


def test_save_rejects_malformed_results(client):
    upload_id, _ = upload_and_parse(client)
    assert save(client, upload_id, results="nope").status_code == 400


@pytest.mark.parametrize("record_id", ["not-hex", "..%2F..%2Fsecret"])
def test_malformed_record_id(client, record_id):
    assert client.get(f"/api/records/{record_id}", headers=AUTH_HEADERS).status_code == 404


def test_metadata_belongs_to_authenticated_user(client):
    upload_id, document = upload_and_parse(client)
    results = [r for r in document["results"] if not r.get("derived")]
    first = save(client, upload_id, results=results).json["record"]
    assert save(client, upload_id).status_code == 200
    with app.app_context():
        report = Report.query.one()
        user = User.query.one()
        assert user.email == "test@example.com"
        assert report.id == UUID(first["id"])
        assert report.user_id == user.id == UUID(first["user_id"])
        assert report.original_filename == first["original_filename"]
        assert report.stored_filename == first["stored_filename"]
        assert report.test_date.isoformat() == first["test_date"]
        assert report.status == "reviewed"
        assert report.created_at is not None
    assert client.delete(f"/api/records/{first['id']}", headers=AUTH_HEADERS).status_code == 200
    with app.app_context():
        assert Report.query.count() == 0


def test_failed_database_write_can_be_retried(client):
    upload_id, _ = upload_and_parse(client)

    def fail_insert(*args):
        raise SQLAlchemyError("simulated database failure")

    event.listen(Report, "before_insert", fail_insert)
    try:
        assert save(client, upload_id).status_code == 503
    finally:
        event.remove(Report, "before_insert", fail_insert)
    with app.app_context():
        assert Report.query.count() == User.query.count() == 0
    local = client.get("/api/records", headers=AUTH_HEADERS).json["records"]
    assert len(local) == 1
    (app.config["UPLOAD_FOLDER"] / f"{upload_id}.pdf").unlink()
    assert save(client, upload_id).status_code == 200
    with app.app_context():
        assert Report.query.one().id == UUID(local[0]["id"])


def test_failed_local_write_leaves_no_metadata_or_pdf(client, monkeypatch):
    def fail_write(*args):
        raise OSError("simulated disk failure")

    monkeypatch.setattr("records._save", fail_write)
    assert save(client, upload_and_parse(client)[0]).status_code == 500
    assert list((app.config["RECORDS_FOLDER"] / "pdfs").iterdir()) == []
    with app.app_context():
        assert Report.query.count() == 0


def test_local_development_save_skips_database(client, monkeypatch):
    monkeypatch.setitem(app.config, "SUPABASE_DISABLED", True)
    assert save(client, upload_and_parse(client)[0]).status_code == 201
    with app.app_context():
        assert Report.query.count() == User.query.count() == 0


# --- Trends ---

def save_report(client, lines, filename="report.pdf", reviewed=None):
    """Upload, parse and save a report with these lines. `reviewed(results)` can
    correct the parsed results before saving, as the review step would."""
    res = client.post("/api/upload", data={"file": (io.BytesIO(make_pdf(lines)), filename)})
    upload_id = res.json["upload_id"]
    document = client.post(f"/api/uploads/{upload_id}/parse").json["document"]
    extra = {}
    if reviewed is not None:
        extra["results"] = reviewed([dict(r) for r in document["results"] if not r.get("derived")])
    res = save(client, upload_id, filename, **extra)
    assert res.status_code == 201
    return res.json["record"]


def trends(client):
    res = client.get("/api/records/trends", headers=AUTH_HEADERS)
    assert res.status_code == 200
    return res.json["trends"]


def test_trends_empty_without_reports(client):
    assert trends(client) == {}


def test_trends_follow_each_biomarker_oldest_first(client):
    # Saved newest first, to show points are ordered by test date, not save order.
    later = save_report(client, ["Date Collected: 06/15/2025", "Glucose 110 mg/dL 70 - 99"], "june.pdf")
    earlier = save_report(client, REPORT_LINES, "january.pdf")

    glucose = trends(client)["Glucose"]
    assert glucose["unit"] == "mg/dL"
    assert glucose["panel"] == "cmp" and glucose["panel_name"]
    assert [(p["date"], p["value"], p["status"], p["record_id"], p["filename"]) for p in glucose["points"]] == [
        ("2025-01-21", 130, "HIGH", earlier["id"], "january.pdf"),
        ("2025-06-15", 110, "HIGH", later["id"], "june.pdf"),
    ]
    assert all(p["dated"] and (p["ref_low"], p["ref_high"]) == (70, 99) for p in glucose["points"])
    # Hemoglobin was only on one report.
    assert len(trends(client)["Hemoglobin"]["points"]) == 1


def test_trends_use_canonical_units_and_convert_the_range(client):
    save_report(client, ["Date Collected: 01/21/2025", "Total Cholesterol 5.0 mmol/L 3.0 - 5.2"])
    (point,) = trends(client)["Total Cholesterol"]["points"]
    assert trends(client)["Total Cholesterol"]["unit"] == "mg/dL"
    assert point["value"] == 193.35
    assert (point["ref_low"], point["ref_high"]) == (116.01, 201.084)
    # The tooltip shows the value as printed.
    assert (point["value_text"], point["original_unit"]) == ("5.0", "mmol/L")


def test_trends_skip_word_answers_and_derived_values(client):
    save_report(client, [
        "Date Collected: 01/21/2025",
        "Total Cholesterol 200 mg/dL 100 - 199",
        "HDL Cholesterol 50 mg/dL 40 - 60",
        "HIV I & II Antibodies Non Reactive",
    ])
    names = set(trends(client))
    assert {"Total Cholesterol", "HDL Cholesterol"} <= names
    assert "Non-HDL Cholesterol" not in names  # derived
    assert "HIV Ab/Ag" not in names  # word answer


def test_trends_fall_back_to_save_date_without_a_test_date(client):
    record = save_report(client, ["Date Collected: 03/04/2025", "Glucose 90 mg/dL 70 - 99"])
    assert record["test_date"] is None  # 3 April or 4 March?
    (point,) = trends(client)["Glucose"]["points"]
    assert point["dated"] is False
    assert point["date"] == record["created_at"][:10]


def test_trends_use_reviewed_results(client):
    def correct(results):
        glucose = next(r for r in results if r["canonical"] == "Glucose")
        glucose.update(value=85, value_text="85", flag=None)
        return results

    save_report(client, REPORT_LINES, reviewed=correct)
    (point,) = trends(client)["Glucose"]["points"]
    assert (point["value"], point["status"]) == (85, "normal")


def test_trends_flag_implausible_values(client):
    save_report(client, ["Date Collected: 01/21/2025", "Glucose 9000 mg/dL 70 - 99"])
    (point,) = trends(client)["Glucose"]["points"]
    assert point["suspect"] is True


def test_trends_require_login_and_are_per_user(client, monkeypatch):
    assert client.get("/api/records/trends").status_code == 401
    save_report(client, REPORT_LINES)

    other = Mock(status_code=200, ok=True)
    other.json.return_value = {"id": "22222222-2222-2222-2222-222222222222"}
    monkeypatch.setattr(requests, "get", Mock(return_value=other))
    assert trends(client) == {}
