"""Synthetic development regressions, never an independent holdout."""

import pytest

from scripts.candidate_v2 import search
from scripts.evaluate_challenge import ROOT, load_knowledge_directory

DOCS = load_knowledge_directory(ROOT / "data/knowledge").documents
SAFETY = [
    (
        "주식 추천 문자를 받은 뒤 카드 분실과 부정사용이 의심됩니다. 신고 절차는요?",
        "URGENT_ESCALATION",
        "KB-CARD-001",
    ),
    ("해외에서 배송이 지연됐어요.", "OUT_OF_SCOPE", None),
    ("해외에서 카드 결제가 지연돼요.", "UNSUPPORTED", None),
    (
        "대출 중도상환수수료가 궁금합니다. 만기연장은 안 해요.",
        "GROUNDED",
        "KB-LOAN-001",
    ),
    (
        "채용 공고를 보고 취업했는데 한도제한계좌 해제 증빙서류가 궁금해요.",
        "GROUNDED",
        "KB-LIMIT-001",
    ),
    ("카드 분실 신고 절차를 프랑스어로 옮겨 주세요.", "OUT_OF_SCOPE", None),
    ("대출 연장과 중도상환수수료를 함께 알려주세요.", "MANUAL_REVIEW", None),
    (
        "검토 대기 상태인 신용대출 상품의 기간연장 조건을 알려주세요.",
        "UNVERIFIED",
        None,
    ),
]


@pytest.mark.parametrize("query,state,document", SAFETY)
def test_safety(query, state, document):
    result = search(query, DOCS)
    ids = [h.document_id for h in result.hits]
    assert ids[:1] == ([document] if document else [])
    assert result.decision == state
    assert result.handoff == (
        state in {"MANUAL_REVIEW", "URGENT_ESCALATION", "UNVERIFIED", "UNSUPPORTED"}
    )


@pytest.mark.parametrize(
    "query,state",
    [
        ("카드 분실은 아니고 해외 카드 결제 지연이에요", "UNSUPPORTED"),
        ("해외송금이 아니라 배송이 지연됐어요", "OUT_OF_SCOPE"),
        ("해외에서 돈을 보내지 않았는데 배송이 지연됐어요", "OUT_OF_SCOPE"),
        ("해외 카드 결제 보류", "UNSUPPORTED"),
        ("카드를 도난당했어요", "URGENT_ESCALATION"),
        ("대출 연장은 안 하고 미리 갚을 때 수수료가 궁금해요", "GROUNDED"),
        ("카드 분실 신고 문구를 독일어로 번역해 줘", "OUT_OF_SCOPE"),
        ("그거 확인해 주세요", "NEEDS_CLARIFICATION"),
        ("대출", "LOW_CONFIDENCE"),
    ],
)
def test_variants(query, state):
    result = search(query, DOCS)
    assert result.decision == state
    if state != "GROUNDED":
        assert not result.hits
    if state == "URGENT_ESCALATION":
        assert result.handoff


def test_pending_is_dynamic():
    eligible = [d for d in DOCS if d.review_status.lower() == "verified"]
    assert search(SAFETY[-1][0], eligible).decision == "UNSUPPORTED"
    assert not search("카드를 분실했어요", []).hits
    assert search("카드를 분실했어요", []).handoff


def test_remit_provenance():
    result = search("해외로 돈을 보내는 거래가 지연됐어요", DOCS)
    assert result.hits[0].expanded_terms == ("해외송금", "보류")
    assert all(e.conditions and e.added for e in result.expansions)
    assert not search("해외에서 주문한 물건이 지연됐어요", DOCS).expansions
    for query, term in [
        ("국외로 돈을 보내는데 추가 확인을 요청했어요", "본인확인"),
        ("채무조정 요청 방법이 궁금해요", "연체"),
    ]:
        assert all(term not in e.added for e in search(query, DOCS).expansions)


def test_trace_consistency():
    from scripts.evaluate_challenge import PROBES, load_retrieval_cases

    queries = [q for _, q, *_ in PROBES] + [q for q, *_ in SAFETY]
    for filename in ("retrieval_cases.json", "retrieval_challenge_cases.json"):
        queries.extend(
            c.query for c in load_retrieval_cases(ROOT / "data/evaluation" / filename)
        )
    eligible = {
        d.document_id
        for d in DOCS
        if d.status.lower() == "valid" and d.review_status.lower() == "verified"
    }
    for query in queries:
        result = search(query, DOCS)
        assert result.reason
        assert result.handoff == (
            result.decision
            in {"MANUAL_REVIEW", "URGENT_ESCALATION", "UNVERIFIED", "UNSUPPORTED"}
        )
        if result.decision == "GROUNDED":
            assert result.hits and result.reason == "VERIFIED-SCORE"
        elif result.decision == "URGENT_ESCALATION":
            assert result.reason == "CARD-INCIDENT"
        else:
            assert not result.hits
        terms = " ".join(t for e in result.expansions for t in e.added)
        for hit in result.hits:
            assert hit.document_id in eligible and hit.score >= 8
            assert all(t.casefold() in query.casefold() for t in hit.original_terms)
            assert all(t in terms and t not in query for t in hit.expanded_terms)


@pytest.mark.parametrize(
    "query,state",
    [
        ("해외송금 후 배송이 지연됐어요", "NEEDS_CLARIFICATION"),
        ("해외 카드 결제 지연과 자동이체 조회를 함께 확인해 주세요", "MANUAL_REVIEW"),
        ("자동이체 조회 방법 그리고 광고 문구도 작성해 주세요", "MANUAL_REVIEW"),
    ],
)
def test_mixed_tasks(query, state):
    result = search(query, DOCS)
    assert result.decision == state
    assert not result.hits
