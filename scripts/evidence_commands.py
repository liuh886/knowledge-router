"""Shared read-only query/expansion CLI, retaining legacy command shapes."""
from __future__ import annotations

from pathlib import Path


def add_evidence_commands(sub):
    query = sub.add_parser('query', help='Query explicitly selected sources using the shared evidence contract')
    query.add_argument('text')
    query.add_argument('--vault')
    query.add_argument('--context')
    query.add_argument('--forest', action='store_true')
    query.add_argument('--tree')
    query.add_argument('--library', '--lib', action='append', default=[], dest='libraries')
    query.add_argument('--projects', action='store_true')
    query.add_argument('--project')
    query.add_argument('--limit', type=int, default=10)
    query.add_argument('--budget-tokens', type=int)
    query.add_argument('--json', action='store_true')
    evidence = sub.add_parser('evidence', help='Reopen bounded native context from a version-bound reference')
    commands = evidence.add_subparsers(dest='evidence_command', required=True)
    expand = commands.add_parser('expand')
    expand.add_argument('--record-file', type=Path, required=True)
    expand.add_argument('--evidence-id')
    expand.add_argument('--origin-index', type=int, default=0)
    expand.add_argument('--before', type=int, default=1)
    expand.add_argument('--after', type=int, default=1)
    expand.add_argument('--max-chars', type=int, default=6000)
    expand.add_argument('--json', action='store_true')


def select_record(payload, evidence_id=None):
    if isinstance(payload, dict) and 'evidence_id' in payload:
        records = [payload]
    else:
        if isinstance(payload, dict):
            payload = payload.get('results', payload.get('evidence', payload))
        if isinstance(payload, dict) and 'evidence_id' in payload:
            records = [payload]
        elif isinstance(payload, list):
            records = [item.get('evidence', item) for item in payload if isinstance(item, dict)]
        else:
            raise ValueError('Supply a shared evidence record or query/search JSON')
    if evidence_id:
        records = [record for record in records if record.get('evidence_id') == evidence_id]
    if len(records) != 1 or 'evidence_id' not in records[0]:
        raise ValueError('Evidence reference is missing or ambiguous; select --evidence-id')
    return records[0]


def run_evidence_command(args, registry):
    import json

    if args.command == 'query':
        from query_service import query_evidence

        result = query_evidence(registry, args.text, vault=args.vault, context=args.context,
            forest=args.forest, tree=args.tree,
            libraries=args.libraries, projects=args.projects, project=args.project,
            limit=args.limit, budget_tokens=args.budget_tokens)
    else:
        from evidence_expand import expand_record
        from secure_io import secure_read_bytes

        path = args.record_file.expanduser().absolute()
        payload = json.loads(secure_read_bytes(path.parent, path.name).decode('utf-8-sig'))
        record = select_record(payload, args.evidence_id)
        result = expand_record(registry, record, origin_index=args.origin_index, before=args.before,
                               after=args.after, max_chars=args.max_chars)
    if getattr(args, 'compact', False):
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result.get('incomplete') else 0
