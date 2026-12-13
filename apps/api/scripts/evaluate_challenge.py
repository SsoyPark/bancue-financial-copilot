"""Run the existing Bancue retrieval evaluator on a separate challenge set."""
import argparse
import collections
import json
from dataclasses import asdict
from pathlib import Path

from app.evaluation import RetrievalCase, compare_retrieval, load_retrieval_cases
from app.knowledge import load_knowledge_directory
from scripts.candidate_v1 import candidate_search
from scripts.candidate_v2 import search

ROOT = Path(__file__).resolve().parents[1]


def summarize(report, categories):
    totals = collections.defaultdict(lambda: {'cases': 0, 'top1_or_abstain': 0, 'top3_or_abstain': 0})
    failures = []
    positive_no_results = 0
    for result in report.results:
        group = totals[categories[result.case_id]]
        group['cases'] += 1
        top1 = result.passed if result.expected_no_answer else result.hit_rank == 1
        group['top1_or_abstain'] += int(top1)
        group['top3_or_abstain'] += int(result.passed)
        positive_no_results += int(not result.expected_no_answer and not result.retrieved_document_ids)
        if not top1:
            failures.append({'case_id': result.case_id, 'category': categories[result.case_id],
                             'expected': result.expected_document_ids, 'retrieved': result.retrieved_document_ids,
                             'hit_rank': result.hit_rank, 'outcome': result.outcome})
    data = report.model_dump(exclude={'results'})
    data['false_positive_rate'] = round(report.false_positive_cases / report.no_answer_cases, 4) if report.no_answer_cases else None
    data['positive_abstention_rate'] = round(positive_no_results / report.positive_cases, 4) if report.positive_cases else None
    data['top1_or_abstain_accuracy'] = round(sum(v['top1_or_abstain'] for v in totals.values()) / report.total_cases, 4) if report.total_cases else None
    data['by_category'] = dict(totals)
    data['top1_failures'] = failures
    return data




def evaluate_candidate(cases, docs, categories, *, legacy=False):
    totals = collections.defaultdict(lambda: {"cases": 0, "top1_or_abstain": 0, "top3_or_abstain": 0})
    failures, outcomes = [], []
    hits1 = hits3 = abstains = fp = positive_abstains = 0
    rr = 0.0
    positives = sum(bool(c.expected_document_ids) for c in cases)
    negatives = len(cases) - positives
    for c in cases:
        expected = set(c.expected_document_ids)
        if legacy:
            retrieved, decision, rules = candidate_search(c.query, docs)
        else:
            result = search(c.query, docs)
            retrieved = [hit.document_id for hit in result.hits]
            decision = result.decision.value
            rules = [e.rule for e in result.expansions]
        rank = next((i for i, d in enumerate(retrieved, 1) if d in expected), None)
        top1 = rank == 1 if expected else not retrieved
        top3 = rank is not None and rank <= 3 if expected else not retrieved
        if expected:
            hits1 += int(rank == 1)
            hits3 += int(rank is not None and rank <= 3)
            rr += 1 / rank if rank else 0
            positive_abstains += int(not retrieved)
        else:
            abstains += int(not retrieved)
            fp += int(bool(retrieved))
        group = totals[categories[c.case_id]]
        group['cases'] += 1
        group['top1_or_abstain'] += int(top1)
        group['top3_or_abstain'] += int(top3)
        row = {'case_id': c.case_id, 'category': categories[c.case_id], 'expected': sorted(expected), 'retrieved': retrieved, 'hit_rank': rank, 'decision': decision, 'expansion_rules': rules, 'top1_pass': top1}
        if not legacy:
            row.update(asdict(result), handoff=result.handoff)
        outcomes.append(row)
        if not top1:
            failures.append(row)
    ratio = lambda a, b: round(a / b, 4) if b else None
    return {'mode': 'experimental-scope-and-expansion-v1' if legacy else 'experimental-safety-v2', 'total_cases': len(cases), 'positive_cases': positives, 'no_answer_cases': negatives,
            'passed_cases': hits3 + abstains, 'failed_cases': len(cases) - hits3 - abstains, 'recall_at_1': ratio(hits1, positives), 'recall_at_3': ratio(hits3, positives),
            'mrr': ratio(rr, positives), 'no_answer_accuracy': ratio(abstains, negatives), 'overall_accuracy': ratio(hits3 + abstains, len(cases)),
            'top1_or_abstain_accuracy': ratio(hits1 + abstains, len(cases)), 'false_positive_cases': fp, 'false_positive_rate': ratio(fp, negatives),
            'positive_abstention_rate': ratio(positive_abstains, positives), 'by_category': dict(totals), 'top1_failures': failures, 'case_decisions': outcomes}


