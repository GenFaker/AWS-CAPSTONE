"""Admin-supplied knowledge datasets about AWS misconfigurations.

Any file type can be stored. Readable text is pulled out of plain-text formats
(TXT, Markdown, CSV, JSON, YAML, XML, Terraform, logs and similar), HTML, PDF,
and Office files (Word, Excel, PowerPoint, OpenDocument). Files with no readable
text are kept for download only.

Active datasets feed each new advisory through services/knowledge.py, which indexes
their passages and retrieves the ones that match each finding. The word matching in
find_notes is only the fallback for a server where the embedding model cannot run.
Neither ever changes the rule engine's findings, which stay deterministic.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
from typing import Any
from uuid import uuid4
import zipfile

from models.domain import AssessmentResult, DatasetNote, looks_like_code, plain_note
from services.storage import PersistentWorkspace, StorageNotFound, _identifier, _now

MAX_DATASET_BYTES = 4 * 1024 * 1024        # Vercel caps request bodies at 4.5 MB.
MAX_TEXT_CHARS = 1_500_000
NOTES_PER_SERVICE = 3
EXCERPT_CHARS = 420

_TEXT_SUFFIXES = {
    "txt", "md", "markdown", "rst", "csv", "tsv", "json", "jsonl", "ndjson", "yaml", "yml", "xml",
    "html", "htm", "log", "tf", "tfvars", "hcl", "ini", "cfg", "conf", "toml", "env", "sql", "py",
    "js", "ts", "sh", "ps1", "template", "policy",
}
_OFFICE_PARTS = {
    "docx": ("word/document.xml",),
    "pptx": ("ppt/slides/",),
    "xlsx": ("xl/sharedStrings.xml", "xl/worksheets/"),
    "odt": ("content.xml",), "ods": ("content.xml",), "odp": ("content.xml",),
}


def clean_filename(value: str) -> str:
    name = re.split(r"[\\/]", value or "")[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '"<>|*?:').strip(" .")
    return name[:200] or "dataset"


def _suffix(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _strip_markup(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return html.unescape(text)


def _decode(data: bytes) -> str | None:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in data[:8192]:
        return None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _office_text(data: bytes, suffix: str) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            prefixes = _OFFICE_PARTS[suffix]
            parts = sorted(n for n in archive.namelist()
                           if n.endswith(".xml") and any(n == p or (p.endswith("/") and n.startswith(p)) for p in prefixes))
            chunks, total = [], 0
            for part in parts:
                info = archive.getinfo(part)
                if total + info.file_size > 40 * 1024 * 1024:   # Refuse zip bombs.
                    break
                total += info.file_size
                xml = archive.read(part).decode("utf-8", "replace")
                xml = re.sub(r"</(w:p|a:p|text:p|row|si)>", "\n", xml)
                chunks.append(_strip_markup(xml))
            return "\n".join(chunks)
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError):
        return None


def pdf_pages(data: bytes) -> list[str] | None:
    """The text of each page, so a passage can be traced to its page number."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        reader = PdfReader(io.BytesIO(data))
        return [page.extract_text() or "" for page in reader.pages[:400]]
    except Exception:   # Malformed PDFs raise many different errors; keep the file, skip its text.
        return None


def _pdf_text(data: bytes) -> str | None:
    pages = pdf_pages(data)
    return None if pages is None else "\n".join(pages)


def extract_text(filename: str, data: bytes) -> tuple[str, str]:
    """Return (text, extraction label). The label says how the text was read."""
    suffix = _suffix(filename)
    text: str | None = None
    label = "Stored only (no readable text)"
    if suffix == "pdf" or data.startswith(b"%PDF"):
        text = _pdf_text(data)
        label = "PDF text" if text and text.strip() else "PDF (no text layer)"
    elif suffix in _OFFICE_PARTS:
        text = _office_text(data, suffix)
        label = f"{suffix.upper()} text"
    else:
        decoded = _decode(data)
        if decoded is not None and (suffix in _TEXT_SUFFIXES or not suffix or decoded.isprintable() or "\n" in decoded):
            text = _strip_markup(decoded) if suffix in {"html", "htm", "xml"} else decoded
            label = f"{suffix.upper() or 'Plain'} text"
    if not text or not text.strip():
        return "", label if label.startswith("PDF") else "Stored only (no readable text)"
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text[:MAX_TEXT_CHARS], label


