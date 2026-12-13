"""Inspect AI Hub validation ZIP locally; never export raw text or source IDs."""
import argparse
import collections
import json
import unicodedata
import zipfile
from pathlib import Path


def normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', str(text or '')).casefold().split())


def audit(path):
    sources, qa_ids, questions = set(), set(), collections.defaultdict(set)
    topics, tasks, blanks = collections.Counter(), collections.Counter(), collections.Counter()
    question_counts = collections.Counter()
    files = records = errors = 0
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():
            if not member.lower().endswith('.json'):
                continue
            files += 1
            try:
                payload = json.loads(archive.read(member))
                source = payload['source']['source_id']
                topic = payload['consulting']['consulting_topic']
                rows = payload['qa_data']
                rows = rows if isinstance(rows, list) else [rows]
                for row in rows:
                    i = row['input']
                    values = {**{k: i.get(k) for k in ('question', 'answer', 'follow_up_question')},
                              'output': row.get('output'), 'consulting_purpose': row.get('consulting_purpose')}
                    key = normalize(values['question'])
                    sources.add(source)
                    qa_ids.add(row['qa_id'])
                    questions[key].add(source)
                    question_counts[key] += 1
                    topics[topic] += 1
                    tasks[row['task_category']] += 1
                    for name, val in values.items():
                        blanks[name] += not bool(normalize(val))
                    records += 1
            except (ValueError, KeyError, TypeError, AttributeError):
                errors += 1
    return {'json_files': files, 'qa_records': records, 'unique_qa_ids': len(qa_ids),
            'unique_source_ids': len(sources), 'file_processing_errors': errors,
            'unique_normalized_questions': len(questions),
            'duplicate_question_excess': records - len(questions),
            'questions_shared_across_sources': sum(len(s) > 1 for s in questions.values()),
            'missing_fields': dict(blanks), 'topics': dict(topics.most_common()),
            'task_categories': dict(tasks.most_common())}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('zip_path', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = json.dumps(audit(args.zip_path), ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.write_text(result, encoding='utf-8')
    else:
        print(result)
