import json
from types import SimpleNamespace

import pytest

from app.ai_analysis import analyze_consultation_with_llm
from app.draft import generate_grounded_draft
from app.incident import Urgency, classify
from app.knowledge import attach_evidence, load_knowledge_directory
from app.models import ActionRequest, ConsultationStatus, RiskLevel
from app.quality import evaluate_draft_quality
from app.risk import assess_risk
from app.workflow import WorkflowError, apply_action
from scripts.candidate_v2 import search
from scripts.candidate_v3 import Action, route
from scripts.evaluate_challenge import PROBES as DIAGNOSTICS
from scripts.evaluate_challenge import ROOT, load_retrieval_cases
from scripts.evaluate_routing import PROBES, sample

DOCS = load_knowledge_directory(ROOT / "data/knowledge").documents


@pytest.mark.parametrize("question,expected", PROBES)
def test_routing(question, expected):
    result = route(sample(question), DOCS)
    assert result.action == expected
    if expected == Action.URGENT:
        assert route(sample(question), []).action == expected
        assert result.risk == RiskLevel.CRITICAL


@pytest.mark.parametrize(
    "question",
    [
        "“명의도용이 의심됩니다”를 인용한 교육 자료입니다.",
        "카드를 분실하면 어떻게 하나요?",
        "보이스피싱 피해가 아닙니다.",
        "카드 분실은 아니고 결제가 늦어요",
        "보이스피싱 예방 안내를 받았어요",
        "인증번호를 알려주지 않았어요",
        "가상 상황에서 개인정보가 유출됐을 때 대처는?",
    ],
)
def test_not_actual(question):
    assert classify(question).urgency in {Urgency.INFORMATION, Urgency.NONE}


@pytest.mark.parametrize(
    "question",
    [
        "카드 분실은 아닙니다. 그런데 명의도용이 의심돼요",
        "보이스피싱 예방 교육 후 실제로 OTP를 넘겼어요",
        "피해가 없다고 생각했지만 돈이 무단 출금됐어요",
        "제 비밀번호가 노출됐습니다",
    ],
)
def test_actual_incident(question):
    assert classify(question).urgency == Urgency.URGENT


class FakeAnalysis:
    model = "offline"
    configured = True

    def __init__(self, summary, intent):
        self.summary, self.intent = summary, intent

    def generate(self, system, prompt):
        assert "654321" not in prompt
        return SimpleNamespace(
            model=self.model,
            latency_ms=1,
            text=json.dumps(
                dict(
                    summary=self.summary,
                    intent=self.intent,
                    risk="Low",
                    confidence=0.9,
                    required_checks=[],
                    rationale=[],
                )
            ),
        )


def test_generated_omission_and_low_risk_cannot_override_source():
    item = sample("OTP 654321을 사칭범에게 알려줬어요").model_copy(
        update=dict(topic="자동이체", risk=RiskLevel.LOW)
    )
    analyzed = analyze_consultation_with_llm(
        item, FakeAnalysis("자동이체 조회", "자동이체 내역 조회")
    )
    service = generate_grounded_draft(attach_evidence(analyzed, DOCS))
    assert service.retrieval_trace.original_query == " ".join(
        [service.topic, service.summary, service.question, service.intent]
    )
    assert service.evidence and service.risk == RiskLevel.CRITICAL
    result = route(service, DOCS)
    assert result.action == Action.URGENT and not result.retrieval.hits
    with pytest.raises(WorkflowError, match="관리자"):
        apply_action(
            service,
            ActionRequest(action="approve", confirmed_checks=service.required_checks),
        )
    moved = apply_action(service, ActionRequest(action="escalate"))
    assert (
        moved.status == ConsultationStatus.ESCALATED
        and moved.action_history[-1].action == "escalate"
    )


