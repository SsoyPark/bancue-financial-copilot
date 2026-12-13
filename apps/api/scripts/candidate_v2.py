"""Offline search policy. No service imports this module."""

import re
from dataclasses import dataclass
from enum import StrEnum

from app.knowledge import KnowledgeDocument, search_knowledge
from app.query import QUERY_EXPANSION_RULES
from scripts.candidate_v1 import COVERAGE_RULES, EXPANSION_RULES, SCOPE_RULES


class Decision(StrEnum):
    GROUNDED = "GROUNDED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    UNSUPPORTED = "UNSUPPORTED"
    UNVERIFIED = "UNVERIFIED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    URGENT_ESCALATION = "URGENT_ESCALATION"


@dataclass(frozen=True)
class Expansion:
    rule: str
    # Matched rule predicates, never raw customer text.
    conditions: tuple[str, ...]
    added: tuple[str, ...]


@dataclass(frozen=True)
class Hit:
    document_id: str
    score: int
    original_terms: tuple[str, ...]
    expanded_terms: tuple[str, ...]


@dataclass(frozen=True)
class Result:
    decision: Decision
    reason: str
    hits: tuple[Hit, ...] = ()
    expansions: tuple[Expansion, ...] = ()

    @property
    def handoff(self):
        return self.decision in {
            Decision.URGENT_ESCALATION,
            Decision.MANUAL_REVIEW,
            Decision.UNVERIFIED,
            Decision.UNSUPPORTED,
        }


# Reuse v1 vocabulary, not its unconditional veto or unrestricted remittance rules.
SCOPE = dict(SCOPE_RULES)
SCOPE["SCOPE-TRANSLATE"] = r"번역|어로\s*(옮겨|바꿔|변환)"
BACKGROUND = r"보고|읽고|받은|받고|봤는데|다니는데|근무|때문에"
TASK = r"작성|써\s*줘|추천|만들|지어|골라|알려|필요|궁금|디자인|개발|명세"
INCIDENT = r"분실|도난|부정\s*사용|잃어버|하지 않은 결제|산 적 없는"
EXTENSION = r"(?<!자동)(?:만기|기간)?연장|(?:만기|기간)\s+연장|재약정|만기.{0,8}늘리"
NEGATION = (
    r"\s*(?:은|는|을|를|이|가)?\s*(?:하지\s*않|안\s*(?:하|해)|말고|아니|아닌|필요\s*없)"
)
REMIT = r"송금|수취인|수취국가|(?:돈|금액).{0,12}보[내낼냈]"
EXPANSIONS = (
    tuple((r.rule_id, r.required_phrases, r.added_terms) for r in QUERY_EXPANSION_RULES)
    + EXPANSION_RULES
)


def scope_reason(text):
    for rule, pattern in SCOPE.items():
        for match in re.finditer(pattern, text, re.IGNORECASE):
            tail = text[match.end() :]
            if re.match(NEGATION, tail) or re.search(BACKGROUND, tail.split(".")[0]):
                continue
            if rule == "SCOPE-TRANSLATE" or re.search(TASK, text[match.start() :]):
                return rule
    return None


def expand(text):
    additions = []
    trace = []
    for rule, conditions, terms in EXPANSIONS:
        if not all(re.search(pattern, text) for pattern in conditions):
            continue
        if "해외송금" in terms:
            if not re.search(REMIT, text):
                continue
            conditions = (*conditions, REMIT)
        if rule == "EXP-ARREARS":
            terms = ("채무조정",)
        if rule == "EXP-REMIT-CHECK" and "본인" not in text:
            # A request for extra checks does not imply identity verification.
            terms = ("해외송금",)
        new = tuple(t for t in terms if t not in text and t not in additions)
        if new:
            additions.extend(new)
            trace.append(Expansion(rule, conditions, new))
    return " ".join([text, *additions]), tuple(trace)


