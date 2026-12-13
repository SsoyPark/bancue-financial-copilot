"""Offline routing comparison. V2 retrieves evidence, not the final action."""

from dataclasses import dataclass
from enum import StrEnum

from app.incident import Incident, Urgency, classify, context_conflict
from app.models import Consultation, ConsultationStatus, RiskLevel
from app.risk import assess_risk
from scripts.candidate_v2 import Decision, Result, scope_reason, search


class Action(StrEnum):
    URGENT = "urgent"
    REVIEW = "review"
    CLARIFY = "clarify"
    GUIDE = "guide"
    REDIRECT = "redirect"


@dataclass(frozen=True)
class Route:
    risk: RiskLevel
    incident: Incident
    purpose: str
    coverage: str
    retrieval: Result
    action: Action
    reason: str


def route(item: Consultation, docs) -> Route:
    question = item.question
    incident = classify(question)
    risk = assess_risk(item).risk
    retrieval = search(question, docs)
    purpose = scope_reason(question.casefold()) or "consultation"
    coverage = {
        Decision.UNSUPPORTED: "unsupported",
        Decision.UNVERIFIED: "pending",
        Decision.OUT_OF_SCOPE: "outside",
        Decision.MANUAL_REVIEW: "mixed",
    }.get(retrieval.decision, "evidence-found" if retrieval.hits else "unknown")

    # Generated fields may trigger review, never assert a customer incident.

    if incident.urgency == Urgency.URGENT:
        action, reason = Action.URGENT, incident.reason
    elif (
        risk in {RiskLevel.HIGH, RiskLevel.CRITICAL}
        or item.status == ConsultationStatus.ESCALATED
        or incident.urgency == Urgency.REVIEW
    ):
        action, reason = Action.REVIEW, "restricted-risk"
    elif context_conflict(question, item.topic, item.summary, item.intent):
        action, reason = Action.REVIEW, "context-conflict"
    elif coverage == "outside":
        action, reason = Action.REDIRECT, retrieval.reason
    elif coverage in {"unsupported", "pending", "mixed"}:
        action, reason = Action.REVIEW, retrieval.reason
    elif not retrieval.hits:
        action, reason = Action.CLARIFY, retrieval.reason
    else:
        action, reason = Action.GUIDE, "evidence-for-review"
    return Route(risk, incident, purpose, coverage, retrieval, action, reason)
