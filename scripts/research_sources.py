"""Local research source adapters and content-verified external projections.

Absorbs literature_mirror / evidence_extract / Office DOM inspection. No Vault writes.
"""
from __future__ import annotations

import hashlib
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from contextlib import contextmanager

from secure_io import is_reparse, secure_read_source_bytes

VERSION = 1
SUPPORTED = {'.pdf', '.docx', '.pptx', '.xlsx', '.html', '.htm', '.md', '.txt', '.png', '.jpg', '.jpeg'}
MAX_BYTES = 50 * 1024 * 1024


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def local_path(value: str | Path, *, exists: bool = True) -> Path:
    raw = str(value)
    if re.match(r'^[a-zA-Z][\w+.-]*://', raw) or raw.startswith(('\\\\', '//')):
        raise ValueError('Research accepts local paths only, not URLs/UNC')
    path = Path(value).expanduser()
    if not path.is_absolute() or '..' in path.parts or ':' in raw[2:]:
        raise ValueError('Use an explicit absolute local path without traversal/ADS')
    for part in reversed([path, *path.parents]):
        try:
            info = os.lstat(part)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or is_reparse(info):
            raise ValueError(f'Linked/reparse research paths are refused: {part}')
    return path.resolve(strict=exists)


def source_bytes(path: Path) -> bytes:
    path = local_path(path)
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Expected a regular source file at most 50 MiB')
    return secure_read_source_bytes(path.parent, path.name)


def external_directory(value: str | Path, *, create: bool = False) -> Path:
    path = local_path(value, exists=False)
    from registry import default_state_root
    state_root = default_state_root()
    if path == state_root or state_root in path.parents:
        raise ValueError('Research projections must remain outside Router control state')
    registry_path = state_root / 'registry.json'
    if registry_path.exists():
        registered = json.loads(source_bytes(registry_path).decode('utf-8'))
        for vault in registered.get('vaults', []):
            vault_root = Path(vault['root']).resolve()
            if path == vault_root or vault_root in path.parents:
                raise ValueError('Research projections must remain outside registered Vaults')
    for parent in [path, *path.parents]:
        if (parent / '.obsidian').exists():
            raise ValueError('Research projections must remain outside Obsidian Vaults')
    if create and not path.exists():
        if not path.parent.is_dir():
            raise ValueError('Output parent must already exist')
        path.mkdir()
    if not path.is_dir():
        raise ValueError('Research projection directory does not exist')
    return path


def run_command(command: list[str], *, timeout: int = 90) -> str:
    # Never let a CLI consume the hosting MCP/agent stdin. Never interpret shell text.
    if Path(command[0]).suffix.lower() in {'.cmd', '.bat', '.ps1'}:
        raise ValueError('Configure a native executable/Node entry, not a shell wrapper')
    environment = os.environ.copy()
    environment['OFFICECLI_NO_AUTO_RESIDENT'] = '1'
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, encoding='utf-8', errors='strict', timeout=timeout,
                                env=environment, shell=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'{Path(command[0]).name} timed out after {timeout}s') from None
    if result.returncode:
        raise RuntimeError(f'{Path(command[0]).name} failed ({result.returncode}): '
                           f'{result.stderr[:1500]} {result.stdout[:1000]}')
    return result.stdout


