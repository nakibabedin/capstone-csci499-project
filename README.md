# CS499 Project

A web app that reads a blood test report and explains it. You upload a lab report
PDF; the backend parses each result, groups the results into panels (CBC, liver,
kidney, lipids and more) and analyzes each panel with published clinical formulas
and a trained fatty liver risk model. A local LLM writes a plain-language summary
of any panel. Signed-in users can save reports to a dashboard that charts their
results over time.

React + TypeScript frontend (Vite), Flask backend, Supabase for login and
PostgreSQL, and a separate `ml/` environment for the notebooks that build the models.

| Folder | What's in it |
| --- | --- |
| `backend/` | Flask API: upload, parsing, panel analysis, summaries, saved reports, login check |
| `backend/models/` | Published formulas (`formulas.py`) and trained models (`trained.py`, `trained/`) |
| `frontend/` | React app: Home, Upload, Dashboard (charts), About and Login pages |
| `ml/` | NHANES notebooks that validate the formulas and train the fatty liver model (see `ml/README.md`) |
| `eval/` | Panel detection scoring against a hand-checked answer key |
| `output/pdf/` | Synthetic blood test reports with expected JSON, used as parser fixtures |
| `tests/` | Sample PDFs for uploading by hand and for `backend/seed_dev_records.py` |

## Quick start (no Supabase needed)

Requires Python 3 and Node `^20.19` or `>=22.12` (`nvm use` picks up `frontend/.nvmrc`).

```sh
# Backend, port 5001
cd backend
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env            # DISABLE_SUPABASE=true by default
venv/bin/python app.py
```

```sh
# Frontend, port 5173 (in a second terminal)
cd frontend
cp .env.example .env            # VITE_DISABLE_SUPABASE=true by default
npm install
npm run dev
```

Open http://localhost:5173. With Supabase disabled there is no login: everyone
is a local dev user, and saved reports are stored as files in `backend/records/`.
To fill the dashboard with a history to chart:

```sh
cd backend
venv/bin/python seed_dev_records.py            # 6 reports from tests/1724_fid.pdf
venv/bin/python seed_dev_records.py --clear    # remove them
```

