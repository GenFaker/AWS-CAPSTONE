"""Typed domain objects shared by the rule engine, providers, and presentation layer."""
from __future__ import annotations
from datetime import datetime, timezone
from enum import Enum
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer

class Answer(str, Enum):
    YES = "yes"
    NO = "no"
    UNSURE = "not_sure"
    NA = "not_applicable"

class DomainModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

class Question(DomainModel):
    id: str
    category: str
    dimension: str
    kind: Literal["requirement", "control"]
    text: str
    help: str

class FrameworkReference(DomainModel):
    framework: str
    reference: str
    url: str

class RiskEntry(DomainModel):
    id: str
    service_id: str
    dimension: str
    title: str
    description: str
    action: str
    severity: Literal["high", "medium", "low"]
    status: Literal["gap", "unresolved", "planned", "not_applicable"]
    frameworks: list[FrameworkReference]
    aws_doc_url: str
    source_question_id: str

class ServiceRecommendation(DomainModel):
    service_id: str
    name: str
    category: str
    reason: str
    conditional: bool = False
    risks: list[RiskEntry] = Field(default_factory=list)

def plain_note(text: str) -> str:
    """Turn a dataset passage into one clean plain-text sentence group (idempotent)."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)   # Markdown links and images
    text = re.sub(r"<[^>]{1,200}>", " ", text)                 # stray markup tags
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)            # bold
    text = text.replace("`", "")                                 # inline code keeps its text
    text = re.sub(r"(?<![\w*])\*(?=\w)([^*\n]+?)(?<=\w)\*(?![\w*])", r"\1", text)  # *italic*, not s3:* or "*"
    text = re.sub(r"^\s*(#{1,6}|>+|[-*+\u2022]|\d{1,2}[.)])\s+", "", text)
    text = re.sub(r"\s*\|\s*", ", ", text).strip(" ,")
    text = " ".join(text.split())
    text = text.lstrip("-:;,.)] ")
    if not text:
        return text
    text = text[0].upper() + text[1:]
    if text[-1] not in ".!?…:":
        text += "."
    return text


def looks_like_code(text: str) -> bool:
    """True for JSON, policy documents, commands and other text that is not readable advice."""
    return len(re.findall(r"[{}\[\]<>=;\"\\$]", text)) > len(text) * 0.06


class DatasetNote(DomainModel):
    """Guidance drawn from an admin's knowledge dataset, shown as plain advisory text.

    kind "tip" is advice written as prose; kind "finding" is a known misconfiguration taken
    from a structured record (JSON, JSONL or CSV), shown as something to watch for.
    """
    dataset: str = Field(max_length=200)
    excerpt: str = Field(max_length=600)
    risk_id: str | None = Field(default=None, max_length=128)
    kind: Literal["tip", "finding"] = "tip"

    @field_validator("excerpt")
    @classmethod
    def _plain(cls, value: str) -> str:
        return plain_note(value)

class Evidence(DomainModel):
    """One passage retrieved for one finding, traceable to the file and place it came from."""
    ref: str = Field(pattern=r"^K\d{1,2}$")                 # How explanations cite it, for example K1.
    source_type: Literal["dataset", "knowledge_base"]
    source: str = Field(max_length=200)                     # File name, or the built-in rule matrix.
    source_id: str = Field(max_length=64)
    passage_id: str = Field(max_length=64)
    locator: str = Field(max_length=200)                    # Record, row, page or section.
    excerpt: str = Field(max_length=1200)
    url: str = Field(default="", max_length=500)
    kind: Literal["tip", "finding"] = "tip"
    similarity: float

class ExplanationPart(DomainModel):
    """Text plus what it rests on: RULE (rule matrix), ANSWER (checklist response), or evidence refs."""
    text: str = Field(max_length=1500)
    sources: list[str] = Field(default_factory=list, max_length=10)

class ExpertReview(DomainModel):
    reviewer: str = Field(max_length=200)
    reviewed_at: datetime

class FindingExplanation(DomainModel):
    """Supplemental text about one finding. It has no field that could restate or change a rule result."""
    why_it_matters: ExplanationPart
    assessment_link: ExplanationPart
    consequences: ExplanationPart
    action_guidance: ExplanationPart
    evidence_level: Literal["dataset", "rules_only", "none"]
    limitation: str = Field(default="", max_length=600)     # Written by the server, never by the AI.
    generator: Literal["offline", "claude", "groq"] = "offline"
    model: str = Field(default="", max_length=120)
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    notice: str = Field(default="", max_length=400)         # Why AI text was refused for this finding, if it was.
    review: ExpertReview | None = None

class AssessmentScope(DomainModel):
    """Explicit assessment coverage; skipped requirements are never answers."""
    mode: Literal["full", "partial", "single", "services"] = "full"
    categories: list[str] = Field(default_factory=list, max_length=5)
    service_id: str | None = Field(default=None, max_length=64)
    service_ids: list[str] = Field(default_factory=list, max_length=50)

    @model_serializer(mode="wrap")
    def _omit_unused_service_ids(self, handler):
        """Scopes saved before several services could be chosen must keep serializing identically."""
        data = handler(self)
        if not data.get("service_ids"):
            data.pop("service_ids", None)
        return data

class AssessmentResult(DomainModel):
    id: str
    title: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    knowledge_base_version: str
    recommendations: list[ServiceRecommendation]
    unresolved: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    answers: dict[str, Answer]
    summary: str
    provider_requested: str = "mock"
    provider_used: str = "mock"
    provider_notice: str = "Offline explanations. No information sent to an AI service."
    ai_explanations: dict[str, str] = Field(default_factory=dict)
    review_status: str = "Draft instrument — AWS expert validation required"
    scope: AssessmentScope = Field(default_factory=AssessmentScope)
    assessed_categories: list[str] = Field(default_factory=list)
    excluded_categories: list[str] = Field(default_factory=list)
    dataset_notes: dict[str, list[DatasetNote]] = Field(default_factory=dict)
    # Both are keyed by risk ID. Advisories saved before these existed keep ai_explanations instead.
    finding_evidence: dict[str, list[Evidence]] = Field(default_factory=dict)
    finding_explanations: dict[str, FindingExplanation] = Field(default_factory=dict)

    @field_validator("dataset_notes")
    @classmethod
    def _readable_notes(cls, value: dict[str, list[DatasetNote]]) -> dict[str, list[DatasetNote]]:
        """Drop raw code or JSON that older advisories may have stored as a note."""
        kept = {service: [note for note in notes if not looks_like_code(note.excerpt)] for service, notes in value.items()}
        return {service: notes for service, notes in kept.items() if notes}

class ProviderSettings(DomainModel):
    provider: Literal["mock", "groq", "claude"] = "mock"
    api_key: str = Field(default="", max_length=512, repr=False)
    model: str = Field(default="", max_length=120, pattern=r"^[a-zA-Z0-9_.:/-]*$")

class ExplainRequest(DomainModel):
    """Ask for AI explanations of one service's findings in a saved advisory."""
    service_id: str = Field(min_length=1, max_length=64)
    retry: bool = False

class ReviewRequest(DomainModel):
    reviewed: bool

class AssessmentRequest(DomainModel):
    """Generate an advisory for a saved assessment. AI settings come from the server."""
    title: str = Field(min_length=1, max_length=100)
    answers: dict[str, Answer] = Field(max_length=100)
    scope: AssessmentScope = Field(default_factory=AssessmentScope)
    assessment_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
