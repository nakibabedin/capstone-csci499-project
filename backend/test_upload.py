import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from app import app

AUTH_HEADERS = {"Authorization": "Bearer test-token"}  # accepted by conftest.py


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.original = {key: app.config[key] for key in
                         ("TESTING", "UPLOAD_FOLDER", "MAX_CONTENT_LENGTH")}
        app.config.update(TESTING=True, UPLOAD_FOLDER=self.folder.name,
                          MAX_CONTENT_LENGTH=10 * 1024 * 1024)
        self.client = app.test_client()

    def tearDown(self):
        app.config.update(self.original)
        self.folder.cleanup()

    def upload(self, content=b"%PDF-1.4\nsynthetic test fixture", name="report.pdf"):
        return self.client.post("/api/upload", headers=AUTH_HEADERS, data={
            "file": (io.BytesIO(content), name)})

    def test_missing_file(self):
        self.assertEqual(self.client.post("/api/upload", headers=AUTH_HEADERS).status_code, 400)

    def test_works_without_login(self):
        res = self.client.post("/api/upload", data={
            "file": (io.BytesIO(b"%PDF-1.4\nsynthetic test fixture"), "report.pdf")})
        self.assertEqual(res.status_code, 201)

    def test_empty_filename(self):
        self.assertEqual(self.upload(name="").status_code, 400)

    def test_wrong_extension(self):
        self.assertEqual(self.upload(name="report.txt").status_code, 400)

    def test_empty_or_disguised_pdf(self):
        for content in (b"", b"this is not a PDF"):
            with self.subTest(content=content):
                self.assertEqual(self.upload(content=content).status_code, 400)
        self.assertEqual(list(Path(self.folder.name).iterdir()), [])

    def test_saved_bytes_unique_names_and_safe_filename(self):
        content = b"%PDF-1.4\nsynthetic test fixture"
        first = self.upload(content, "../../report.PDF")
        second = self.upload(content, "../../report.PDF")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(first.json["filename"], "report.PDF")
        self.assertNotEqual(first.json["upload_id"], second.json["upload_id"])
        saved = Path(self.folder.name) / (first.json["upload_id"] + ".pdf")
        self.assertEqual(saved.read_bytes(), content)
        self.assertEqual(first.json["size"], len(content))
        self.assertEqual(first.json["status"], "uploaded")

    def test_oversized_request_returns_json(self):
        app.config["MAX_CONTENT_LENGTH"] = 1024
        response = self.upload(b"%PDF-" + b"x" * 1024)
        self.assertEqual(response.status_code, 413)
        self.assertIn("error", response.json)
        self.assertEqual(list(Path(self.folder.name).iterdir()), [])

    def test_storage_error_returns_json(self):
        with patch("app.Path.mkdir", side_effect=OSError("test storage failure")):
            response = self.upload()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json, {"error": "Could not save the uploaded file"})

    def test_partial_write_is_removed_and_next_upload_succeeds(self):
        def fail_after_writing(output):
            output.write(b"%PDF-partial")
            raise OSError("simulated interrupted write")

        with patch("werkzeug.datastructures.FileStorage.save",
                   side_effect=fail_after_writing):
            response = self.upload()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json, {"error": "Could not save the uploaded file"})
        self.assertEqual(list(Path(self.folder.name).iterdir()), [])
        self.assertEqual(self.upload().status_code, 201)

    def test_existing_file_is_preserved_on_id_collision(self):
        existing = Path(self.folder.name) / "existing.pdf"
        original = b"previous upload must survive"
        existing.write_bytes(original)
        with patch("app.uuid4", return_value=Mock(hex="existing")):
            response = self.upload()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(existing.read_bytes(), original)
        self.assertEqual(list(Path(self.folder.name).iterdir()), [existing])

    def test_cleanup_failure_still_returns_json(self):
        def fail_after_writing(output):
            output.write(b"%PDF-partial")
            raise OSError("simulated interrupted write")

        with patch("werkzeug.datastructures.FileStorage.save",
                   side_effect=fail_after_writing), patch(
                       "app.Path.unlink", side_effect=PermissionError("cleanup denied")):
            response = self.upload()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json, {"error": "Could not save the uploaded file"})
        # Cleanup can fail too. The error is logged and the response stays JSON.
        self.assertEqual(len(list(Path(self.folder.name).iterdir())), 1)

    def test_download_returns_the_saved_pdf(self):
        content = b"%PDF-1.4\nsynthetic test fixture"
        upload_id = self.upload(content).json["upload_id"]
        response = self.client.get(f"/api/uploads/{upload_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, content)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        response.close()

    def test_download_rejects_malformed_ids(self):
        for upload_id in ("not-an-id", "A" * 32, "0" * 31, "..app.py"):
            with self.subTest(upload_id=upload_id):
                self.assertEqual(self.client.get(f"/api/uploads/{upload_id}").status_code, 400)
        # Slashes never reach the handler, so paths outside the folder are unreachable.
        self.assertEqual(self.client.get("/api/uploads/..%2f..%2fapp.py").status_code, 404)

    def test_download_unknown_id_is_404(self):
        response = self.client.get(f"/api/uploads/{'0' * 32}")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json, {"error": "Upload not found"})


if __name__ == "__main__":
    unittest.main()