Plain-language summaries need a local [Ollama](https://ollama.com) server:

```sh
ollama serve
ollama pull qwen2.5vl:7b       # or set OLLAMA_MODEL to another model
```

## Configuration

`backend/.env` (template: `backend/.env.example`):

| Variable | Meaning |
| --- | --- |
| `DISABLE_SUPABASE` | `true` skips login and the database for local development. Never use it in a deployment. |
| `DATABASE_URL` | Supabase PostgreSQL URL, e.g. `postgresql+psycopg://...` (SSL is required) |
| `SUPABASE_URL` | Supabase project URL, used to check login tokens |
| `SUPABASE_PUBLISHABLE_KEY` | Supabase publishable (anon) key |
| `OLLAMA_MODEL` | Optional. Model for summaries; default `qwen2.5vl:7b` |

`frontend/.env` (template: `frontend/.env.example`):

| Variable | Meaning |
| --- | --- |
| `VITE_DISABLE_SUPABASE` | `true` to match `DISABLE_SUPABASE=true` on the backend |
| `VITE_SUPABASE_URL` | Same project URL as the backend |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | Same publishable key as the backend |

With Supabase on, the backend refuses to start without the database and Supabase
settings. The app doesn't create tables: the Supabase database needs the
`users`, `reports`, `biomarkers` and `biomarker_results` tables described in
`backend/db_models.py`. `backend/test_db.py` is a manual check that each table
can be read.

## How it works

1. **Upload** (`POST /api/upload`) saves the PDF under a random upload ID.
2. **Parse** (`POST /api/uploads/<id>/parse`, `backend/lab_parser.py`) turns the
   PDF's text into results with values, units, reference ranges and flags, reads
   the patient's age and sex from the header, and converts each value to the
   registry's canonical unit (`backend/biomarkers.py`, `backend/units.py`).
3. **Panels** (`backend/panels.py`) are detected from which tests are present.
4. **Analysis** (`backend/analysis.py`) runs for every panel with enough tests:
   out-of-range findings, standard indices (NLR, HOMA-IR, ...) and the panel's models.
   - Published formulas: eGFR (CKD-EPI 2021) on Kidney, FIB-4 and APRI on Liver,
     the Mentzer index on CBC, and PhenoAge biological age across the whole report.
   - Trained: fatty liver risk on Liver (scikit-learn, trained on NHANES
     2017–2020, AUROC 0.85 on 2021–2023 NHANES). See `ml/README.md`.
5. **Review**: the user can correct values and add height and weight (for BMI);
   `POST /api/analyze` re-runs the analysis.
6. **Summary** (`POST /api/panels/<panel_id>/summarize`) streams a plain-language
   explanation of one panel from Ollama.
7. **Save** (`POST /api/records`, login required) keeps the report on the user's
   dashboard and stores its metadata in PostgreSQL. The dashboard charts each
   biomarker across saved reports (`GET /api/records/trends`).

To add a panel, add it to `PANELS` in `backend/biomarkers.py`. To add a model,
add a function to `PANEL_MODELS` (or `DEFAULT_REPORT_MODELS`) in
`backend/models/__init__.py`.

## Backend API

| Method | Path | Login | Description |
| --- | --- | --- | --- |
| GET | `/api/health` | | Health check |
| POST | `/api/upload` | | Save a PDF (multipart `file`) |
| GET | `/api/uploads/<upload_id>` | | Download a saved upload as an attachment |
| POST | `/api/uploads/<upload_id>/parse` | | Parse a saved PDF into results and analyses |
| POST | `/api/analyze` | | Re-analyze every panel from corrected `{results}` |
| POST | `/api/panels/<panel_id>/summarize` | | Stream a summary of one panel (`{results}`) |
| POST | `/api/records` | yes | Save an uploaded report: `{upload_id, filename, results?, patient?}` |
| GET | `/api/records` | yes | The user's saved reports, newest first |
| GET | `/api/records/trends` | yes | Every numeric biomarker across the user's reports, oldest first |
| GET | `/api/records/<id>` | yes | One saved report with its parsed document |
| GET | `/api/records/<id>/pdf` | yes | The saved report's original PDF |
| DELETE | `/api/records/<id>` | yes | Remove a saved report and its PDF |
| GET | `/api/biomarkers` | | Biomarker names stored in the database (503 when Supabase is disabled) |
| GET/POST/DELETE | `/api/items`, `/api/users` | | Mock data from the starter template, held in memory |

Login means a Supabase access token in `Authorization: Bearer <token>`; the
frontend adds it automatically.

### Uploads

`POST /api/upload` accepts a `.pdf` filename (case insensitive) and checks for
the `%PDF-` header. The whole request is limited to 10 MiB. Missing files, other
extensions and missing PDF headers return JSON errors with status 400; oversized
requests return 413; storage failures return 500.

Files are saved in `backend/uploads/` (ignored by Git) under a generated upload
ID, so duplicate filenames don't overwrite each other. A successful response has
status 201 with `upload_id`, a sanitized `filename`, `size` in bytes and
`status: "uploaded"`. If saving fails partway, the incomplete file is removed
before the 500 is returned, and an existing file is never overwritten.

`GET /api/uploads/<upload_id>` returns the saved PDF. Malformed IDs return 400
and IDs with no saved file return 404.

## Testing

```sh
cd backend && venv/bin/python -m pytest      # all backend tests
cd frontend && npm run build && npm run lint
```

The backend tests mock Supabase, so they need no `.env`. They include a check of
the parser against the 10 synthetic reports in `output/pdf/blood_test_samples/`
and their `.expected.json` answer keys.

To score panel detection on a real report against a hand-checked answer key,
from the project root:

```sh
backend/venv/bin/python eval/score_panels.py /path/to/report.pdf eval/expected/sterling-accuris-sample.json
```

## Known limitations

- The parser reads row-per-result layouts. The three alternative layouts in
  `output/pdf/blood_test_format_variants/` (landscape, card sections, dense
  multi-page) are mostly not parsed yet.
- The fatty liver model over-predicts for Non-Hispanic Black adults and
  under-predicts for Non-Hispanic Asian adults, and is less accurate over age 60
  (`ml/notebooks/05_liver_model_v2.ipynb`).
- The Ollama summaries sometimes add their own judgments of a result.
