"""Saved reports shown on each user's dashboard.

Anyone can upload, parse and analyze a report; saving it needs a login.

The dashboard reads per-user JSON and PDF files. Authenticated saves also
store report metadata in PostgreSQL. A retry syncs an existing local record
using its original UUID, including records saved before database integration.

Routes (all require login):
  POST   /api/records           save an uploaded report: {"upload_id", "filename", "results"?, "patient"?}
  GET    /api/records           the user's saved reports, newest first (summaries, with
                                each model's value in `model_values` for charts)
  GET    /api/records/trends    every numeric biomarker across the user's reports, oldest first
  GET    /api/records/<id>      one saved report, with its full parsed document
  GET    /api/records/<id>/pdf  the original PDF
  DELETE /api/records/<id>      remove a saved report and its PDF
"""

import json
import os
import re
import shutil
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from filelock import FileLock
from sqlalchemy.exc import SQLAlchemyError
from flask import Blueprint, current_app, g, jsonify, request, send_file
from werkzeug.utils import secure_filename

from analysis import available_analyses, report_models
from auth import require_auth
from biomarkers import BIOMARKERS, PANELS
from lab_parser import parse_lab_report
from db_models import Report, User, db
from panels import _members
from units import to_canonical
from reports import MAX_PAGES, UPLOAD_ID_RE, recompute, request_patient
from status import result_status

RECORD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
USER_ID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")

records_bp = Blueprint("records", __name__, url_prefix="/api")



# --- Storage ---

def _records_folder():
    return Path(current_app.config["RECORDS_FOLDER"])


def _pdf_path(record_id):
    return _records_folder() / "pdfs" / f"{record_id}.pdf"


def _user_file(user_id):
    # Supabase user IDs are UUIDs; anything else could escape the folder.
    if not USER_ID_RE.match(str(user_id)):
        raise ValueError("Unexpected user ID")
    return _records_folder() / f"{user_id}.json"


