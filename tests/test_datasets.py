"""Admin knowledge datasets: storage, text extraction, access control, and use in advisories."""
import io
import zipfile
from urllib.parse import quote

from conftest import HEADERS
from models.domain import AssessmentScope
from services.datasets import MAX_DATASET_BYTES, clean_filename, extract_text

S3_NOTES = (
    "Amazon S3 misconfiguration: buckets left public through ACLs expose website uploads. "
    "Keep Block Public Access on and serve files through CloudFront.\n\n"
    "IAM roles with wildcard actions are a frequent cause of privilege escalation.\n\n"
    "Unrelated paragraph about office printers and coffee machines."
)


def upload(client, name, data, description="", content_type="text/plain"):
    return client.post("/api/admin/datasets", content=data, headers={
        **HEADERS, "Content-Type": content_type, "X-File-Name": quote(name), "X-Description": quote(description)})


def docx(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
    return buffer.getvalue()


def test_text_is_read_from_common_formats():
    assert extract_text("rules.csv", b"service,issue\nS3,public bucket\n")[0] == "service,issue\nS3,public bucket"
    assert "public" in extract_text("rules.json", b'{"S3": "public bucket"}')[0]
    html_text, label = extract_text("page.html", b"<html><script>alert(1)</script><p>Lambda &amp; IAM</p></html>")
    assert "Lambda & IAM" in html_text and "alert" not in html_text and label == "HTML text"
    word_text, label = extract_text("findings.docx", docx("RDS public access"))
    assert "RDS public access" in word_text and label == "DOCX text"
    assert extract_text("photo.png", b"\x89PNG\r\n\x1a\n\x00\x00binary") == ("", "Stored only (no readable text)")
    assert extract_text("broken.pdf", b"%PDF-1.4 not really")[0] == ""


def test_filenames_are_cleaned():
    assert clean_filename("..\\..\\secret/evil<>.txt") == "evil.txt"
    assert clean_filename("") == "dataset"


def test_admin_uploads_previews_downloads_and_manages_datasets(admin_client):
    created = upload(admin_client, "S3 findings.md", S3_NOTES.encode(), "Our review notes")
    assert created.status_code == 201, created.text
    dataset = created.json()
    assert dataset["name"] == "S3 findings.md" and dataset["active"] and dataset["text_chars"] > 100
    assert dataset["description"] == "Our review notes" and dataset["uploaded_by"] == "ada@example.com"
    binary = upload(admin_client, "diagram.png", b"\x89PNG\r\n\x1a\n\x00\x00", content_type="image/png").json()
    assert binary["text_chars"] == 0

    listed = admin_client.get("/api/admin/datasets").json()
    assert {d["id"] for d in listed} == {dataset["id"], binary["id"]}
    preview = admin_client.get(f"/api/admin/datasets/{dataset['id']}/text").json()
    assert "Block Public Access" in preview["text"] and not preview["truncated"]
    download = admin_client.get(f"/api/admin/datasets/{binary['id']}/download")
    assert download.content == b"\x89PNG\r\n\x1a\n\x00\x00"
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["content-disposition"].startswith("attachment;")

    off = admin_client.patch(f"/api/admin/datasets/{dataset['id']}", json={"active": False, "name": "S3 notes"}).json()
    assert off["active"] is False and off["name"] == "S3 notes"
    assert admin_client.get("/api/admin/overview").json()["counts"]["datasets"] == 2
    assert admin_client.delete(f"/api/admin/datasets/{binary['id']}").json() == {"deleted": True}
    assert admin_client.get(f"/api/admin/datasets/{binary['id']}/download").status_code == 404


def test_upload_limits(admin_client):
    assert upload(admin_client, "empty.txt", b"").status_code == 422
    too_big = upload(admin_client, "big.bin", b"x" * (MAX_DATASET_BYTES + 2048))
    assert too_big.status_code == 413
    assert admin_client.get("/api/admin/datasets").json() == []


def test_customers_cannot_reach_datasets(client):
    assert upload(client, "notes.txt", b"S3 notes").status_code == 403
    assert client.get("/api/admin/datasets").status_code == 403


def _finish_s3_assessment(client, application):
    folder = client.post("/api/folders", json={"name": "Plans"}).json()
    item = client.post("/api/assessments", json={"title": "Uploads", "scope": {"mode": "single", "service_id": "s3"},
                                                 "folder_id": folder["id"]}).json()
    questions = application.state.knowledge_base.scope_questions(AssessmentScope.model_validate(item["scope"]))
    answers = {q.id: "yes" for q in questions}
    answers[questions[-1].id] = "no"
    item = client.put(f"/api/assessments/{item['id']}", json={
        "title": item["title"], "answers": answers, "notes": "", "plan_status": "in_progress",
        "revision": item["revision"], "selected_category": None}).json()
    response = client.post("/api/evaluate", json={"assessment_id": item["id"], "revision": item["revision"],
                                                  "title": item["title"], "scope": item["scope"], "answers": answers})
    assert response.status_code == 200, response.text
    return response.json()


def test_active_datasets_feed_new_advisories(admin_client, client, application):
    upload(admin_client, "S3 findings.md", S3_NOTES.encode())
    result = _finish_s3_assessment(client, application)
    notes = result["report"]["dataset_notes"]["s3"]
    assert notes[0]["dataset"] == "S3 findings.md"
    assert "Block Public Access" in notes[0]["excerpt"]
    assert not any("printers" in note["excerpt"] for note in notes)
    text_export = client.get(f"/api/reports/{result['handle']}/export?format=txt").text
    assert any(line.strip().startswith("Supporting knowledge: K1, S3 findings.md, Passage 1: ") for line in text_export.splitlines())
    assert "Also check: " not in text_export    # The passage is listed once, as evidence.
    assert "Block Public Access" in client.get(f"/api/reports/{result['handle']}/export").text


def test_dataset_passages_read_as_plain_advice():
    from services.datasets import _passages
    markdown = (
        "## Amazon S3\n\n"
        "- **Never** make a bucket public with `ACLs`; use [Block Public Access](https://example.test/bpa)\n"
        "- keep bucket versioning on for website uploads\n"
        "- never grant `s3:*` to `\"Principal\": \"*\"`\n\n"
        "| Setting | Value |\n|---|---|\n\n"
        "```json\n{\"Effect\": \"Allow\", \"Principal\": \"*\", \"Action\": \"s3:*\"}\n```\n"
    )
    passages = _passages(markdown)
    assert passages[0][1] == ("Never make a bucket public with ACLs; use Block Public Access. "
                              "Keep bucket versioning on for website uploads. "
                              "Never grant s3:* to \"Principal\": \"*\".")
    assert "Amazon S3" in passages[0][0]
    assert not any("Effect" in shown for _, shown, _ in passages)

def test_inactive_datasets_are_not_used(admin_client, client, application):
    dataset = upload(admin_client, "S3 findings.md", S3_NOTES.encode()).json()
    admin_client.patch(f"/api/admin/datasets/{dataset['id']}", json={"active": False})
    result = _finish_s3_assessment(client, application)
    assert result["report"]["dataset_notes"] == {}


def test_structured_records_become_aws_findings_without_code():
    from services.datasets import _passages
    jsonl = "\n".join([
        '{"id":"V1","description":"Publicly accessible S3 bucket exposing sensitive data.","category":"Misconfiguration",'
        '"cloud_provider":"AWS","vulnerable_code":"{ \\"Principal\\": \\"*\\" }","poc":"aws s3 ls s3://bucket --no-sign-request"}',
        '{"id":"V2","description":"Azure Blob Storage with anonymous read access.","cloud_provider":"Azure","poc":"curl x"}',
    ])
    passages = _passages(jsonl)
    assert [(shown, kind) for _, shown, kind in passages] == [
        ("Publicly accessible S3 bucket exposing sensitive data.", "finding")]
    assert "aws s3 ls" not in passages[0][0] and "Principal" not in passages[0][0]
    csv_text = "title,remediation,provider\nOpen RDS snapshot shared publicly,Make the snapshot private,AWS\n"
    assert _passages(csv_text)[0][1] == "Open RDS snapshot shared publicly. Make the snapshot private."


def test_stored_code_like_notes_are_dropped():
    from models.domain import DatasetNote, looks_like_code
    raw = '{"id":"VUL029","description":"x","vulnerable_code":"{ \\"Effect\\": \\"Allow\\" }"}'
    assert looks_like_code(raw)
    assert DatasetNote(dataset="d", excerpt="Keep Block Public Access on.").kind == "tip"