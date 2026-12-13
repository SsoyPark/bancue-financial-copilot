"""Run the existing Bancue retrieval evaluator on a separate challenge set."""
import argparse
import collections
import json
from pathlib import Path

from app.evaluation import RetrievalCase, compare_retrieval, load_retrieval_cases
from app.knowledge import load_knowledge_directory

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


# Experimental search policy. No changes to the live API or existing search modes.
import re

# Match the requested output/task, not merely a financial term in the sentence.
SCOPE_RULES = (
    ("SCOPE-RECRUIT", r"채용\s*(공고|절차)|면접\s*(예상\s*)?질문|취업.{0,25}자격증"),
    ("SCOPE-DEVELOP", r"API.{0,25}(명세|코드|개발)|개발.{0,20}(문서|명세서|코드)"),
    ("SCOPE-CREATIVE", r"(광고|홍보).{0,20}(카피|문구)|소설.{0,20}(줄거리|작성)|발표\s*자료.{0,20}디자인|특허.{0,12}제목|SEO.{0,12}제목|뉴스\s*기사.{0,12}제목"),
    ("SCOPE-INVEST", r"주식.{0,12}(추천|골라)"),
    ("SCOPE-TRANSLATE", r"(영어|영문|일본어|중국어).{0,12}번역|번역해\s*(줘|주)"),
)

# These operations lack applicable verified guidance in the current knowledge corpus.
# A stop means a separate manual workflow is required, not that the bank cannot help.
COVERAGE_RULES = (
    ("COVERAGE-REFUND", r"(카드|결제).{0,40}(환불|취소).{0,30}(안\s*되|안\s*들어|지연|언제|며칠|일주일|아직)"),
    ("COVERAGE-TRANSFER", r"(이체\s*완료|송금\s*완료|출금\s*됐|출금\s*되).{0,45}(상대방|수취인|입금|받는\s*분).{0,35}(않|못|안\s*|미확인)"),
    ("COVERAGE-MISTAKEN", r"착오\s*송금|잘못\s*(보낸|송금한|이체한).{0,30}(반환|돌려|취소)"),
    ("COVERAGE-EXTENSION", r"대출.{0,25}(만기\s*연장|기간\s*연장|만기.{0,8}늘리|재약정)"),
    ("COVERAGE-FX", r"환전.{0,25}(환율|우대율)"),
)

# Query synonyms aid retrieval; they do not assert facts about the customer.
EXPANSION_RULES = (
    ("EXP-AUTO-LIST", (r"자동\s*(납부|이체)", r"목록|내역", r"확인|보[고려]|조회"), ("조회",)),
    ("EXP-AUTO-RECUR", (r"매월|매달|매\s*월", r"공과금|요금|빠져나가", r"다른\s*통장|계좌.*바꾸"), ("자동이체", "자동납부", "출금계좌", "변경")),
    ("EXP-DEPOSIT-END", (r"예금", r"끝나|끝나는|기간이\s*끝|만기"), ("만기",)),
    ("EXP-DEPOSIT-RENEW", (r"예금", r"다시\s*(넣|맡)|재가입|새\s*금리|재예치"), ("재예치",)),
    ("EXP-LOAN-EARLY", (r"빌린\s*돈|대출", r"먼저|미리|일찍", r"갚|상환"), ("대출", "중도상환")),
    ("EXP-LOAN-FEE", (r"빌린\s*돈|대출", r"먼저|미리|일찍", r"비용|수수료|해약금"), ("중도상환", "수수료")),
    ("EXP-ARREARS", (r"채무\s*조정",), ("채무조정", "연체")),
    ("EXP-REMIT", (r"외국|해외|국외", r"돈|금액", r"보내|보낼|보냈"), ("해외송금",)),
    ("EXP-REMIT-HOLD", (r"외국|해외|국외", r"멈춰|멈췄|보류|지연"), ("해외송금", "보류")),
    ("EXP-REMIT-CHECK", (r"외국|해외|국외", r"돈|송금", r"추가\s*확인|확인\s*요청"), ("해외송금", "본인확인")),
)


def candidate_search(query, docs):
    from app.knowledge import search_knowledge
    normalized = " ".join(query.casefold().split())
    for rule_id, pattern in (*SCOPE_RULES, *COVERAGE_RULES):
        match = re.search(pattern, normalized, flags=re.IGNORECASE)
        if not match:
            continue
        # A negated extension request is not itself an unsupported operation.
        # Keep this narrow: a distinct supported loan intent must be present.
        if rule_id == "COVERAGE-EXTENSION":
            tail = normalized[match.end():]
            if (re.match(r"\s*(은|는|을|를)?\s*(하지\s*않|안\s*하|말고|아니라)", tail)
                    and re.search(r"중도상환|채무조정|연체이자", tail)):
                continue
        return [], rule_id, []
    additions, rules = [], []
    for rule_id, patterns, terms in EXPANSION_RULES:
        if all(re.search(pattern, normalized) for pattern in patterns):
            for term in terms:
                if term not in normalized and term not in additions:
                    additions.append(term)
            rules.append(rule_id)
    expanded = " ".join([query, *additions])
    matches = search_knowledge(expanded, docs, limit=3)
    return [m.document.document_id for m in matches], "grounded" if matches else "score-abstention", rules


def evaluate_candidate(cases, docs, categories):
    totals = collections.defaultdict(lambda: {"cases": 0, "top1_or_abstain": 0, "top3_or_abstain": 0})
    failures, outcomes = [], []
    hits1 = hits3 = abstains = fp = positive_abstains = 0
    rr = 0.0
    positives = sum(bool(c.expected_document_ids) for c in cases)
    negatives = len(cases) - positives
    for c in cases:
        expected = set(c.expected_document_ids)
        retrieved, decision, rules = candidate_search(c.query, docs)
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
        outcomes.append(row)
        if not top1:
            failures.append(row)
    ratio = lambda a, b: round(a / b, 4) if b else None
    return {'mode': 'experimental-scope-and-expansion-v1', 'total_cases': len(cases), 'positive_cases': positives, 'no_answer_cases': negatives,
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
