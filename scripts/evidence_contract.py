"""Backend-neutral evidence identity and native locations; no storage or semantic judgements."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re

SOURCE_STATES = {'current', 'changed', 'missing', 'unreadable', 'unverified'}
RELATIONS = {'DIRECT_SUPPORT', 'INDIRECT_SUPPORT', 'CONTRADICTORY_EVIDENCE',
             'COMPETING_EXPLANATION', 'EVIDENCE_GAP'}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def source_identity(path: str | Path) -> str:
    """Path identity shared across adapters; never a DOI, inode or business-object identity."""
    if not isinstance(path, (str, Path)):
        raise ValueError('Evidence source path must be a local path string')
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Evidence source path must be absolute without traversal')
    return 'src_' + digest(os.path.normcase(os.path.abspath(path)))[:32]


@dataclass(frozen=True, slots=True)
class SourceRef:
    path: str
    sha256: str

    def __post_init__(self):
        source_identity(self.path)
        if not isinstance(self.sha256, str) or not re.fullmatch(r'[a-f0-9]{64}', self.sha256):
            raise ValueError('Evidence requires a complete source SHA256')

    def to_dict(self):
        return {'id': source_identity(self.path), 'path': self.path, 'sha256': self.sha256,
                'identity_kind': 'local_path'}


@dataclass(frozen=True, slots=True)
class NativeLocator:
    kind: str
    value: str
    line_start: int
    line_end: int
    line_scope: str = 'source'
    start_char: int | None = None
    end_char: int | None = None
    physical_page: int | None = None

    def __post_init__(self):
        if not isinstance(self.kind, str) or self.kind not in {'source_lines', 'pdf_page', 'office_dom', 'image', 'section'}:
            raise ValueError('Unknown native locator kind')
        if not isinstance(self.value, str) or not self.value or self.line_scope not in {'source', 'extracted_unit'}:
            raise ValueError('Native locator needs its value and explicit line scope')
        if (type(self.line_start) is not int or type(self.line_end) is not int
                or self.line_start < 1 or self.line_end < self.line_start):
            raise ValueError('Invalid evidence line range')
        if self.kind == 'source_lines' and self.line_scope != 'source':
            raise ValueError('Source lines cannot be extracted-unit lines')
        if self.kind != 'source_lines' and self.line_scope != 'extracted_unit':
            raise ValueError('PDF/Office/converted lines are not original source lines')
        if (self.start_char is None) != (self.end_char is None):
            raise ValueError('Character range needs both bounds')
        if self.start_char is not None and (type(self.start_char) is not int
                or type(self.end_char) is not int or self.start_char < 0
                or self.end_char < self.start_char):
            raise ValueError('Invalid evidence character range')
        if self.kind == 'pdf_page' and (type(self.physical_page) is not int or self.physical_page < 1):
            raise ValueError('PDF locations require a verified positive physical page')
        if self.kind != 'pdf_page' and self.physical_page is not None:
            raise ValueError('Physical PDF pages cannot locate another format')


@dataclass(frozen=True, slots=True)
class EvidenceEnvelope:
    source: SourceRef
    locator: NativeLocator
    text: str
    source_status: str
    origins: tuple[dict, ...]
    parser: str
    projection_version: str | None = None
    generation: str | None = None
    extraction_complete: bool | None = None
    extraction_kind: str = 'extracted_text'
    quote_truncated: bool | None = None
    checked_at: str | None = None

    def __post_init__(self):
        if not isinstance(self.text, str):
            raise ValueError('Evidence quote must be a string')
        if not isinstance(self.source_status, str) or self.source_status not in SOURCE_STATES:
            raise ValueError('Unknown source verification state')
        if not self.origins or any(not isinstance(origin, dict)
                                   or not isinstance(origin.get('kind'), str)
                                   or origin.get('kind') not in {'vault', 'repository', 'research'}
                                   for origin in self.origins):
            raise ValueError('Evidence requires explicit adapter origins')
        if self.extraction_complete is not None and type(self.extraction_complete) is not bool:
            raise ValueError('Extraction completeness must be boolean or unknown')
        if self.checked_at is not None:
            value = datetime.fromisoformat(self.checked_at)
            if value.utcoffset() is None or self.source_status == 'unverified':
                raise ValueError('A check timestamp needs timezone and a performed source check')

    def to_dict(self):
        source = self.source.to_dict()
        locator = asdict(self.locator)
        identity = {'source_id': source['id'], 'version': source['sha256'],
                    'locator': locator, 'quote_sha256': digest(self.text)}
        return {'schema_version': 1,
                'evidence_id': 'ev_' + digest(json.dumps(identity, sort_keys=True))[:32],
                'source': source, 'locator': locator,
                'quote': {'text': self.text, 'sha256': digest(self.text),
                          'truncated': self.quote_truncated},
                'projection': {'parser': self.parser, 'version': self.projection_version,
                               'generation': self.generation, 'complete': self.extraction_complete,
                               'coverage': 'reported_text_units', 'extraction_kind': self.extraction_kind},
                'verification': {'source_status': self.source_status, 'checked_at': self.checked_at,
                                 'freshness_scope': 'returned_source'},
                'assessment': {'status': 'unassessed', 'relation': None, 'reason': None},
                'origins': [dict(origin) for origin in self.origins]}


def text_evidence(hit: dict, root: Path, *, kind='vault', collection_id=None,
                  native_id=None, project_id=None) -> dict:
    path = root / hit['path']
    origin = {'kind': kind, 'collection_id': collection_id, 'native_path': hit['path']}
    if native_id is not None:
        origin['native_id'] = native_id
    if project_id is not None:
        origin['project_id'] = project_id
    return EvidenceEnvelope(
        source=SourceRef(str(path), hit.get('source_sha256') or hit['content_hash']),
        locator=NativeLocator('source_lines', 'source', hit['line_start'], hit['line_end']),
        text=hit['excerpt'], source_status=hit.get('source_status', 'unverified'),
        origins=(origin,), parser='utf8', projection_version='utf8-lines/v1',
        generation=hit.get('index_generation') or hit.get('revision'), extraction_complete=True,
        quote_truncated=hit.get('excerpt_truncated'),
    ).to_dict()


def caller_assessment(evidence: dict, relation: str | None, reason: str | None) -> dict:
    """Label caller judgement without promoting it to program-verified semantic support."""
    if relation is None or relation == 'UNASSESSED':
        return {**evidence, 'assessment': {'status': 'unassessed', 'relation': None, 'reason': None}}
    if relation not in RELATIONS or not isinstance(reason, str) or not reason.strip():
        raise ValueError('A caller assessment needs a known relation and explicit reason')
    return {**evidence, 'assessment': {'status': 'caller_assessed', 'relation': relation, 'reason': reason}}