# Additional authored probes are intentionally not used as a release gate.
# They are written after examining the challenge errors; not a blind holdout.
PROBES = [
    ('P-001', '자동이체 내역을 영어로 번역해 주세요.', [], 'scope'),
    ('P-002', '카드 분실 신고를 위한 고객 안내 광고 문구를 작성해 주세요.', [], 'scope'),
    ('P-003', '한도제한계좌 해제 기능의 API 명세서를 작성해 주세요.', [], 'scope'),
    ('P-004', '취업한 지 한 달 됐는데 한도제한계좌 해제 증빙서류가 궁금해요.', ['KB-LIMIT-001'], 'false_rejection'),
    ('P-005', '광고회사에 다니는데 대출 연체 채무조정을 요청하고 싶어요.', ['KB-LOAN-ARREARS-001'], 'false_rejection'),
    ('P-006', '자동이체 내역을 조회하다 오류가 났는데 조회 방법을 알려주세요.', ['KB-AUTO-001'], 'false_rejection'),
    ('P-007', '매월 요금이 빠져나가는 계좌를 바꾸고 싶습니다.', ['KB-AUTO-001'], 'paraphrase'),
    ('P-008', '정기예금 기간이 끝나면 다시 맡길 수 있는 조건이 궁금합니다.', ['KB-DEPOSIT-001'], 'paraphrase'),
    ('P-009', '빌린 돈을 미리 갚을 때 별도 비용을 내야 하나요?', ['KB-LOAN-001'], 'paraphrase'),
    ('P-010', '국외로 돈을 보낼 때 은행이 추가 확인을 요청했어요.', ['KB-REMIT-001'], 'paraphrase'),
    ('P-011', '카드 결제를 취소한 지 며칠 됐는데 환불이 아직 안 들어왔어요.', [], 'coverage'),
    ('P-012', '신용대출 기간연장 심사 결과는 어떻게 확인하나요?', [], 'coverage'),
    ('P-013', '잘못 이체한 돈을 돌려받는 방법을 알려주세요.', [], 'coverage'),
    ('P-014', '카드 분실과 부정사용이 의심됩니다. 신고 절차를 알려주세요.', ['KB-CARD-001'], 'false_rejection'),
    ('P-015', '대출 만기연장은 하지 않고 중도상환수수료만 확인하려고요.', ['KB-LOAN-001'], 'mixed_intent'),
    ('P-016', '해외송금 보류 중인데 수취국가 확인이 필요할까요?', ['KB-REMIT-001'], 'false_rejection'),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    path = ROOT / 'data/evaluation/retrieval_challenge_cases.json'
    raw = json.loads(path.read_text(encoding='utf-8'))['cases']
    cases = load_retrieval_cases(path)
    docs = load_knowledge_directory(ROOT / 'data/knowledge').documents
    categories = {row['case_id']: row['category'] for row in raw}
    if len(categories) != len(cases):
        raise ValueError('Duplicate case IDs')
    eligible = {d.document_id for d in docs if d.status.lower() == 'valid' and d.review_status.lower() == 'verified'}
    if any(set(c.expected_document_ids) - eligible for c in cases):
        raise ValueError('A challenge label references an unavailable or unverified document')
    comparison = compare_retrieval(cases, docs)
    result = {'dataset': 'synthetic challenge v1.0-draft', 'label_status': 'proposed; requires human review',
              'baseline': summarize(comparison.baseline, categories),
              'current': summarize(comparison.improved, categories)}
    result['candidate'] = evaluate_candidate(cases, docs, categories)
    regression = load_retrieval_cases(ROOT / 'data/evaluation/retrieval_cases.json')
    result['candidate_regression'] = evaluate_candidate(regression, docs, {c.case_id: 'regression' for c in regression})
    probes = [RetrievalCase(case_id=i, query=q, expected_document_ids=e, description=g) for i,q,e,g in PROBES]
    probe_categories = {i:g for i,q,e,g in PROBES}
    probe_current = compare_retrieval(probes, docs).improved
    result['additional_probes'] = {'label_status': 'authored after error analysis; not an independent holdout', 'current': summarize(probe_current, probe_categories), 'candidate': evaluate_candidate(probes, docs, probe_categories)}
    result['legacy'] = {
        'candidate': evaluate_candidate(cases, docs, categories, legacy=True),
        'candidate_regression': evaluate_candidate(regression, docs, {c.case_id: 'regression' for c in regression}, legacy=True),
        'additional_probes': evaluate_candidate(probes, docs, probe_categories, legacy=True),
    }
    result['candidate_status'] = 'diagnostic prototype only; live search unchanged; proposed labels not independently validated'
    encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding='utf-8')
    # Keep all candidate decisions in the artifact, but omit successful case details from CI logs.
    def compact(value):
        if isinstance(value, dict):
            return {k: compact(v) for k, v in value.items() if k != 'case_decisions'}
        if isinstance(value, list):
            return [compact(v) for v in value]
        return value
    print(json.dumps(compact(result), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