def inspect_office_doc(path: Path, officecli: str | None = None) -> list[dict]:
    path = local_path(path)
    selector = {'.docx': 'paragraph', '.pptx': 'shape', '.xlsx': 'cell'}.get(path.suffix.lower())
    if not selector:
        raise ValueError('Office inspection requires DOCX/PPTX/XLSX')
    before = sha(source_bytes(path))
    executable = officecli or shutil.which('officecli')
    if not executable:
        raise RuntimeError('OfficeCLI is unavailable; configure --officecli')
    payload = json.loads(run_command([executable, 'query', str(path), selector, '--json']))
    if payload.get('success') is False:
        raise RuntimeError(f'OfficeCLI rejected inspection: {payload.get("error")}')
    data = payload.get('data', payload)
    nodes = data.get('results', data.get('Results', [])) if isinstance(data, dict) else data
    if not isinstance(nodes, list):
        raise ValueError('Unexpected OfficeCLI JSON results shape')
    if sha(source_bytes(path)) != before:
        raise RuntimeError('Office source changed during inspection')
    return [{'path': node['path'], 'type': node.get('type', selector),
             'style': node.get('format', {}).get('style'), 'text': node.get('text', '')}
            for node in nodes if node.get('path') and node.get('text')]


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.ignored = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.ignored += 1

    def handle_endtag(self, tag):
        if tag in {'script', 'style'}:
            self.ignored = max(0, self.ignored - 1)

    def handle_data(self, data):
        if not self.ignored and data.strip():
            self.text.append(data.strip())


def _ocr_image(path: Path, xberg: str | None) -> str:
    executable = xberg or shutil.which('xberg')
    if not executable:
        raise RuntimeError('OCR needs a local Xberg executable and Tesseract language data')
    # Xberg's language flag rejects combined Tesseract codes; its config supports them.
    ocr_config = base64.b64encode(json.dumps({'ocr': {'backend': 'tesseract',
                                                     'language': 'eng+chi_sim'}}).encode()).decode()
    payload = json.loads(run_command([executable, 'extract', str(path), '--no-config-discovery',
                                      '--format', 'json', '--ocr', 'true', '--force-ocr', 'true',
                                      '--config-json-base64', ocr_config,
                                      '--log-level', 'error']))
    return payload.get('result', payload)['content']


def parse_document(path: Path, *, officecli=None, ocr=False, xberg=None) -> dict:
    raw = source_bytes(path)
    ext = path.suffix.lower()
    units = []
    parser = 'utf8'
    warnings = []
    title = path.stem
    if ext == '.pdf':
        try:
            import pymupdf
        except ImportError:
            raise RuntimeError('Physical PDF pages require optional PyMuPDF; install locally') from None
        parser = 'pymupdf'
        with pymupdf.open(stream=raw, filetype='pdf') as doc:
            title = doc.metadata.get('title') or title
            for index, page in enumerate(doc):
                text = page.get_text('text')
                kind = 'extracted_text'
                if not text.strip():
                    if ocr:
                        with tempfile.TemporaryDirectory(prefix='kr-research-ocr-') as temporary:
                            image = Path(temporary) / 'page.png'
                            page.get_pixmap(dpi=200).save(image)
                            text = _ocr_image(image, xberg)
                        kind = 'ocr_transcription'
                    else:
                        warnings.append(f'Physical page {index + 1}: no text; needs OCR/visual review')
                units.append({'locator': f'pdf:page:{index + 1}', 'kind': 'pdf_page',
                              'physical_page': index + 1, 'printed_page': None,
                              'pdf_page_label': page.get_label() or None,
                              'text': text, 'extraction_kind': kind})
    elif ext in {'.docx', '.pptx', '.xlsx'}:
        parser = 'officecli'
        for node in inspect_office_doc(path, officecli):
            units.append({'locator': node['path'], 'kind': 'office_dom', 'physical_page': None,
                          'printed_page': None, 'text': node['text'],
                          'extraction_kind': 'extracted_text'})
    elif ext in {'.png', '.jpg', '.jpeg'}:
        if not ocr:
            raise ValueError('Image source requires explicit --ocr and local Xberg')
        parser = 'xberg-tesseract'
        units.append({'locator': 'image:1', 'kind': 'image', 'physical_page': None,
                      'printed_page': None, 'text': _ocr_image(path, xberg),
                      'extraction_kind': 'ocr_transcription'})
    elif ext in {'.md', '.txt', '.html', '.htm'}:
        text = raw.decode('utf-8-sig')
        if ext in {'.html', '.htm'}:
            extractor = _HTMLText()
            extractor.feed(text)
            text = '\n'.join(extractor.text)
            parser = 'html.parser'
        units.append({'locator': 'text:1', 'kind': 'source_lines' if parser == 'utf8' else 'section',
                      'physical_page': None, 'printed_page': None, 'text': text,
                      'extraction_kind': 'extracted_text'})
    else:
        raise ValueError(f'Unsupported research source: {ext}')
    return {'title': title, 'year': None, 'category': 'unknown', 'parser': parser,
            'units': units, 'warnings': warnings}


