"""Rebuildable, engine-neutral chunk catalog with an incremental SQLite FTS projection."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
from pathlib import Path

from research_sources import (
    external_directory, library_write_lock, load_manifest, load_record, local_path, sha,
    source_bytes,
)

INDEX_VERSION = 1
CHUNK_SIZE = 1200
OVERLAP = 160
POINTER = 'evidence-index.json'


def corpus_fingerprint(manifest: dict) -> str:
    records = {record['doc_id']: record for record in manifest['documents'].values()
               if record.get('active', True)}
    return sha(json.dumps({'schema': INDEX_VERSION, 'chunk_size': CHUNK_SIZE,
                           'overlap': OVERLAP, 'records': records}, sort_keys=True).encode())


def index_digest(path: Path) -> str:
    import hashlib
    path = local_path(path)
    if not path.is_file() or path.stat().st_nlink > 1:
        raise ValueError('Index must be a regular, non-hardlinked local projection')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def searchable_text(text: str) -> str:
    # FTS unicode61 keeps CJK runs as one token. Add deterministic bigrams, not a model.
    grams = []
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        grams.extend(run[index:index + 2] for index in range(max(1, len(run) - 1)))
    return text + '\n' + ' '.join(grams)


def fts_expression(queries: list[str]) -> str:
    tokens = []
    for query in queries:
        for token in re.findall(r'[\w]+', query, re.UNICODE):
            if re.fullmatch(r'[\u3400-\u9fff]+', token) and len(token) > 1:
                tokens.extend(token[index:index + 2] for index in range(len(token) - 1))
            else:
                tokens.append(token)
    return ' OR '.join('"' + token.replace('"', '""') + '"'
                       for token in list(dict.fromkeys(tokens))[:128])


def chunks_for_artifact(artifact: dict):
    prefix = (f'# {artifact["title"]}\n\nSource: {artifact["source_path"]}\n'
              f'SHA256: {artifact["source_sha256"]}\n')
    mirror_lines = prefix.count('\n')
    for unit_index, unit in enumerate(artifact['units']):
        text = unit['text']
        unit_line_start = mirror_lines + 3
        for start in range(0, len(text), CHUNK_SIZE - OVERLAP):
            end = min(len(text), start + CHUNK_SIZE)
            excerpt = text[start:end]
            identity = [INDEX_VERSION, artifact['doc_id'], artifact['source_sha256'],
                        unit['locator'], start, end, sha(excerpt.encode())]
            chunk_id = 'chunk_' + sha(json.dumps(identity).encode())[:32]
            yield {'chunk_id': chunk_id, 'doc_id': artifact['doc_id'],
                   'source_sha256': artifact['source_sha256'], 'locator': unit['locator'],
                   'unit_index': unit_index, 'start_char': start, 'end_char': end,
                   'chunk_sha256': sha(excerpt.encode()), 'text': excerpt,
                   'mirror_line_start': unit_line_start + text[:start].count('\n'),
                   'mirror_line_end': unit_line_start + text[:end].count('\n')}
            if end == len(text):
                break
        mirror_lines += 3 + text.count('\n')


class EvidenceCatalog:
    """Read a verified catalog generation; never parse original documents during retrieval."""

    def __init__(self, mirror_dir: Path, *, require_current=True):
        self.directory = external_directory(mirror_dir)
        self.manifest = load_manifest(self.directory)
        self.records = {record['doc_id']: record for record in self.manifest['documents'].values()
                        if record.get('active', True)}
        try:
            pointer = json.loads(source_bytes(self.directory / POINTER).decode('utf-8'))
        except FileNotFoundError:
            raise ValueError('Evidence index missing; run research index --mirror-dir <directory>') from None
        if pointer.get('schema_version') != INDEX_VERSION:
            raise ValueError('Evidence index schema changed; run research index --rebuild')
        filename = pointer['file']
        if Path(filename).name != filename:
            raise ValueError('Index filename must be a direct projection child')
        self.path = self.directory / filename
        if index_digest(self.path) != pointer['sha256']:
            raise ValueError('Evidence index checksum mismatch; explicitly rebuild it')
        self.generation = pointer['corpus_fingerprint']
        if require_current and self.generation != corpus_fingerprint(self.manifest):
            raise ValueError('Evidence index is stale against the manifest; run research index')
        self.connection = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)
        self.connection.row_factory = sqlite3.Row
        metadata = dict(self.connection.execute('SELECT key,value FROM metadata'))
        if metadata.get('corpus_fingerprint') != self.generation:
            self.close()
            raise ValueError('Index generation metadata mismatch')

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self.connection.close()

    def chunk(self, chunk_id: str) -> dict:
        row = self.connection.execute('SELECT * FROM chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown or superseded chunk_id; search the current evidence index')
        return dict(row)

    def document_chunks(self, doc_id: str, *, limit=100) -> list[dict]:
        return [dict(row) for row in self.connection.execute(
            'SELECT * FROM chunks WHERE doc_id=? ORDER BY unit_index,start_char LIMIT ?',
            (doc_id, limit))]

    def lexical_candidates(self, queries: list[str], limit: int) -> tuple[list[dict], int]:
        expression = fts_expression(queries)
        if not expression:
            return [], 0
        total = self.connection.execute('SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH ?',
                                         (expression,)).fetchone()[0]
        rows = self.connection.execute(
            'SELECT chunk_id,bm25(chunks_fts) AS score FROM chunks_fts '
            'WHERE chunks_fts MATCH ? ORDER BY score LIMIT ?', (expression, limit))
        return [dict(row) for row in rows], total

    def status(self) -> dict:
        return {'index_generation': self.generation, 'indexed_documents':
                self.connection.execute('SELECT count(*) FROM documents').fetchone()[0],
                'indexed_chunks': self.connection.execute('SELECT count(*) FROM chunks').fetchone()[0],
                'originals_checked': False, 'freshness_scope': 'manifest_snapshot'}


def sync_index(mirror_dir: Path, *, rebuild=False) -> dict:
    directory = external_directory(mirror_dir)
    with library_write_lock(directory):
        return _sync_index_locked(directory, rebuild=rebuild)


def _sync_index_locked(directory: Path, *, rebuild=False) -> dict:
    """Internal publication entry; the caller must hold library_write_lock."""
    manifest = load_manifest(directory)
    fingerprint = corpus_fingerprint(manifest)
    previous = None
    fallback_reason = None
    try:
        previous = EvidenceCatalog(directory, require_current=False)
        if previous.generation == fingerprint and not rebuild:
            result = previous.status()
            previous.close()
            return {**result, 'build_mode': 'reused', 'updated_documents': 0, 'removed_documents': 0}
    except (OSError, ValueError, sqlite3.DatabaseError) as error:
        fallback_reason = str(error)
    descriptor, name = tempfile.mkstemp(prefix='evidence-build-', suffix='.sqlite', dir=directory)
    os.close(descriptor)
    candidate = Path(name)
    connection = None
    try:
        if previous and not rebuild:
            previous.close()
            shutil.copyfile(previous.path, candidate)
        elif previous:
            previous.close()
        connection = sqlite3.connect(candidate)
        connection.executescript('''
            CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE IF NOT EXISTS documents(doc_id TEXT PRIMARY KEY,record_sha TEXT,mirror_file TEXT);
            CREATE TABLE IF NOT EXISTS chunks(chunk_id TEXT PRIMARY KEY,doc_id TEXT,source_sha256 TEXT,
                locator TEXT,unit_index INTEGER,start_char INTEGER,end_char INTEGER,chunk_sha256 TEXT,
                text TEXT,mirror_line_start INTEGER,mirror_line_end INTEGER);
            CREATE INDEX IF NOT EXISTS chunks_document ON chunks(doc_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(chunk_id UNINDEXED,text);
        ''')
        old = dict(connection.execute('SELECT doc_id,record_sha FROM documents'))
        current = {record['doc_id']: record for record in manifest['documents'].values()
                   if record.get('active', True)}
        updated = removed = 0
        for doc_id in old:
            if doc_id not in current:
                connection.execute('DELETE FROM chunks_fts WHERE chunk_id IN '
                                   '(SELECT chunk_id FROM chunks WHERE doc_id=?)', (doc_id,))
                connection.execute('DELETE FROM chunks WHERE doc_id=?', (doc_id,))
                connection.execute('DELETE FROM documents WHERE doc_id=?', (doc_id,))
                removed += 1
        for doc_id, record in current.items():
            record_sha = sha(json.dumps(record, sort_keys=True).encode())
            if old.get(doc_id) == record_sha:
                continue
            artifact = load_record(directory, record)
            connection.execute('DELETE FROM chunks_fts WHERE chunk_id IN '
                               '(SELECT chunk_id FROM chunks WHERE doc_id=?)', (doc_id,))
            connection.execute('DELETE FROM chunks WHERE doc_id=?', (doc_id,))
            connection.execute('INSERT OR REPLACE INTO documents VALUES(?,?,?)',
                               (doc_id, record_sha, record['mirror_file']))
            for chunk in chunks_for_artifact(artifact):
                connection.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?,?)', tuple(chunk.values()))
                connection.execute('INSERT INTO chunks_fts VALUES(?,?)',
                                   (chunk['chunk_id'], searchable_text(chunk['text'])))
            updated += 1
        connection.execute('INSERT OR REPLACE INTO metadata VALUES(?,?)',
                           ('corpus_fingerprint', fingerprint))
        connection.commit()
        connection.close()
        connection = None
        # Guard activation against a simultaneous mirror update; no source re-parsing here.
        if corpus_fingerprint(load_manifest(directory)) != fingerprint:
            raise RuntimeError('Research manifest changed during index build; retry')
        target = directory / f'evidence-index.{fingerprint[:16]}.{uuid.uuid4().hex[:8]}.sqlite'
        os.replace(candidate, target)
        pointer = {'schema_version': INDEX_VERSION, 'file': target.name,
                   'sha256': index_digest(target), 'corpus_fingerprint': fingerprint}
        with tempfile.NamedTemporaryFile(dir=directory, delete=False, suffix='.json.tmp') as temporary:
            temporary.write(json.dumps(pointer).encode())
            pointer_path = Path(temporary.name)
        os.replace(pointer_path, directory / POINTER)
        with EvidenceCatalog(directory) as activated:
            return {**activated.status(), 'build_mode': 'incremental' if old and not rebuild else 'full',
                    'updated_documents': updated, 'removed_documents': removed,
                    'fallback_reason': fallback_reason}
    finally:
        if connection:
            connection.close()
        candidate.unlink(missing_ok=True)
