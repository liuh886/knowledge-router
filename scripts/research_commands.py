"""Unified KnowledgeRouter research CLI with optional state-registered libraries."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def add_research_commands(sub):
    research = sub.add_parser('research', help='Local literature discovery, evidence and synthesis')
    commands = research.add_subparsers(dest='research_command', required=True)

    attach = commands.add_parser('attach', help='Register a persistent research library in the state registry')
    attach.add_argument('mirror_dir', type=Path, help='External verified mirror directory')
    attach.add_argument('--name', help='Human-readable library name')
    attach.add_argument('--sources', nargs='+', type=Path, help='Default sources to bind to this library')
    attach.add_argument('--backend', choices=['auto', 'sqlite', 'qmd'], default='auto')
    attach.add_argument('--collection', help='QMD collection name if applicable')

    commands.add_parser('list', help='List registered research libraries')

    mirror = commands.add_parser('mirror', help='Explicit sources -> external verified mirrors')
    mirror.add_argument('--sources', nargs='+', type=Path, required=False)
    mirror.add_argument('--mirror-dir', type=Path, required=False)
    mirror.add_argument('--library', '--lib', dest='library', help='Name or id of registered research library')
    mirror.add_argument('--limit', type=int)
    mirror.add_argument('--force', action='store_true')
    mirror.add_argument('--ocr', action='store_true')
    mirror.add_argument('--xberg')
    mirror.add_argument('--officecli')

    search = commands.add_parser('search', help='Keyword-first research discovery; optional QMD BM25')
    search.add_argument('query')
    search.add_argument('--mirror-dir', type=Path, required=False)
    search.add_argument('--library', '--lib', dest='library', help='Name or id of registered research library')
    search.add_argument('-n', '--limit', type=int, default=10)
    search.add_argument('--terms-file', type=Path)
    search.add_argument('--collection')
    search.add_argument('--backend', choices=['auto', 'sqlite', 'qmd'], default='auto')
    search.add_argument('--qmd-command-json', help='JSON argv; native executable or Node entry')

    index = commands.add_parser('index', help='Build/repair the persistent evidence index without parsing originals')
    index.add_argument('--mirror-dir', type=Path, required=False)
    index.add_argument('--library', '--lib', dest='library', help='Name or id of registered research library')
    index.add_argument('--rebuild', action='store_true')
    index.add_argument('--status', action='store_true')

    extract = commands.add_parser('extract', help='Exact physical page/Office node with source status')
    extract.add_argument('doc', help='Exact document identity or stable chunk_id returned from search')
    extract.add_argument('--mirror-dir', type=Path, required=False)
    extract.add_argument('--library', '--lib', dest='library', help='Name or id of registered research library')
    extract.add_argument('--page', type=int)
    extract.add_argument('--locator')
    extract.add_argument('--keyword')
    extract.add_argument('--max-chars', type=int, default=2000)

    expand = commands.add_parser('expand', help='Version-checked chunk context with adjacent native units')
    expand.add_argument('chunk_id')
    expand.add_argument('--mirror-dir', type=Path)
    expand.add_argument('--library', '--lib', dest='library')
    expand.add_argument('--before', type=int, default=1)
    expand.add_argument('--after', type=int, default=1)
    expand.add_argument('--max-chars', type=int, default=6000)

    synthesis = commands.add_parser('synthesize', help='Validate cards; render caller-assessed relations')
    synthesis.add_argument('--claim', required=True)
    synthesis.add_argument('--evidence-file', type=Path, required=True)
    synthesis.add_argument('--mirror-dir', type=Path, required=False)
    synthesis.add_argument('--library', '--lib', dest='library', help='Name or id of registered research library')
    synthesis.add_argument('--markdown', action='store_true')

    office = commands.add_parser('office', help='Read-only OfficeCLI inspection / review candidates')
    office_sub = office.add_subparsers(dest='office_command', required=True)
    inspect = office_sub.add_parser('inspect')
    inspect.add_argument('file', type=Path)
    inspect.add_argument('--officecli')

    verify = office_sub.add_parser('verify')
    verify.add_argument('file', type=Path)
    verify.add_argument('--mirror-dir', type=Path, required=False)
    verify.add_argument('--library', '--lib', dest='library', help='Name or id of registered research library')
    verify.add_argument('--limit', type=int, default=15)
    verify.add_argument('--officecli')

    # JSON is default; accept the explicit switch for consistency with existing KR commands.
    for command in [attach, commands.choices['list'], mirror, search, index, extract, expand, synthesis, inspect, verify]:
        command.add_argument('--json', action='store_true')


def _resolve_library_and_mirror(args) -> tuple[Path, Any | None]:
    if getattr(args, 'mirror_dir', None) is not None:
        return args.mirror_dir, None
    from registry import VaultRegistry
    registry = VaultRegistry(getattr(args, 'state_root', None))
    selector = getattr(args, 'library', None)
    config = registry.resolve_research(selector)
    return Path(config.mirror_dir), config


def run_research_command(args):
    import json

    operation = args.research_command
    if operation == 'attach':
        from registry import VaultRegistry
        registry = VaultRegistry(getattr(args, 'state_root', None))
        config = registry.attach_research(
            args.mirror_dir,
            name=args.name,
            sources=args.sources,
            default_backend=args.backend,
            collection=args.collection or '',
        )
        result = config.to_dict()
    elif operation == 'list':
        from registry import VaultRegistry
        registry = VaultRegistry(getattr(args, 'state_root', None))
        result = {'libraries': [item.to_dict() for item in registry.list_research()]}
    elif operation == 'mirror':
        from research_sources import mirror_documents
        mirror_dir, config = _resolve_library_and_mirror(args)
        sources = args.sources
        if not sources:
            if config and config.sources:
                sources = [Path(s) for s in config.sources]
            else:
                raise ValueError('Explicit --sources are required when not configured in the library')
        result = mirror_documents(sources, mirror_dir, limit=args.limit,
                                  force=args.force, officecli=args.officecli, ocr=args.ocr,
                                  xberg=args.xberg)
    elif operation == 'index':
        mirror_dir, _ = _resolve_library_and_mirror(args)
        from research_index import EvidenceCatalog, sync_index
        if args.status:
            with EvidenceCatalog(mirror_dir) as catalog:
                result = catalog.status()
        else:
            result = sync_index(mirror_dir, rebuild=args.rebuild)
    elif operation == 'search':
        from research_sources import source_bytes
        from research_tools import search_literature
        mirror_dir, config = _resolve_library_and_mirror(args)
        terms = json.loads(source_bytes(args.terms_file).decode('utf-8')) if args.terms_file else None
        command = json.loads(args.qmd_command_json) if args.qmd_command_json else None
        if command is not None and not isinstance(command, list):
            raise ValueError('QMD command must be a JSON argv array')
        collection = args.collection or (config.collection if config else None)
        backend = args.backend
        if backend == 'auto' and config and config.default_backend != 'auto':
            backend = config.default_backend
        result = search_literature(args.query, mirror_dir, limit=args.limit, terms=terms,
                                   collection=collection, qmd_command=command, backend=backend)
    elif operation == 'extract':
        mirror_dir, _ = _resolve_library_and_mirror(args)
        if args.doc.startswith('chunk_'):
            from research_retrieval import extract_chunk
            if args.page is not None or args.locator is not None or args.keyword is not None:
                raise ValueError('A chunk_id already specifies its exact locator/range')
            result = extract_chunk(mirror_dir, args.doc)
        else:
            from research_sources import extract_evidence
            result = extract_evidence(mirror_dir, args.doc, page=args.page,
                                      locator=args.locator, keyword=args.keyword,
                                      max_chars=args.max_chars)
    elif operation == 'expand':
        from evidence_expand import expand_research
        mirror_dir, _ = _resolve_library_and_mirror(args)
        result = expand_research(mirror_dir, args.chunk_id, before=args.before, after=args.after,
                                 max_chars=args.max_chars)
    elif operation == 'synthesize':
        from research_sources import source_bytes
        from research_tools import synthesize
        mirror_dir, _ = _resolve_library_and_mirror(args)
        cards = json.loads(source_bytes(args.evidence_file).decode('utf-8'))
        result = synthesize(args.claim, cards, mirror_dir)
        if args.markdown:
            print(result['markdown'])
            return 0
    elif args.office_command == 'inspect':
        from research_sources import inspect_office_doc
        result = {'nodes': inspect_office_doc(args.file, args.officecli)}
    else:
        from research_tools import verify_manuscript
        mirror_dir, _ = _resolve_library_and_mirror(args)
        result = verify_manuscript(args.file, mirror_dir, limit=args.limit, officecli=args.officecli)
    if getattr(args, 'compact', False):
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result.get('incomplete') else 0