def load_manifest(directory: Path) -> dict:
    manifest = json.loads(source_bytes(directory / 'manifest.json').decode('utf-8'))
    if manifest.get('schema_version') != VERSION or not isinstance(manifest.get('documents'), dict):
        raise ValueError('Unsupported/corrupt research manifest; do not silently reset it')
    return manifest


def load_record(directory: Path, record: dict) -> dict:
    for key in ('artifact_file', 'mirror_file'):
        name = record[key]
        if Path(name).name != name or name in {'.', '..'}:
            raise ValueError('Research artifact must be a direct projection child')
        data = source_bytes(directory / name)
        if sha(data) != record[key + '_sha256']:
            raise ValueError(f'Research artifact checksum mismatch: {name}')
    return json.loads(source_bytes(directory / record['artifact_file']).decode('utf-8'))


def source_status(record: dict) -> str:
    try:
        return 'current' if sha(source_bytes(Path(record['source_path']))) == record['source_sha256'] else 'changed'
    except FileNotFoundError:
        return 'missing'


@contextmanager
def library_write_lock(directory: Path, *, timeout=120):
    """Serialize a library's complete read/modify/publish cycle across processes."""
    from registry import FileLock
    from secure_io import SecureParent
    directory = external_directory(directory)
    with SecureParent(directory, '.research.lock', allow_hidden=True) as parent:
        with FileLock(directory / '.research.lock', timeout=timeout, pinned_parent=parent):
            yield


def mirror_documents(sources: list[Path], mirror_dir: Path, *, limit=None, force=False,
                     officecli=None, ocr=False, xberg=None) -> dict:
    if limit is not None and limit < 1:
        raise ValueError('limit must be positive')
    explicit = [local_path(source) for source in sources]
    if not explicit:
        raise ValueError('Explicit --sources are required')
    target = local_path(mirror_dir, exists=False)
    for source in explicit:
        if source.is_dir() and source in {Path.home().resolve(), Path(source.anchor)}:
            raise ValueError('Do not index a home directory or entire drive')
        if source == target or source in target.parents or target in source.parents:
            raise ValueError('Projection and source trees must be separate')
    directory = external_directory(target, create=True)
    with library_write_lock(directory):
        return _mirror_documents_locked(explicit, directory, limit=limit, force=force,
                                        officecli=officecli, ocr=ocr, xberg=xberg)