def _public(row: Any) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "filename": row["filename"], "content_type": row["content_type"],
            "size": row["size"], "sha256": row["sha256"], "description": row["description"],
            "extraction": row["extraction"], "text_chars": row["text_chars"], "active": bool(row["active"]),
            "uploaded_by": row["uploaded_by"], "created_at": row["created_at"]}


_LIST_COLUMNS = ("id,name,filename,content_type,size,sha256,description,extraction,active,uploaded_by,created_at,"
                 "LENGTH(text_content) AS text_chars")


class Datasets:
    """Dataset storage on the application's database (SQLite or PostgreSQL)."""

    def __init__(self, workspace: PersistentWorkspace) -> None:
        self.workspace = workspace

    def _tx(self, write: bool = False):
        return self.workspace._transaction(write=write)

    def add(self, filename: str, data: bytes, *, content_type: str = "", description: str = "",
            uploaded_by: str | None = None) -> dict[str, Any]:
        filename = clean_filename(filename)
        if not data:
            raise ValueError("The file is empty.")
        if len(data) > MAX_DATASET_BYTES:
            raise ValueError("Each dataset file can be at most 4 MB.")
        text, extraction = extract_text(filename, data)
        dataset_id, digest = str(uuid4()), hashlib.sha256(data).hexdigest()
        content_type = (content_type or "application/octet-stream").split(";")[0].strip()[:120] or "application/octet-stream"
        with self._tx(write=True) as connection:
            connection.execute("""INSERT INTO datasets(id,name,filename,content_type,size,sha256,description,
                text_content,extraction,active,uploaded_by,created_at,data) VALUES(?,?,?,?,?,?,?,?,?,1,?,?,?)""",
                (dataset_id, filename, filename, content_type, len(data), digest, description.strip()[:500],
                 text, extraction, uploaded_by, _now(), data))
        return self.get(dataset_id)

    def list(self) -> list[dict[str, Any]]:
        with self._tx() as connection:
            rows = connection.execute(f"SELECT {_LIST_COLUMNS} FROM datasets ORDER BY created_at DESC,id").fetchall()
        return [_public(row) for row in rows]

    def get(self, dataset_id: str) -> dict[str, Any]:
        with self._tx() as connection:
            row = connection.execute(f"SELECT {_LIST_COLUMNS} FROM datasets WHERE id=?", (_identifier(dataset_id),)).fetchone()
        if row is None:
            raise StorageNotFound("Dataset not found.")
        return _public(row)

    def file(self, dataset_id: str) -> tuple[str, bytes]:
        with self._tx() as connection:
            row = connection.execute("SELECT filename,data FROM datasets WHERE id=?", (_identifier(dataset_id),)).fetchone()
        if row is None:
            raise StorageNotFound("Dataset not found.")
        return row["filename"], bytes(row["data"])

    def text(self, dataset_id: str, limit: int = 20_000) -> str:
        with self._tx() as connection:
            row = connection.execute("SELECT text_content FROM datasets WHERE id=?", (_identifier(dataset_id),)).fetchone()
        if row is None:
            raise StorageNotFound("Dataset not found.")
        return row["text_content"][:limit]

    def update(self, dataset_id: str, *, name: str | None = None, description: str | None = None,
               active: bool | None = None) -> dict[str, Any]:
        identifier = _identifier(dataset_id)
        with self._tx(write=True) as connection:
            if not connection.execute("SELECT 1 FROM datasets WHERE id=?", (identifier,)).fetchone():
                raise StorageNotFound("Dataset not found.")
            if name is not None:
                connection.execute("UPDATE datasets SET name=? WHERE id=?", (name.strip()[:200] or "dataset", identifier))
            if description is not None:
                connection.execute("UPDATE datasets SET description=? WHERE id=?", (description.strip()[:500], identifier))
            if active is not None:
                connection.execute("UPDATE datasets SET active=? WHERE id=?", (1 if active else 0, identifier))
        return self.get(identifier)

    def delete(self, dataset_id: str) -> None:
        with self._tx(write=True) as connection:
            if not connection.execute("SELECT 1 FROM datasets WHERE id=?", (_identifier(dataset_id),)).fetchone():
                raise StorageNotFound("Dataset not found.")
            connection.execute("DELETE FROM datasets WHERE id=?", (_identifier(dataset_id),))
            connection.execute("DELETE FROM knowledge_passages WHERE source_id=?", (_identifier(dataset_id),))
            connection.execute("DELETE FROM knowledge_sources WHERE source_id=?", (_identifier(dataset_id),))

    def count(self) -> dict[str, int]:
        with self._tx() as connection:
            row = connection.execute("SELECT COUNT(*) AS total, COALESCE(SUM(active),0) AS active FROM datasets").fetchone()
        return {"total": int(row["total"]), "active": int(row["active"])}

    def active_texts(self) -> list[tuple[str, str]]:
        with self._tx() as connection:
            rows = connection.execute("""SELECT name,text_content FROM datasets
                WHERE active=1 AND text_content<>'' ORDER BY created_at,id""").fetchall()
        return [(row["name"], row["text_content"]) for row in rows]

    def attach_notes(self, result: AssessmentResult) -> AssessmentResult:
        """Attach the dataset passages that best match each recommended service."""
        texts = self.active_texts()
        if not texts or not result.recommendations:
            return result
        return result.model_copy(update={"dataset_notes": find_notes(result, texts)})