def rank(text, docs):
    expanded, trace = expand(text)
    matches = search_knowledge(expanded, docs, limit=3, use_query_expansion=False)
    hits = tuple(
        Hit(
            m.document.document_id,
            m.score,
            tuple(t for t in m.matched_terms if t.casefold() in text),
            tuple(t for t in m.matched_terms if t.casefold() not in text),
        )
        for m in matches
    )
    return hits, trace


def search(query: str, docs: list[KnowledgeDocument]) -> Result:
    text = " ".join(query.casefold().split())
    # Scope simple denials to the operation, leaving surrounding requests intact.
    text = re.sub(r"(?:해외\s*송금|분실|도난|부정\s*사용)" + NEGATION, " ", text)
    text = re.sub(r"연체(?:되)?지(?:는)?[ ]*않", " ", text)
    text = re.sub(r"보내지\s*않", " ", text)
    scope = scope_reason(text)
    incident = re.search(INCIDENT, text) and re.search(r"카드|결제|승인", text)
    personal = re.search(
        r"의심|잃어버렸|당했|분실했|신고하고|신고하려|승인됐|하지 않은|산 적 없", text
    )
    if incident and (personal or not scope):
        # Never attach unrelated background documents to an urgent referral.
        card_docs = [d for d in docs if "카드" in d.keywords and "분실" in d.keywords]
        hits, trace = rank(text, card_docs)
        return Result(Decision.URGENT_ESCALATION, "CARD-INCIDENT", hits, trace)
    if scope:
        if re.search(r"그리고|동시에|함께|추가로", text) and re.search(
            r"신청|신고|조회|수수료", text
        ):
            return Result(Decision.MANUAL_REVIEW, "MIXED-SCOPE")
        return Result(Decision.OUT_OF_SCOPE, scope)
    if re.search(r"배송|택배", text):
        if re.search(REMIT, text):
            return Result(Decision.NEEDS_CLARIFICATION, "AMBIGUOUS-TRANSFER")
        return Result(Decision.OUT_OF_SCOPE, "LOGISTICS")
    payment_delay = re.search(r"카드|결제", text) and re.search(
        r"지연|멈춰|멈췄|보류", text
    )

    # Remove only negated extension mentions, regardless of clause order.
    active = re.sub(f"(?:{EXTENSION}){NEGATION}", " ", text)
    extension = "대출" in active and re.search(EXTENSION, active)
    gaps = [
        rule
        for rule, pattern in COVERAGE_RULES
        if rule != "COVERAGE-EXTENSION" and re.search(pattern, active)
    ]
    if payment_delay:
        gaps.append("PAYMENT-DELAY")
    if extension or gaps:
        if re.search(
            r"중도\s*상환|채무\s*조정|연체이자|자동이체|자동납부|한도제한계좌|해외송금|재예치|미리\s*갚",
            active,
        ):
            return Result(Decision.MANUAL_REVIEW, "MIXED-COVERAGE")
        if extension:
            pending = any(
                "대출" in d.keywords
                and "연장" in d.keywords
                and d.status.casefold() == "valid"
                and d.review_status.casefold() != "verified"
                for d in docs
            )
            if pending:
                return Result(Decision.UNVERIFIED, "EXTENSION-PENDING")
            return Result(Decision.UNSUPPORTED, "EXTENSION-SCOPE-UNKNOWN")
        return Result(Decision.UNSUPPORTED, gaps[0])
    if not text or re.fullmatch(
        r"(?:그거|이거|어떻게|확인|조회|변경|수수료|도와|해|하나요|주세요|좀|[ ?.!])+",
        text,
    ):
        return Result(Decision.NEEDS_CLARIFICATION, "MISSING-SUBJECT")
    hits, trace = rank(active, docs)
    if len(hits) > 1 and hits[0].score == hits[1].score:
        return Result(Decision.NEEDS_CLARIFICATION, "TIED-SCORE", (), trace)
    if not hits:
        return Result(Decision.LOW_CONFIDENCE, "NO-QUALIFYING-HIT", (), trace)
    return Result(Decision.GROUNDED, "VERIFIED-SCORE", hits, trace)