def _mirror_documents_locked(explicit, directory, *, limit, force, officecli, ocr, xberg):
    """Caller holds the library lock through manifest and index activation."""
    files = set()
    exclusions = []
    for source in explicit:
        if source.is_file():
            if source.suffix.lower() not in SUPPORTED:
                raise ValueError(f'Unsupported source: {source}')
            files.add(source)
        else:
            for base, dirs, names in os.walk(source, followlinks=False):
                for name in list(dirs):
                    child = Path(base) / name
                    if name.startswith('.'):
                        dirs.remove(name)
                        exclusions.append(str(child))
                        continue
                    try:
                        info = os.lstat(child)
                    except FileNotFoundError:
                        dirs.remove(name)
                        continue
                    if stat.S_ISLNK(info.st_mode) or is_reparse(info):
                        dirs.remove(name)
                        exclusions.append(str(child))
                for name in names:
                    child = Path(base) / name
                    if child.suffix.lower() in SUPPORTED:
                        files.add(child)
                if len(files) > 10000:
                    raise ValueError('Too many candidates; narrow --sources')
    ordered = sorted(files, key=lambda path: str(path).casefold())
    selected = ordered[:limit] if limit else ordered
    manifest_path = directory / 'manifest.json'
    manifest = load_manifest(directory) if manifest_path.exists() else {'schema_version': VERSION, 'documents': {}}
    records = manifest['documents']
    recipe = sha(json.dumps({'version': VERSION, 'ocr': ocr, 'officecli': officecli,
                             'xberg': xberg}, sort_keys=True).encode())
    processed = skipped = 0
    errors = []
    partial_extractions = []
    for path in selected:
        key = str(path)
        try:
            path = local_path(path)
            key = str(path)
            before = source_bytes(path)
            fingerprint = sha(before)
            existing = records.get(key)
            if (existing and not force and existing.get('active', True)
                    and existing['source_sha256'] == fingerprint and existing.get('recipe') == recipe):
                cached = load_record(directory, existing)
                if cached['warnings']:
                    partial_extractions.append({'source_path': key, 'warnings': cached['warnings']})
                skipped += 1
                continue
            parsed = parse_document(path, officecli=officecli, ocr=ocr, xberg=xberg)
            if parsed['warnings']:
                partial_extractions.append({'source_path': key, 'warnings': parsed['warnings']})
            if source_bytes(path) != before:
                raise RuntimeError('Source changed while parsing; projection was not activated')
            doc_id = 'doc_' + sha(os.path.normcase(key).encode())[:20]
            parsed.update({'doc_id': doc_id, 'source_path': key, 'source_sha256': fingerprint,
                           'recipe': recipe})
            artifact = json.dumps(parsed, ensure_ascii=False, indent=2).encode('utf-8')
            stem = f'{doc_id}-{fingerprint[:12]}-{sha(artifact)[:12]}'
            markdown = f'# {parsed["title"]}\n\nSource: {key}\nSHA256: {fingerprint}\n'
            for unit in parsed['units']:
                markdown += '\n<!-- LOCATOR: ' + unit['locator'] + ' -->\n' + unit['text'] + '\n'
            rendered = markdown.encode('utf-8')
            # Artifacts are immutable and content addressed; the manifest selects active versions.
            for name, payload in [(stem + '.json', artifact), (stem + '.md', rendered)]:
                destination = directory / name
                if destination.exists():
                    if source_bytes(destination) != payload:
                        raise ValueError('Immutable artifact collision')
                else:
                    with destination.open('xb') as output:
                        output.write(payload)
            records[key] = {'doc_id': doc_id, 'source_path': key, 'source_sha256': fingerprint,
                            'recipe': recipe, 'artifact_file': stem + '.json',
                            'artifact_file_sha256': sha(artifact), 'mirror_file': stem + '.md',
                            'mirror_file_sha256': sha(rendered), 'active': True}
            processed += 1
        except (OSError, ValueError, RuntimeError) as error:
            errors.append({'source_path': key, 'error': str(error)})
    for record in records.values():
        if not Path(record['source_path']).exists():
            record['active'] = False
    manifest['updated_at'] = datetime.now(UTC).isoformat()
    payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False, suffix='.tmp') as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, manifest_path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    from research_index import _sync_index_locked
    try:
        index_result = _sync_index_locked(directory)
    except (OSError, RuntimeError, ValueError) as error:
        errors.append({'index': 'evidence-index', 'error': str(error)})
        index_result = {'status': 'not_activated'}
    return {'mirror_dir': str(directory), 'processed': processed, 'unchanged': skipped,
            'evidence_index': index_result,
            'candidate_count': len(ordered), 'omitted_by_limit': len(ordered) - len(selected),
            'excluded_directories': exclusions, 'errors': errors, 'partial_extractions': partial_extractions,
            'incomplete': bool(errors or partial_extractions or len(ordered) > len(selected)),
            'active_documents': sum(record.get('active', True) for record in records.values())}