_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "and", "for", "with", "that", "this", "from", "are", "not", "use", "your", "amazon", "aws",
         "access", "data", "missing", "unresolved"}


_MARKER = re.compile(r"^\s*(#{1,6}|>+|[-*+\u2022]|\d{1,2}[.)])\s+")
_RULE = re.compile(r"^[\s|:\-=_*#~]+$")


_TEXT_KEYS = ("description", "title", "summary", "issue", "finding", "misconfiguration", "risk", "details", "name")
_FIX_KEYS = ("remediation", "recommendation", "mitigation", "fix", "solution", "guidance", "prevention")
_PROVIDER_KEYS = ("cloud_provider", "provider", "cloud", "platform", "vendor")
_NOISE_KEYS = {"id", "poc", "exploit", "command", "commands", "code", "vulnerable_code", "payload", "timestamp",
               "date", "created_at", "updated_at", "link", "url", "source", "references", "cve"}


def _records(text: str) -> list[dict] | None:
    """Rows of a structured dataset (JSON array or object, JSON Lines, or CSV with a description column)."""
    stripped = text.strip()
    if not stripped:
        return None
    rows: object = None
    if stripped[0] in "[{":
        try:
            rows = json.loads(stripped)
        except ValueError:
            try:
                rows = [json.loads(line) for line in stripped.splitlines() if line.strip()]
            except ValueError:
                return None
        if isinstance(rows, dict):
            nested = [value for value in rows.values() if isinstance(value, list) and value and isinstance(value[0], dict)]
            rows = nested[0] if nested else [rows]
    else:
        header = stripped.split("\n", 1)[0].lower()
        if not any(key in header for key in _TEXT_KEYS) or not ("," in header or "\t" in header):
            return None
        try:
            rows = list(csv.DictReader(io.StringIO(stripped), dialect=csv.Sniffer().sniff(header, ",\t;")))
        except csv.Error:
            return None
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    return rows or None


