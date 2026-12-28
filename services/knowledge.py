"""The searchable knowledge base: indexing datasets and retrieving evidence for each finding.

Indexing splits every active dataset, and the built-in rule matrix, into passages and stores each
one with its embedding in the application's own database. A fingerprint per source means unchanged
files are never processed twice.

Retrieval runs once per finding, not once per service. A passage is used only if it
  1. concerns the finding's AWS service (or names no specific service at all),
  2. is similar enough to the finding, the checklist question and the user's stated needs, and
  3. fits this finding at least as well as the service's other risks.
The third rule is what keeps, for example, a versioning note out of a public-access finding.
Search is exact cosine similarity in memory, which is fast for the thousands of passages this
site holds. It never changes a rule result.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import threading
import time
from typing import TYPE_CHECKING, Any

from models.domain import Answer, AssessmentResult, DatasetNote, Evidence, RiskEntry, ServiceRecommendation
from services.datasets import (MAX_TEXT_CHARS, _decode, _excerpt, _identifier_of, _prose_passages, _record_passage, _records,
                               pdf_pages, unwrap_lines)
from services.embeddings import MODEL_VERSION, Embedder
from services.evaluator import KnowledgeBase
from services.storage import PersistentWorkspace

if TYPE_CHECKING:
    import numpy as np

BUILT_IN = "built-in"
BUILT_IN_NAME = "Advisory rule matrix"
PIPELINE_VERSION = f"passages-1/{MODEL_VERSION}"    # Change this when passages would be cut differently.
MAX_PASSAGES = 4000                 # Per source, so one huge file cannot exhaust the server.
WRITE_BATCH = 64

EVIDENCE_PER_FINDING = 4
MIN_SIMILARITY = 0.42               # Below this a passage is usually about something else.
GENERAL_PENALTY = 0.08              # A passage naming no AWS service must match more closely.
SIBLING_MARGIN = 0.02               # How much better another risk may fit before the passage is dropped.
NEAR_DUPLICATE = 0.93
NEEDS_WEIGHT = 0.1

# Words that show a passage concerns one of the covered services.
_COVERED = {name: re.compile(rf"(?<![a-z0-9])(?:{terms})(?![a-z0-9])") for name, terms in {
    "s3": r"s3|simple storage service|(?<!token )buckets?",
    "rds": r"rds|relational database service|aurora",
    "dynamodb": r"dynamo ?db",
    "ec2": r"ec2|elastic compute cloud|ebs|amis?|imdsv?[12]?|instance metadata",
    "lambda": r"lambdas?",
    "apigateway": r"api ?gateways?",
    "route53": r"route ?53|hosted zones?|dnssec",
    "cloudfront": r"cloudfront|origin access (?:control|identity)",
    "iam": r"iam|identity and access management|root (?:user|account)|access keys?",
    "acm": r"acm|certificate manager",
    "security_groups": r"security groups?",
}.items()}
# Services this site does not assess. A passage about one of these alone answers none of its findings.
OTHER_SERVICES = {name: re.compile(rf"(?<![a-z0-9])(?:{terms})(?![a-z0-9])") for name, terms in {
    "EKS": r"eks|elastic kubernetes service", "ECS": r"ecs|elastic container service", "ECR": r"ecr|elastic container registry",
    "Fargate": r"fargate", "SNS": r"sns|simple notification service", "SQS": r"sqs|simple queue service",
    "Redshift": r"redshift", "ElastiCache": r"elasticache", "OpenSearch": r"opensearch|elasticsearch",
    "Cognito": r"cognito", "Kinesis": r"kinesis", "SageMaker": r"sagemaker", "Glue": r"aws glue", "Athena": r"athena",
    "EMR": r"emr|elastic mapreduce", "EFS": r"efs|elastic file system", "DocumentDB": r"documentdb", "Neptune": r"neptune",
    "Lightsail": r"lightsail", "Elastic Beanstalk": r"beanstalk", "Step Functions": r"step functions",
    "CloudFormation": r"cloudformation", "CodeBuild": r"codebuild", "CodePipeline": r"codepipeline", "Bedrock": r"bedrock",
    "GuardDuty": r"guardduty", "Macie": r"macie", "Inspector": r"(?:amazon|aws) inspector", "Security Hub": r"security hub",
    "AWS Config": r"aws config", "WAF": r"waf", "Shield": r"aws shield", "KMS": r"kms|key management service",
    "Secrets Manager": r"secrets manager", "Systems Manager": r"systems manager", "CloudTrail": r"cloudtrail",
    "CloudWatch": r"cloudwatch", "AWS Backup": r"aws backup", "AWS Organizations": r"aws organizations",
    "Direct Connect": r"direct connect", "Transit Gateway": r"transit gateway", "Detective": r"amazon detective",
    "Trusted Advisor": r"trusted advisor", "Access Analyzer": r"access analyzer", "Firewall Manager": r"firewall manager",
    "X-Ray": r"x-ray", "Elastic Load Balancing": r"elb|alb|nlb|(?:elastic|application|network) load balanc(?:ing|ers?)",
}.items()}
# These support other services, so naming one does not make a passage about something else.
_SUPPORTING = {"KMS", "CloudTrail", "CloudWatch", "WAF", "Shield", "AWS Config", "Secrets Manager", "Access Analyzer",
               "GuardDuty", "Macie", "Security Hub", "Systems Manager", "AWS Backup", "AWS Organizations", "Inspector",
               "Trusted Advisor", "Elastic Load Balancing"}
_OTHER_CLOUD = re.compile(r"(?<![a-z0-9])(?:azure|gcp|google cloud|oracle cloud|oci|ibm cloud|alibaba)(?![a-z0-9])")
_AWS = re.compile(r"(?<![a-z0-9])(?:aws|amazon)(?![a-z0-9])")

# Words typical of each risk dimension. Short dataset records often differ only in these, and the
# embedding alone cannot always tell "bucket is public" from "bucket policy is too broad".
_TOPICS = {name: re.compile(rf"(?<![a-z0-9])(?:{terms})") for name, terms in {
    "Identity and Access Management": r"permissi|privileg|polic(?:y|ies)|roles?(?![a-z])|principal|mfa|multi-factor|authori[sz]|admin|cross-account|credential",
    "Network Security": r"public|internet|anonymous|0\.0\.0\.0|inbound|outbound|ingress|egress|ports?(?![a-z])|ssh|rdp|vpc|origin|cors|takeover|dangling|expos",
    "Data Security": r"encrypt|kms|tls|ssl|https?(?![a-z])|plain ?text|secrets?(?![a-z])|passwords?|sensitive|classif|dnssec|access keys?",
    "Monitoring": r"log(?:s|ging|ged)?(?![a-z])|audit|cloudtrail|cloudwatch|monitor|alarm|alert|trace|visibility",
    "Configuration": r"version|lifecycle|backup|retention|recover|outdated|deprecated|unsupported|patch|default|throttl|rate limit|quota|imds|metadata|runtime|stale|unused|validat|renewal",
}.items()}
TOPIC_WEIGHT = 0.1


def _topics(text: str) -> set[str]:
    lower = text.lower()
    return {name for name, pattern in _TOPICS.items() if pattern.search(lower)}


def covered_services(text: str) -> set[str]:
    lower = text.lower()
    return {name for name, pattern in _COVERED.items() if pattern.search(lower)}


def named_services(text: str) -> set[str]:
    """Every AWS service a text names outright, covered by this site or not. Used to spot off-topic AI text."""
    # Everyday words that only hint at a service ("bucket", "access key") do not count as naming it.
    lower = re.sub(r"\b(?:buckets?|access keys?|root (?:user|account)|instance metadata|hosted zones?|amis?|dnssec)\b", " ", text.lower())
    return covered_services(lower) | {name for name, pattern in OTHER_SERVICES.items() if pattern.search(lower)}


@dataclass(frozen=True)
class Passage:
    locator: str
    text: str
    kind: str = "tip"
    context: str = ""                   # A heading or category: helps matching, not shown as advice.
    url: str = ""
    services: tuple[str, ...] | None = None     # None: work it out from the text.


def _usable_services(passage: Passage) -> tuple[str, ...] | None:
    """The covered services a passage concerns, () if it is general, or None if it is off limits."""
    if passage.services is not None:
        return passage.services
    text = f"{passage.context} {passage.text}".lower()
    if _OTHER_CLOUD.search(text) and not _AWS.search(text):
        return None
    found = covered_services(text)
    if not found and {name for name, pattern in OTHER_SERVICES.items() if pattern.search(text)} - _SUPPORTING:
        return None
    return tuple(sorted(found))


def dataset_passages(filename: str, text: str, data: bytes) -> tuple[list[Passage], int]:
    """Split one dataset into passages, plus how many records or blocks could not be used."""
    passages: list[Passage] = []
    skipped = 0
    if filename.lower().endswith(".pdf") or data.startswith(b"%PDF"):
        for number, page in enumerate(pdf_pages(data) or [], 1):
            passages += [Passage(f"Page {number}", shown, kind, match.removesuffix(shown).strip())
                         for match, shown, kind in _prose_passages(unwrap_lines(page))]
        return passages, skipped
    # Stored text stops at a limit, which would cut a large JSON file mid-record and make it unreadable as records.
    cut = len(text) >= MAX_TEXT_CHARS and text[:1] in {"[", "{"}
    records = _records(_decode(data) or text if cut else text)
    if records is not None:
        for number, record in enumerate(records, 1):
            found = _record_passage(record)
            if found is None:
                skipped += 1
                continue
            match, shown, kind = found
            name = _identifier_of(record)
            passages.append(Passage(f"Record {number}" + (f" ({name})" if name else ""), shown, kind, match.removesuffix(shown).strip()))
        return passages, skipped
    for number, (match, shown, kind) in enumerate(_prose_passages(unwrap_lines(text)), 1):
        heading = match.removesuffix(shown).strip()
        passages.append(Passage(f"Section “{heading[:120]}”" if heading else f"Passage {number}", shown, kind, heading))
    return passages, skipped


def built_in_passages(kb: KnowledgeBase) -> list[Passage]:
    """The rule matrix and checklist guidance, with the official AWS page each risk points to."""
    passages = []
    users: dict[str, set[str]] = {}
    for service_id, service in kb.services.items():
        for rule in service["risks"]:
            users.setdefault(rule["source_question_id"], set()).add(service_id)
            text = f"{rule['description']} {rule['action']}"
            passages.append(Passage(f"Rule {rule['id']}: {rule['title']}", text, "tip", f"{service['name']} {rule['title']}",
                                    rule["aws_doc_url"], tuple(sorted(covered_services(text) | {service_id}))))
    for question in kb.questions:
        if question.kind == "control":
            passages.append(Passage(f"Checklist guidance: {question.id}", question.help, "tip", question.text, "",
                                    tuple(sorted(users.get(question.id, set())))))
    return passages


@dataclass
class _Index:
    signature: tuple
    rows: list[dict[str, Any]]
    vectors: np.ndarray


class KnowledgeIndex:
    """Stores passages with their embeddings, keeps them current, and searches them."""

    def __init__(self, workspace: PersistentWorkspace, kb: KnowledgeBase, embedder: Embedder | None = None) -> None:
        self.workspace, self.kb = workspace, kb
        self.embedder = embedder or Embedder()
        self._lock = threading.Lock()
        self._loaded: _Index | None = None
        self._rule_vectors: dict[str, np.ndarray] | None = None
        content = json.dumps([[p.locator, p.text, p.context, p.url] for p in built_in_passages(kb)])
        self._built_in_fingerprint = self._fingerprint(hashlib.sha256(content.encode()).hexdigest())

    @staticmethod
    def _fingerprint(content_hash: str) -> str:
        return hashlib.sha256(f"{PIPELINE_VERSION}|{content_hash}".encode()).hexdigest()

    # Indexing ------------------------------------------------------------------------------------
    def _wanted(self) -> dict[str, str]:
        """Every source that should be searchable, with the fingerprint its passages must carry."""
        with self.workspace._transaction() as connection:
            rows = connection.execute("SELECT id,sha256 FROM datasets WHERE active=1 AND text_content<>'' ORDER BY created_at,id").fetchall()
        return {BUILT_IN: self._built_in_fingerprint, **{row["id"]: self._fingerprint(row["sha256"]) for row in rows}}

    def _states(self) -> dict[str, dict[str, Any]]:
        with self.workspace._transaction() as connection:
            rows = connection.execute("SELECT * FROM knowledge_sources").fetchall()
        return {row["source_id"]: {key: row[key] for key in ("fingerprint", "passages", "skipped", "complete", "indexed_at")} for row in rows}

    def pending(self) -> list[str]:
        states = self._states()
        return [source for source, fingerprint in self._wanted().items()
                if not (state := states.get(source)) or state["fingerprint"] != fingerprint or not state["complete"]]

    def status(self) -> dict[str, dict[str, Any]]:
        """How each active source stands, for the admin's Datasets tab."""
        states, pending = self._states(), set(self.pending())
        return {source: {"ready": source not in pending, "passages": states.get(source, {}).get("passages", 0),
                         "skipped": states.get(source, {}).get("skipped", 0)} for source in self._wanted()}

    def refresh(self, seconds: float = 60, force: str | None = None) -> bool:
        """Index new or changed sources. Returns False if time ran out; calling again continues.

        `force` names one source to rebuild from scratch, or "all".
        """
        deadline = time.monotonic() + seconds
        with self._lock:
            if force:
                with self.workspace._transaction(write=True) as connection:
                    for source in (self._wanted() if force == "all" else [force]):
                        connection.execute("DELETE FROM knowledge_passages WHERE source_id=?", (source,))
                        connection.execute("DELETE FROM knowledge_sources WHERE source_id=?", (source,))
            wanted = self._wanted()
            return all(self._index_source(source, wanted[source], deadline) for source in self.pending() if source in wanted)

    def _read_source(self, source: str) -> tuple[list[Passage], int] | None:
        if source == BUILT_IN:
            return built_in_passages(self.kb), 0
        with self.workspace._transaction() as connection:
            row = connection.execute("SELECT filename,text_content,data FROM datasets WHERE id=?", (source,)).fetchone()
        return dataset_passages(row["filename"], row["text_content"], bytes(row["data"])) if row else None

    def _index_source(self, source: str, fingerprint: str, deadline: float) -> bool:
        found = self._read_source(source)
        if found is None:
            return True     # Deleted meanwhile.
        passages, skipped = found
        rows, seen = [], set()
        for passage in passages:
            services = _usable_services(passage)
            key = re.sub(r"[^a-z0-9]+", " ", passage.text.lower()).strip()
            if services is None or key in seen or len(rows) == MAX_PASSAGES:
                skipped += 1
                continue
            seen.add(key)
            identifier = hashlib.sha256(f"{source}|{fingerprint}|{len(rows)}".encode()).hexdigest()[:32]
            rows.append((identifier, len(rows), passage, services))
        with self.workspace._transaction(write=True) as connection:
            connection.execute("DELETE FROM knowledge_passages WHERE source_id=? AND fingerprint<>?", (source, fingerprint))
            connection.execute("""INSERT INTO knowledge_sources(source_id,fingerprint,passages,skipped,complete,indexed_at)
                VALUES(?,?,?,?,0,?) ON CONFLICT(source_id) DO UPDATE SET fingerprint=excluded.fingerprint,
                passages=excluded.passages,skipped=excluded.skipped,complete=0,indexed_at=excluded.indexed_at""",
                (source, fingerprint, len(rows), skipped, datetime.now(timezone.utc).isoformat()))
            stored = {row["id"] for row in connection.execute("SELECT id FROM knowledge_passages WHERE source_id=?", (source,)).fetchall()}
        missing = [row for row in rows if row[0] not in stored]
        for start in range(0, len(missing), WRITE_BATCH):
            if time.monotonic() > deadline:
                return False
            batch = missing[start:start + WRITE_BATCH]
            # Embedding happens outside the transaction, so other requests are not kept waiting.
            vectors = self.embedder.embed([f"{p.context}. {p.text}" if p.context else p.text for _, _, p, _ in batch])
            values: list[Any] = []
            for (identifier, ordinal, passage, services), vector in zip(batch, vectors):
                values += [identifier, source, ordinal, fingerprint, passage.locator[:200], passage.text[:1200],
                           passage.kind, passage.url, ",".join(services), vector.astype("<f4").tobytes()]
            with self.workspace._transaction(write=True) as connection:
                connection.execute("INSERT INTO knowledge_passages(id,source_id,ordinal,fingerprint,locator,content,kind,url,services,embedding) VALUES "
                                   + ",".join(["(?,?,?,?,?,?,?,?,?,?)"] * len(batch)) + " ON CONFLICT(id) DO NOTHING", values)
        with self.workspace._transaction(write=True) as connection:
            connection.execute("UPDATE knowledge_sources SET complete=1 WHERE source_id=? AND fingerprint=?", (source, fingerprint))
        return True

    # Retrieval -----------------------------------------------------------------------------------
    def _load(self) -> _Index:
        """The passages and vectors in memory, read again only when something changed."""
        import numpy as np
        wanted, states = self._wanted(), self._states()
        signature = tuple((source, fingerprint, states.get(source, {}).get("indexed_at"), states.get(source, {}).get("complete"))
                          for source, fingerprint in wanted.items())
        current = self._loaded
        if current is not None and current.signature == signature:
            return current
        with self.workspace._transaction() as connection:
            names = {row["id"]: row["name"] for row in connection.execute("SELECT id,name FROM datasets").fetchall()}
            stored = connection.execute("SELECT * FROM knowledge_passages ORDER BY source_id,ordinal").fetchall()
        rows, vectors = [], []
        for row in stored:
            if wanted.get(row["source_id"]) != row["fingerprint"]:
                continue
            rows.append({"id": row["id"], "source_id": row["source_id"], "source": names.get(row["source_id"], BUILT_IN_NAME),
                         "locator": row["locator"], "text": row["content"], "kind": row["kind"], "url": row["url"],
                         "services": set(filter(None, row["services"].split(","))), "topics": _topics(row["content"])})
            vectors.append(np.frombuffer(bytes(row["embedding"]), dtype="<f4"))
        matrix = np.vstack(vectors) if vectors else np.zeros((0, 1), dtype=np.float32)
        self._loaded = _Index(signature, rows, matrix)
        return self._loaded

    def _rules(self) -> dict[str, np.ndarray]:
        """One vector per rule in the matrix, used to see which risk a passage fits best."""
        if self._rule_vectors is None:
            rules = [(rule["id"], f"{service['name']}: {rule['title']}. {rule['description']}")
                     for service in self.kb.services.values() for rule in service["risks"]]
            self._rule_vectors = dict(zip([rule_id for rule_id, _ in rules], self.embedder.embed([text for _, text in rules])))
        return self._rule_vectors

    def retrieve(self, result: AssessmentResult) -> dict[str, list[Evidence]]:
        """Evidence for every finding in a completed assessment, best first."""
        findings = [(service, risk) for service in result.recommendations for risk in service.risks]
        index = self._load() if findings else None
        if index is None or not index.rows:
            return {}
        queries = self.embedder.embed([self._query(service, risk) for service, risk in findings]
                                      + [self._needs(service, result) for service in result.recommendations])
        needs = {service.service_id: queries[len(findings) + position] for position, service in enumerate(result.recommendations)}
        rules = self._rules()
        return {risk.id: self._select(service, risk, queries[position], needs[service.service_id], rules, index)
                for position, (service, risk) in enumerate(findings)}

    def _query(self, service: ServiceRecommendation, risk: RiskEntry) -> str:
        question = next((q.text for q in self.kb.questions if q.id == risk.source_question_id), "")
        return f"{service.name}: {risk.title}. {risk.description} {question}"

    def _needs(self, service: ServiceRecommendation, result: AssessmentResult) -> str:
        """What the user said this service is for, so evidence close to their use case ranks first."""
        return f"{service.name}. " + " ".join(stated_needs(service.service_id, result, self.kb))

    def _select(self, service: ServiceRecommendation, risk: RiskEntry, query: np.ndarray, needs: np.ndarray,
                rules: dict[str, np.ndarray], index: _Index) -> list[Evidence]:
        similarity = index.vectors @ query
        fits = {other.id: index.vectors @ rules[other.id] for other in service.risks}
        relevance = index.vectors @ needs
        candidates = []
        for position in similarity.argsort()[::-1]:
            row, score = index.rows[position], float(similarity[position])
            if score < MIN_SIMILARITY:
                break
            if row["services"] and service.service_id not in row["services"]:
                continue
            if not row["services"] and score < MIN_SIMILARITY + GENERAL_PENALTY:
                continue
            own_question = row["locator"] == f"Checklist guidance: {risk.source_question_id}"
            if row["source_id"] == BUILT_IN and not own_question and not self._related_rule(row["locator"], service, risk):
                continue
            fit = {other.id: float(fits[other.id][position]) + TOPIC_WEIGHT * (other.dimension in row["topics"]) for other in service.risks}
            if max(fit.values()) > fit[risk.id] + SIBLING_MARGIN and not own_question:
                continue
            candidates.append((score + NEEDS_WEIGHT * float(relevance[position]), int(position)))
        # Dataset passages first: the rule matrix fills up what the datasets do not cover.
        candidates.sort(key=lambda item: (index.rows[item[1]]["source_id"] == BUILT_IN, -item[0]))
        picked: list[int] = []
        for _, position in candidates:
            if len(picked) == EVIDENCE_PER_FINDING:
                break
            if all(float(index.vectors[position] @ index.vectors[other]) < NEAR_DUPLICATE for other in picked):
                picked.append(position)
        return [Evidence(ref=f"K{number}", source_type="knowledge_base" if row["source_id"] == BUILT_IN else "dataset",
                         source=row["source"][:200], source_id=row["source_id"], passage_id=row["id"], locator=row["locator"],
                         excerpt=row["text"], url=row["url"], kind=row["kind"], similarity=round(float(similarity[position]), 3))
                for number, position in enumerate(picked, 1) for row in [index.rows[position]]]

    def _related_rule(self, locator: str, service: ServiceRecommendation, risk: RiskEntry) -> bool:
        """Whether a built-in passage is another service's rule for the same kind of risk.

        The finding's own rule is already a given, and its neighbours in the same service are other findings.
        """
        return any(locator.startswith(f"Rule {rule['id']}:") for service_id, other in self.kb.services.items()
                   if service_id != service.service_id for rule in other["risks"] if rule["dimension"] == risk.dimension)


def stated_needs(service_id: str, result: AssessmentResult, kb: KnowledgeBase) -> list[str]:
    """The requirement questions the user answered Yes to that led to this service."""
    triggers = kb.services[service_id].get("any_yes", [])
    return [q.text for q in kb.questions if q.id in triggers and result.answers.get(q.id) == Answer.YES]


def notes_from(result: AssessmentResult, evidence: dict[str, list[Evidence]]) -> dict[str, list[DatasetNote]]:
    """The dataset evidence in the shape the step guide counts ("2 to watch")."""
    notes: dict[str, list[DatasetNote]] = {}
    for service in result.recommendations:
        found = [DatasetNote(dataset=item.source, excerpt=_excerpt(item.excerpt), kind=item.kind, risk_id=risk.id)
                 for risk in service.risks for item in evidence.get(risk.id, []) if item.source_type == "dataset"]
        if found:
            notes[service.service_id] = found
    return notes