def locate_record(directory: Path, identifier: str) -> dict:
    candidates = [record for record in load_manifest(directory)['documents'].values()
                  if identifier in {record['doc_id'], record['source_path'],
                                    Path(record['source_path']).name, record['mirror_file']}]
    if len(candidates) != 1:
        raise ValueError(f'Document identity is missing or ambiguous ({len(candidates)} matches); use exact doc_id')
    return candidates[0]


def extract_evidence(mirror_dir: Path, identifier: str, *, page=None, keyword=None,
                     locator=None, max_chars=2000) -> dict:
    if page is not None and page < 1:
        raise ValueError('Physical page must be positive')
    if not 1 <= max_chars <= 10000:
        raise ValueError('max_chars must be 1..10000')
    directory = external_directory(mirror_dir)
    record = locate_record(directory, identifier)
    artifact = load_record(directory, record)
    units = artifact['units']
    if page is not None:
        units = [unit for unit in units if unit['physical_page'] == page]
    if locator is not None:
        units = [unit for unit in units if unit['locator'] == locator]
    if keyword:
        units = [unit for unit in units if keyword.casefold() in unit['text'].casefold()]
    if not units:
        raise ValueError('Requested page/locator/keyword was not found; no fallback page selected')
    unit = units[0]
    text = unit['text']
    position = text.casefold().find(keyword.casefold()) if keyword else 0
    boundary = text.rfind('\n\n', 0, position)
    start = boundary + 2 if boundary >= 0 else 0
    if position - start >= max_chars:
        start = max(0, position - max_chars // 3)
    state = source_status(record)
    return evidence_card(record, artifact, unit, start, min(len(text), start + max_chars), state,
                         library_root=directory)


def evidence_card(record: dict, artifact: dict, unit: dict, start: int, end: int, state: str,
                  *, library_root: Path | None = None) -> dict:
    """Canonical research evidence shape, independent of candidate retrieval engines."""
    text = unit['text']
    quote = text[start:end]
    result = {'doc_id': record['doc_id'], 'title': artifact['title'], 'year': artifact['year'],
            'category': artifact['category'], 'parser': artifact['parser'],
            'source_path': record['source_path'], 'source_sha256': record['source_sha256'],
            'source_status': state, 'stale': state != 'current', 'locator': unit['locator'],
            'locator_kind': unit['kind'], 'physical_page': unit['physical_page'],
            'printed_page': unit['printed_page'], 'extraction_kind': unit['extraction_kind'],
            'verbatim_quote': quote, 'context_window': text[max(0, start - 500):end + 500],
            'quote_truncated': start > 0 or end < len(text),
            'line_start': text[:start].count('\n') + 1,
            'line_end': text[:start].count('\n') + max(1, len(quote.splitlines())),
            'line_scope': 'source' if unit['kind'] == 'source_lines' else 'extracted_unit',
            'referenced_figures': sorted(set(re.findall(r'(?:Figure|Table|Box|Exhibit|Chart)\s+\w[\w.-]*', text, re.I))),
            'provenance_status': 'SOURCE_BYTES_CURRENT' if state == 'current' else state.upper(),
            'relation': None, 'warnings': artifact['warnings'], 'start_char': start, 'end_char': end}
    from evidence_contract import EvidenceEnvelope, NativeLocator, SourceRef
    origin = {'kind': 'research', 'doc_id': record['doc_id'], 'collection_id':
              sha(str(library_root).encode())[:16] if library_root is not None else None}
    result['evidence'] = EvidenceEnvelope(
        source=SourceRef(record['source_path'], record['source_sha256']),
        locator=NativeLocator(unit['kind'], 'source' if unit['kind'] == 'source_lines' else unit['locator'],
            result['line_start'], result['line_end'], result['line_scope'], start, end, unit['physical_page']),
        text=quote, source_status=state, origins=(origin,), parser=artifact['parser'],
        projection_version=record.get('artifact_file_sha256'),
        extraction_complete=not bool(artifact['warnings']), extraction_kind=unit['extraction_kind'],
        quote_truncated=result['quote_truncated'],
    ).to_dict()
    return result