def _record_passage(record: dict) -> tuple[str, str, str] | None:
    """One record as readable text: what goes wrong (and how to fix it, when the record says).

    Records for other clouds are skipped, and code, commands and proof-of-concept fields are never shown.
    """
    fields = {str(key).strip().lower(): value for key, value in record.items() if isinstance(value, str) and value.strip()}
    provider = next((fields[key] for key in _PROVIDER_KEYS if key in fields), "")
    if provider and not re.search(r"\b(aws|amazon)\b", provider, re.IGNORECASE):
        return None
    readable = lambda keys: next((fields[k] for k in keys if k in fields and not looks_like_code(fields[k])), "")
    issue, fix = readable(_TEXT_KEYS), readable(_FIX_KEYS)
    if len(issue) < 15:
        return None
    shown = plain_note(issue) + (f" {plain_note(fix)}" if fix else "")
    context = " ".join(value for key, value in fields.items()
                       if key not in _NOISE_KEYS and len(value) < 200 and not looks_like_code(value))
    return f"{context} {shown}", shown, "finding"


def _identifier_of(record: dict) -> str:
    """The record's own ID, if it has a short one, so a reader can find it in the file."""
    fields = {str(key).strip().lower(): value for key, value in record.items()}
    value = next((fields[key] for key in ("id", "record_id", "rule_id", "check_id", "cve") if fields.get(key)), "")
    return " ".join(str(value).split())[:60]


def unwrap_lines(text: str) -> str:
    """Join lines that were only broken to fit a page, so one sentence is not read as several."""
    lines: list[str] = []
    for line in text.splitlines():
        previous = lines[-1] if lines else ""
        if (len(previous) >= 45 and not re.search(r"[.!?:;|]\s*$", previous) and line.strip() and "|" not in line
                and not _MARKER.match(line) and not previous.startswith("#")
                and (line.lstrip()[0].islower() or previous.rstrip()[-1:] in ",-" or re.search(r"\b(the|a|an|and|or|of|to|for|in|with|by|on)$", previous.rstrip()))):
            lines[-1] = f"{previous.rstrip()} {line.strip()}"
        else:
            lines.append(line)
    return "\n".join(lines)


def _passages(text: str) -> list[tuple[str, str, str]]:
    records = _records(text)
    if records is not None:
        return [passage for record in records if (passage := _record_passage(record))]
    return _prose_passages(text)


def _prose_passages(text: str) -> list[tuple[str, str, str]]:
    """Split text into passages, each as (text to match against, plain text to show).

    Headings count toward matching (a section titled "S3" is about S3) but are not shown;
    list items become sentences, table rows become comma lists, and code-like blocks are skipped.
    """
    passages: list[tuple[str, str]] = []
    heading = ""
    for block in re.split(r"\n\s*\n", text):
        shown: list[str] = []
        for raw in block.splitlines():
            line = raw.strip()
            if not line or _RULE.match(line):
                continue
            if re.match(r"^#{1,6}\s", line) or (len(line) < 60 and line.endswith(":") and not shown):
                heading = plain_note(line).rstrip(".:")
                continue
            sentence = plain_note(_MARKER.sub("", line))
            if sentence:
                shown.append(sentence)
        body = " ".join(shown)
        if len(body) < 40 or looks_like_code(body):
            continue
        while len(body) > 900:
            cut = body.rfind(". ", 0, 700)
            cut = cut + 1 if cut > 200 else 700
            passages.append((f"{heading} {body[:cut]}", body[:cut].strip(), "tip"))
            body = body[cut:].strip()
        if len(body) >= 40:
            passages.append((f"{heading} {body}", body, "tip"))
    return passages