def test_generated_false_incident_only_requires_review():
    item = sample("자동이체 내역을 조회하려고요").model_copy(
        update=dict(topic="자동이체")
    )
    analyzed = analyze_consultation_with_llm(
        item, FakeAnalysis("카드 분실이 의심됩니다", "명의도용이 발생했어요")
    )
    result = route(attach_evidence(analyzed, DOCS), DOCS)
    assert result.action == Action.REVIEW and result.reason == "context-conflict"
    assert result.retrieval.hits[0].document_id == "KB-AUTO-001"
    with pytest.raises(WorkflowError, match="원문"):
        apply_action(analyzed, ActionRequest(action="approve"))


def test_evidence_parity():
    questions = [q for _, q, *_ in DIAGNOSTICS]
    for filename in ["retrieval_cases.json", "retrieval_challenge_cases.json"]:
        questions.extend(
            c.query for c in load_retrieval_cases(ROOT / "data/evaluation" / filename)
        )
    for q in questions:
        assert route(sample(q), DOCS).retrieval == search(q, DOCS)


def draft():
    return generate_grounded_draft(
        attach_evidence(assess_risk(sample("자동이체 내역을 조회하려고요")), DOCS)
    )


@pytest.mark.parametrize(
    "q",
    [
        "해외송금 보류",
        "카드 분실",
        "중도상환수수료",
        "예금 재예치",
        "한도제한계좌 해제",
        "채무조정",
        "자동이체 조회",
    ],
)
def test_required_guidance(q):
    item = draft().model_copy(
        update=dict(
            question=q,
            draft="고객님의 문의 내용을 확인했습니다. 자세한 내용은 상담사 검토 후 다시 안내하겠습니다.",
        )
    )
    assert any(
        c.check_id == "QUALITY-GUIDANCE-001" and not c.passed
        for c in evaluate_draft_quality(item).checks
    )


@pytest.mark.parametrize(
    "addition,check",
    [
        ("전액 보상해 드립니다.", "PROMISE"),
        ("내일 처리됩니다.", "PROMISE"),
        ("사흘 안에 입금하겠습니다.", "PROMISE"),
        ("OTP 654321", "PII"),
        ("test@example.org", "PII"),
        ("카드번호 0000-0000-0000-0000", "PII"),
    ],
)
def test_stale_pass_does_not_allow_unsafe_edit(addition, check):
    original = draft()
    assert original.draft_quality.status == "Passed"
    item = original.model_copy(update=dict(draft=addition + " " + original.draft))
    report = evaluate_draft_quality(item)
    assert any(
        c.check_id == f"QUALITY-{check}-001" and not c.passed for c in report.checks
    )
    assert (
        addition not in report.model_dump_json()
        and "654321" not in report.model_dump_json()
    )
    with pytest.raises(WorkflowError, match="품질"):
        apply_action(
            item, ActionRequest(action="approve", confirmed_checks=item.required_checks)
        )


def test_no_quality_blocks_approval():
    item = draft().model_copy(update=dict(draft_quality=None))
    with pytest.raises(WorkflowError, match="품질"):
        apply_action(
            item, ActionRequest(action="approve", confirmed_checks=item.required_checks)
        )


def test_pending_source_and_manual_escalation_block_approval():
    original = draft()
    pending = [
        e.model_copy(update={"review_status": "Review Required"})
        for e in original.evidence
    ]
    for item in [
        original.model_copy(update={"evidence": pending}),
        apply_action(original, ActionRequest(action="escalate")),
    ]:
        with pytest.raises(WorkflowError):
            apply_action(
                item,
                ActionRequest(action="approve", confirmed_checks=item.required_checks),
            )


def test_review_survives_model_reanalysis():
    item = apply_action(sample("자동이체 조회"), ActionRequest(action="escalate"))
    result = analyze_consultation_with_llm(item, FakeAnalysis("자동이체", "조회"))
    assert result.status == ConsultationStatus.ESCALATED
    assert route(result, DOCS).action == Action.REVIEW


def test_spaced_code_is_masked():
    from app.pii import mask_text

    masked = mask_text("인증 번호는 123 456입니다")
    assert "123" not in masked.text and "456" not in masked.text
    assert masked.detected_types == ("인증정보",)
