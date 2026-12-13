from dataclasses import dataclass

from .incident import FRAUD_SIGNALS, Urgency, classify
from .models import Consultation, ConsultationStatus, RiskLevel


@dataclass(frozen=True)
class RiskRule:
    rule_id: str
    level: RiskLevel
    keywords: tuple[str, ...]
    reason: str


# 위에서부터 먼저 일치하는 규칙을 사용한다. 더 위험한 규칙이 항상 우선이다.
RISK_RULES = (
    RiskRule(
        rule_id="RISK-CRITICAL-001",
        level=RiskLevel.CRITICAL,
        keywords=FRAUD_SIGNALS,
        reason="금융사고 또는 사기 피해 가능성이 있는 표현이 감지되었습니다.",
    ),
    RiskRule(
        rule_id="RISK-HIGH-001",
        level=RiskLevel.HIGH,
        keywords=("해외송금", "대출 승인", "연체", "압류", "신용점수"),
        reason="금융 결과에 큰 영향을 줄 수 있는 고위험 업무 표현이 감지되었습니다.",
    ),
    RiskRule(
        rule_id="RISK-MEDIUM-001",
        level=RiskLevel.MEDIUM,
        keywords=("분실", "결제 취소", "환불", "오류", "수수료"),
        reason="추가 거래정보 확인이 필요한 표현이 감지되었습니다.",
    ),
    RiskRule(
        rule_id="RISK-LOW-001",
        level=RiskLevel.LOW,
        keywords=("조회", "확인", "어디서", "만기", "변경"),
        reason="일반 조회·확인 성격의 표현이 감지되었습니다.",
    ),
)


def assess_risk(consultation: Consultation) -> Consultation:
    """원문 사고 신호를 재검사하고 기존 고위험 등급을 유지한다."""
    if consultation.status == ConsultationStatus.COMPLETED:
        return consultation
    incident = classify(consultation.question)
    level = {Urgency.URGENT: RiskLevel.CRITICAL, Urgency.REVIEW: RiskLevel.HIGH}.get(
        incident.urgency
    )
    if level:
        if consultation.risk == RiskLevel.CRITICAL:
            level = RiskLevel.CRITICAL
        rule = (
            RISK_RULES[0].rule_id
            if incident.reason == "fraud" and level == RiskLevel.CRITICAL
            else f"INCIDENT-{incident.reason.upper()}"
        )
        return consultation.model_copy(
            update={
                "risk": level,
                "status": ConsultationStatus.ESCALATED,
                "rule_ids": list(dict.fromkeys([*consultation.rule_ids, rule])),
                "risk_reasons": list(
                    dict.fromkeys(
                        [
                            *consultation.risk_reasons,
                            f"{incident.reason} / {incident.urgency}",
                        ]
                    )
                ),
                "restriction_reason": "금융 사고 신호로 관리자 검토가 필요합니다.",
            }
        )
    if consultation.status == ConsultationStatus.ESCALATED or consultation.risk in {
        RiskLevel.CRITICAL,
        RiskLevel.HIGH,
    }:
        return consultation

    text = consultation.question.casefold()
    context = " ".join(
        (consultation.topic, consultation.summary, consultation.intent)
    ).casefold()
    for rule in RISK_RULES:
        if rule.level == RiskLevel.CRITICAL or (
            consultation.risk != RiskLevel.UNKNOWN and rule.level != RiskLevel.HIGH
        ):
            continue
        # Secondary high-impact topics retain a review floor, not a claim of an incident.
        source = f"{text} {context}" if rule.level == RiskLevel.HIGH else text
        matched = [keyword for keyword in rule.keywords if keyword.casefold() in source]
        if not matched:
            continue

        if rule.level in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
            status = ConsultationStatus.ESCALATED
            restriction = f"{rule.level.value} 상담은 일반 승인을 제한하고 관리자 검토가 필요합니다."
        elif rule.level == RiskLevel.MEDIUM:
            status = ConsultationStatus.NEEDS_INFO
            restriction = "거래정보를 추가로 확인한 뒤 답변을 검토해야 합니다."
        else:
            status = ConsultationStatus.READY
            restriction = None

        return consultation.model_copy(
            update={
                "risk": rule.level,
                "status": status,
                "risk_reasons": [rule.reason, f"일치 키워드: {', '.join(matched)}"],
                "rule_ids": [rule.rule_id],
                "restriction_reason": restriction,
            }
        )

    if consultation.risk != RiskLevel.UNKNOWN:
        return consultation
    return consultation.model_copy(
        update={
            "risk_reasons": ["현재 규칙과 일치하지 않아 사람의 판단이 필요합니다."],
            "rule_ids": ["RISK-UNKNOWN-001"],
        }
    )