def _excerpt(passage: str) -> str:
    """Whole sentences up to the excerpt limit; a word-level cut only when one sentence is too long."""
    if len(passage) <= EXCERPT_CHARS:
        return passage
    kept = ""
    for sentence in re.split(r"(?<=[.!?])\s+", passage):
        if len(kept) + len(sentence) + 1 > EXCERPT_CHARS:
            break
        kept = f"{kept} {sentence}".strip()
    return kept or passage[:EXCERPT_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _best_risk(excerpt: str, risks: list) -> str | None:
    """The risk whose wording the excerpt shares most, so the tip can sit with that task."""
    words = _vocabulary(excerpt)
    best, best_score = None, 1
    for risk in risks:
        vocabulary = _vocabulary(f"{risk.title} {risk.description} {risk.action} {risk.dimension}")
        score = len(words & vocabulary)
        if score > best_score:
            best, best_score = risk.id, score
    return best

def _vocabulary(text: str) -> set[str]:
    """Word stems (first five letters), so "publicly" meets "public" and "exposing" meets "exposure"."""
    return {w[:5] for w in _WORD.findall(text.lower()) if len(w) > 3 and w not in _STOP}


def _tidy_excerpt(excerpt: str, service) -> str:
    """Drop a leading "Amazon S3:" style label, which is redundant inside that service's own card."""
    for term in sorted(_service_terms(service.name, service.service_id), key=len, reverse=True):
        if excerpt.lower().startswith(term) and excerpt[len(term):len(term) + 1] in {":", "-", "\u2013"}:
            rest = excerpt[len(term) + 1:].strip()
            return rest[:1].upper() + rest[1:] if len(rest) >= 25 else excerpt
    return excerpt


def _service_terms(name: str, service_id: str) -> list[str]:
    short = re.sub(r"^(amazon|aws)\s+", "", name, flags=re.IGNORECASE).strip()
    terms = {name.lower(), short.lower(), service_id.lower().replace("_", " ")}
    return [t for t in terms if len(t) >= 2]


def find_notes(result: AssessmentResult, texts: list[tuple[str, str]]) -> dict[str, list[DatasetNote]]:
    corpus = [(dataset, shown, match.lower(), kind) for dataset, text in texts for match, shown, kind in _passages(text)]
    notes: dict[str, list[DatasetNote]] = {}
    for service in result.recommendations:
        patterns = [re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])") for term in _service_terms(service.name, service.service_id)]
        focus = [risk for risk in service.risks if risk.status in {"gap", "unresolved"}] or service.risks
        keywords = {w for risk in focus for w in _WORD.findall((risk.title + " " + risk.dimension).lower())
                    if len(w) > 3 and w not in _STOP}
        scored = []
        for index, (dataset, passage, lower, kind) in enumerate(corpus):
            mentions = sum(len(p.findall(lower)) for p in patterns)
            if not mentions:
                continue
            words = set(_WORD.findall(lower))
            score = min(mentions, 3) * 2 + len(keywords & words) + (2 if "misconfig" in lower else 0)
            scored.append((-score, index, dataset, passage, kind))
        scored.sort()
        candidates = [(dataset, passage, kind) for _, _, dataset, passage, kind in scored]
        picked: list[DatasetNote] = []
        used: set[str] = set()

        def take(dataset: str, passage: str, kind: str, risk_id: str | None) -> None:
            excerpt = _tidy_excerpt(_excerpt(passage), service)
            if excerpt not in used and len(picked) < NOTES_PER_SERVICE:
                used.add(excerpt)
                picked.append(DatasetNote(dataset=dataset[:200], excerpt=excerpt, kind=kind, risk_id=risk_id))

        # First give each open task (gaps first) the passage that speaks to it most directly ...
        for risk in sorted(focus, key=lambda r: (r.status != "gap", {"high": 0, "medium": 1, "low": 2}[r.severity])):
            vocabulary = _vocabulary(f"{risk.title} {risk.description} {risk.action}")
            best = max(((len(_vocabulary(passage) & vocabulary), -i) for i, (_, passage, _) in enumerate(candidates)
                        if _tidy_excerpt(_excerpt(passage), service) not in used), default=(0, 0))
            if best[0] >= 2:
                dataset, passage, kind = candidates[-best[1]]
                take(dataset, passage, kind, risk.id)
        # ... then fill up with the strongest remaining matches for the service.
        for dataset, passage, kind in candidates:
            if len(picked) == NOTES_PER_SERVICE:
                break
            take(dataset, passage, kind, _best_risk(passage, service.risks))
        if picked:
            notes[service.service_id] = picked
    return notes
