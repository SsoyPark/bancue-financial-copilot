import json
from pathlib import Path

from app.evaluation import compare_retrieval, load_retrieval_cases
from app.knowledge import load_knowledge_directory

ROOT = Path(__file__).resolve().parents[1]


def test_challenge_dataset_integrity_and_evaluator():
    directory = ROOT / 'data/evaluation'
    raw = json.loads((directory / 'retrieval_challenge_cases.json').read_text(encoding='utf-8'))['cases']
    challenge = load_retrieval_cases(directory / 'retrieval_challenge_cases.json')
    regression = load_retrieval_cases(directory / 'retrieval_cases.json')
    docs = load_knowledge_directory(ROOT / 'data/knowledge').documents
    eligible = {d.document_id for d in docs if d.status.lower() == 'valid' and d.review_status.lower() == 'verified'}
    assert len(challenge) == 45
    assert len({c.case_id for c in challenge}) == len(challenge)
    assert len({c.query.strip() for c in challenge}) == len(challenge)
    assert not ({c.case_id for c in challenge} & {c.case_id for c in regression})
    assert not ({c.query.strip() for c in challenge} & {c.query.strip() for c in regression})
    assert all(c.query.strip() and set(c.expected_document_ids) <= eligible for c in challenge)
    assert sum(not c.expected_document_ids for c in challenge) == 15
    assert len({row['category'] for row in raw}) == 5
    comparison = compare_retrieval(challenge, docs)
    for report in (comparison.baseline, comparison.improved):
        assert report.total_cases == len(challenge)
        assert report.passed_cases + report.failed_cases == len(challenge)
        assert 0 <= report.overall_accuracy <= 1
    # Do not require 100%: failures are the purpose of this challenge set.