def _load(user_id):
    path = _user_file(user_id)
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _save(user_id, records):
    path = _user_file(user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temporary file first so a crash can't leave half a file.
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(records, f)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _user_lock(user_id):
    path = _user_file(user_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    return FileLock(str(path) + ".lock")


def _sync_metadata(record):
    if current_app.config["SUPABASE_DISABLED"]:
        return

    user_id = UUID(g.auth_user["id"])
    report_id = UUID(record["id"])
    if db.session.get(User, user_id) is None:
        db.session.add(User(id=user_id, email=g.auth_user.get("email")))
        db.session.flush()  # reports.user_id references this row

    report = db.session.get(Report, report_id)
    if report is None:
        db.session.add(Report(
            id=report_id,
            user_id=user_id,
            original_filename=record["original_filename"],
            stored_filename=record["stored_filename"],
            test_date=date.fromisoformat(record["test_date"]) if record["test_date"] else None,
            status=record["status"],
            created_at=datetime.fromisoformat(record["created_at"]),
        ))
    elif report.user_id != user_id:
        raise ValueError("Report owner mismatch")
    db.session.commit()


def _summary_counts(results):
    counts = {"tests": 0, "in_range": 0, "out_of_range": 0, "no_range": 0}
    for r in results:
        if r.get("derived"):
            continue
        counts["tests"] += 1
        status = result_status(r)
        if status == "normal":
            counts["in_range"] += 1
        elif status == "unknown":
            counts["no_range"] += 1
        else:
            counts["out_of_range"] += 1
    return counts


def _model_values(analyses, overall):
    """Each model that produced a value, flattened for the dashboard's charts."""
    outputs = [(None, m) for m in overall or []]
    outputs += [(a["id"], m) for a in analyses or [] for m in a.get("models", [])]
    return [
        {"name": m["name"], "value": m["value"], "unit": m.get("unit"), "band": m.get("band"),
         "panel": panel, "model_version": m.get("model_version")}
        for panel, m in outputs if m.get("value") is not None
    ]


def _build_record(user_id, upload_id, filename, document, num_pages, confirmed_results, patient):
    report_date = document.get("report_date") or {}
    record = {
        "id": uuid4().hex,
        "user_id": user_id,
        "upload_id": upload_id,
        "original_filename": filename,
        "test_date": report_date.get("iso"),
        "report_date": document.get("report_date"),
        "num_pages": num_pages,
        "status": "parsed",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "panels": [
            {"id": p["id"], "name": p["name"], "status": p["status"]}
            for p in document.get("panels", [])
        ],
        "document": document,
        # Results after the user reviewed and corrected them, if they did.
        "confirmed_results": None,
        "confirmed_analyses": None,
        # Models that use the whole report, such as biological age.
        "confirmed_overall": None,
        # Age, sex, height, weight and BMI the analyses were computed with.
        "patient": patient,
        "model_values": [],
    }
    if confirmed_results is not None:
        record["status"] = "reviewed"
        record["confirmed_results"] = confirmed_results
        record["confirmed_analyses"] = available_analyses(confirmed_results, patient)
        record["confirmed_overall"] = report_models(confirmed_results, patient)
        record["model_values"] = _model_values(record["confirmed_analyses"], record["confirmed_overall"])
    record["stored_filename"] = f"pdfs/{record['id']}.pdf"
    record["summary"] = _summary_counts(confirmed_results or document.get("results", []))
    return record


def _without_document(record):
    hidden = ("document", "confirmed_results", "confirmed_analyses", "confirmed_overall")
    return {k: v for k, v in record.items() if k not in hidden}


# Each biomarker's first panel, for grouping the trend picker. Biomarkers in no panel
# (tumor markers, serology, ...) are grouped under "other".
_PANEL_OF = {}
for _panel_id, _panel in PANELS.items():
    for _name in _members(_panel):
        _PANEL_OF.setdefault(_name, _panel_id)
_BIOMARKER_ORDER = {name: i for i, name in enumerate(BIOMARKERS)}


def _record_results(record):
    """The results to chart: the reviewed ones if the user reviewed them, else as parsed.
    Both are enriched (see panels.enrich), so `canonical` and `value_std` are set either way."""
    if record.get("confirmed_results") is not None:
        return record["confirmed_results"]
    return (record.get("document") or {}).get("results", [])


def _ref_std(result, bound):
    """A reference-range bound converted to the same canonical unit as `value_std`."""
    return to_canonical(result["canonical"], result.get(bound), result.get("unit"))[0]


def _trends(records):
    """Canonical name -> {unit, panel, panel_name, order, points}, one point per report
    that measured it, oldest first.

    Only numeric values in a known canonical unit are charted: word answers, derived
    values (computed from other results, not measured), and values whose unit couldn't
    be converted are left out. Reports without a test date use the date they were saved,
    marked `dated: False`. Each point carries its own report's reference range, since
    ranges differ between labs.
    """
    trends = {}
    for record in records:
        dated = record.get("test_date") is not None
        when = record["test_date"] if dated else record["created_at"][:10]
        seen = set()
        for r in _record_results(record):
            name = r.get("canonical")
            if (not name or name in seen or r.get("derived") or r.get("kind") == "text"
                    or r.get("value_std") is None or not r.get("unit_std")):
                continue
            seen.add(name)  # a report that lists a test twice is charted once
            panel = _PANEL_OF.get(name)
            trend = trends.setdefault(name, {
                "unit": r["unit_std"],
                "panel": panel or "other",
                "panel_name": PANELS[panel]["name"] if panel else "Other",
                "order": _BIOMARKER_ORDER.get(name, len(_BIOMARKER_ORDER)),
                "points": [],
            })
            trend["points"].append({
                "date": when,
                "dated": dated,
                "value": r["value_std"],
                "ref_low": _ref_std(r, "ref_low"),
                "ref_high": _ref_std(r, "ref_high"),
                "status": result_status(r),
                "suspect": bool(r.get("suspect")),
                "value_text": r.get("value_text"),
                "original_unit": r.get("unit"),
                "record_id": record["id"],
                "filename": record["original_filename"],
                "created_at": record["created_at"],
            })
    for trend in trends.values():
        trend["points"].sort(key=lambda p: (p["date"], p["created_at"]))
    return trends


def _find(record_id):
    """The signed-in user's record with this ID, or None."""
    if not RECORD_ID_RE.match(record_id):
        return None
    return next((r for r in _load(g.auth_user["id"]) if r["id"] == record_id), None)


# --- Routes ---

@records_bp.route("/records", methods=["POST"])
@require_auth
def save_record():
    body = request.get_json(silent=True) or {}
    upload_id = body.get("upload_id")
    if not isinstance(upload_id, str) or not UPLOAD_ID_RE.match(upload_id):
        return jsonify({"error": "Invalid upload ID"}), 400
    upload = Path(current_app.config["UPLOAD_FOLDER"]) / f"{upload_id}.pdf"

    confirmed = None
    if body.get("results") is not None:
        confirmed = recompute(body["results"])
        if not confirmed:
            return jsonify({"error": "Results are malformed."}), 400

    user_id = g.auth_user["id"]
    filename = secure_filename(str(body.get("filename") or "")) or "report.pdf"

    try:
        with _user_lock(user_id):
            records = _load(user_id)
            record = next((r for r in records if r["upload_id"] == upload_id), None)
            status = 200
            if record is None:
                if not upload.is_file():
                    return jsonify({"error": "This upload is no longer available. Please upload the report again."}), 404
                try:
                    document, num_pages = parse_lab_report(upload.read_bytes(), MAX_PAGES)
                except Exception as e:
                    return jsonify({"error": f"Failed to parse PDF: {e}"}), 400
                if document is None:
                    return jsonify({"error": "No text found in PDF (it may be a scanned image)."}), 400

                record = _build_record(user_id, upload_id, filename, document, num_pages, confirmed,
                                       request_patient())
                pdf = _pdf_path(record["id"])
                pdf.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copyfile(upload, pdf)
                    _save(user_id, records + [record])
                except (OSError, ValueError, TypeError):
                    pdf.unlink(missing_ok=True)
                    raise
                status = 201

            try:
                _sync_metadata(record)
            except (SQLAlchemyError, ValueError):
                db.session.rollback()
                current_app.logger.warning("Report metadata sync failed for %s", record["id"])
                return jsonify({"error": "Report saved locally. Database sync failed. Retry Save Results."}), 503
    except (OSError, ValueError, TypeError):
        return jsonify({"error": "Could not save the report"}), 500

    return jsonify({"record": _without_document(record)}), status


@records_bp.route("/records", methods=["GET"])
@require_auth
def list_records():
    records = sorted(_load(g.auth_user["id"]), key=lambda r: r["created_at"], reverse=True)
    return jsonify({"records": [_without_document(r) for r in records]})


@records_bp.route("/records/trends", methods=["GET"])
@require_auth
def record_trends():
    return jsonify({"trends": _trends(_load(g.auth_user["id"]))})


@records_bp.route("/records/<record_id>", methods=["GET"])
@require_auth
def get_record(record_id):
    record = _find(record_id)
    if record is None:
        return jsonify({"error": "Report not found"}), 404
    return jsonify({"record": record})


@records_bp.route("/records/<record_id>/pdf", methods=["GET"])
@require_auth
def get_record_pdf(record_id):
    record = _find(record_id)
    if record is None:
        return jsonify({"error": "Report not found"}), 404
    path = _pdf_path(record["id"])
    if not path.is_file():
        return jsonify({"error": "The original PDF is no longer stored"}), 404
    return send_file(path, mimetype="application/pdf", download_name=record["original_filename"])


@records_bp.route("/records/<record_id>", methods=["DELETE"])
@require_auth
def delete_record(record_id):
    if not RECORD_ID_RE.match(record_id):
        return jsonify({"error": "Report not found"}), 404
    user_id = g.auth_user["id"]
    with _user_lock(user_id):
        records = _load(user_id)
        if not any(r["id"] == record_id for r in records):
            return jsonify({"error": "Report not found"}), 404
        if not current_app.config["SUPABASE_DISABLED"]:
            try:
                Report.query.filter_by(id=UUID(record_id), user_id=UUID(user_id)).delete()
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return jsonify({"error": "Could not delete report metadata. Retry deletion."}), 503
        _save(user_id, [r for r in records if r["id"] != record_id])
    try:
        _pdf_path(record_id).unlink(missing_ok=True)
    except OSError:
        current_app.logger.exception("Could not delete PDF for record %s", record_id)
    return jsonify({"deleted": record_id})
