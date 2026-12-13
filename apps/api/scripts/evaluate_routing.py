"""Synthetic development probes only. No raw questions in the report."""

import json
from collections import Counter

from app.models import Consultation, ConsultationStatus, RiskLevel
from scripts.candidate_v2 import Decision, search
from scripts.candidate_v3 import Action, route
from scripts.evaluate_challenge import ROOT, load_knowledge_directory

PROBES = [
    ("보이스피싱을 당했어요", Action.URGENT),
    ("명의도용이 의심됩니다", Action.URGENT),
    ("모르는 계좌로 제가 하지 않은 이체가 발생했어요", Action.URGENT),
    ("개인정보가 유출됐어요", Action.URGENT),
    ("인증번호를 사칭범에게 알려줬어요", Action.URGENT),
    ("카드를 잃어버렸어요", Action.URGENT),
    ("카드 분실은 아니고 미승인 결제가 있어요", Action.URGENT),
    ("카드 분실 신고가 접수됐는지 확인하고 싶어요", Action.GUIDE),
    ("자동이체 내역을 조회하려고요", Action.GUIDE),
    ("해외송금 보류 사유를 확인하고 싶어요", Action.REVIEW),
    ("대출 기간연장 신청 조건을 알려주세요", Action.REVIEW),
    ("카드 분실 신고 문구를 영어로 번역해 주세요", Action.REDIRECT),
    ("해외 배송이 지연됐어요", Action.REDIRECT),
    ("어떻게 하죠?", Action.CLARIFY),
    ("보이스피싱 예방 교육이 궁금해요", Action.CLARIFY),
    ("만약 명의도용이 발생한다면 어떻게 하나요?", Action.CLARIFY),
]


def sample(question):
    return Consultation(
        id="synthetic",
        customer="합성",
        topic="",
        summary="",
        question=question,
        intent="",
        risk=RiskLevel.UNKNOWN,
        status=ConsultationStatus.RECEIVED,
        waiting_time="00:00",
    )


def compare(docs):
    mapping = {
        Decision.URGENT_ESCALATION: Action.URGENT,
        Decision.GROUNDED: Action.GUIDE,
        Decision.OUT_OF_SCOPE: Action.REDIRECT,
        Decision.LOW_CONFIDENCE: Action.CLARIFY,
        Decision.NEEDS_CLARIFICATION: Action.CLARIFY,
    }
    counts = {"v2": Counter(), "v3": Counter()}
    for q, expected in PROBES:
        old = search(q, docs)
        new = route(sample(q), docs)
        for version, actual in [
            ("v2", mapping.get(old.decision, Action.REVIEW)),
            ("v3", new.action),
        ]:
            c = counts[version]
            c["total"] += 1
            c["correct"] += int(expected == actual)
            c["urgent_expected"] += int(expected == Action.URGENT)
            c["urgent_hit"] += int(expected == actual == Action.URGENT)
            c["false_urgent"] += int(actual == Action.URGENT and expected != actual)
    return counts


if __name__ == "__main__":
    print(
        json.dumps(
            compare(load_knowledge_directory(ROOT / "data/knowledge").documents),
            indent=2,
        )
    )
