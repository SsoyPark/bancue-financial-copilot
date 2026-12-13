"""Run the existing Bancue retrieval evaluator on a separate challenge set."""
import argparse
import collections
import json
from pathlib import Path

from app.evaluation import compare_retrieval, load_retrieval_cases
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
    encoded = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding='utf-8')
    print(encoded)


if __name__ == '__main__':
    main()
