"""Typed local dependency discovery, byte identities and retained relocation.

Only declared inputs belong to this closure. Arbitrary Python, native plug-ins,
network reads and environment variables are not inferred from a file manifest.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
from urllib.parse import quote, unquote, urlparse

from .store import atomic_json, digest

PATH_KEYS = frozenset({'path', 'source_path', 'original_path', 'import_record',
                       'texture_path', 'mesh_path', 'filename', 'hdr_path',
                       'manifest','alignment_path','recipe_path','preview','input_manifest'})
PATH_COLLECTIONS = frozenset({'textures', 'input_files', 'dependencies'})
OPTIONAL_PROVENANCE_KEYS = frozenset({'working_path', 'source_file', 'original_source_file'})
# These are declared reference pairs, not a suffix-based inference. JSON
# dependencies may change bytes when their own paths are relocated.
PATH_HASH_FIELDS = {'path': 'sha256', 'alignment_path': 'alignment_sha256'}


def file_sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _native_implementation_files(module):
    """Identify selected native payloads without loading a second backend.

    Bytes are read again for each basis. A verified load receipt does not make
    a later file replacement invisible to an accepted workflow receipt.
    """
    from .runtime_paths import active_drjit_core_path, native_core_identity
    files = []
    native_root=Path(os.environ.get('IMAGINERY_ROOT',module.parents[1]))
    for profile, stem, shader in (
        ('deformation','deform','deform.hlsl'),
        ('raster','raster','raster.hlsl'),
        ('queue','transport','transport_queue.hlsl'),
    ):
        for relative,path in (
            (f'native/{profile}/worker.cpp',module/f'gpu_{stem}_native.cpp'),
            (f'native/{profile}/{shader}',module/'shaders'/shader),
            (f'native/{profile}/worker.exe',native_root/f'runtime/bin/imaginery-gpu-{stem}.exe'),
            (f'native/{profile}/build.json',native_root/f'runtime/bin/imaginery-gpu-{stem}.json'),
        ):
            if path.is_file():files.append((relative,path))
    identity = native_core_identity()
    if identity is not None:
        core = active_drjit_core_path()
        if core is None:
            raise RuntimeError('Verified native core identity has no active library path')
        files.append(('native/drjit/DRJIT_WINDOWS.json', Path(core).parent / 'DRJIT_WINDOWS.json'))
        for item in sorted(identity['dlls'], key=lambda value: value['name']):
            files.append(('native/drjit/' + item['name'], Path(item['path'])))
    if platform.machine().lower() in {'x86_64', 'amd64'}:
        name = ('_r2_filter_windows.dll' if os.name == 'nt' else
                '_r2_filter_linux.so' if platform.system() == 'Linux' else None)
        if name:
            library = module / name
            for path in (library, library.with_suffix('.json'), module / 'r2_filter_native.cpp'):
                if path.is_file():
                    files.append(('native/r2/' + path.name, path))
    for component in ('null_surface_transport', 'exr_threadpool'):
        native_directory = module / 'native' / component
        if native_directory.is_dir():
            for path in sorted(native_directory.rglob('*')):
                if path.is_file() and path.suffix in {'.cpp', '.json', '.patch', '.txt', '.so', '.dll'}:
                    files.append(('native/' + component + '/' + path.relative_to(native_directory).as_posix(), path))
    return files


def implementation_hash():
    module = Path(__file__).resolve().parent
    files = [(p.name, p) for p in sorted(module.glob('*.py'))]
    files.extend((p.name, p) for p in sorted(module.glob('*.cjs')))
    worker = module.parents[1] / 'vendor/ink/worker.cjs'
    if worker.is_file():
        files.append(('worker.cjs', worker))
    files.extend(_native_implementation_files(module))
    return digest([(name, file_sha256(path)) for name, path in files])


def _resolve(value, root):
    if not isinstance(value, str) or not value or value.startswith('data:'):
        return None
    if value.startswith(('http://', 'https://')):
        raise ValueError('A consumed dependency must be materialized locally: ' + value)
    p = Path(value)
    return (p if p.is_absolute() else root / p).resolve()


def _local_uri(uri, directory):
    parsed = urlparse(uri)
    if parsed.scheme or parsed.netloc:
        raise ValueError('Nonlocal model dependency: ' + uri)
    return (directory / unquote(uri)).resolve()


def _wavefront_dependency_tokens(line):
    """Return token indices containing filenames, keeping map options intact."""
    try:
        # Plain ASCII has the same tokens under split and POSIX shlex when it
        # contains no quoting, escaping, comments or extra split whitespace.
        # Keep ambiguous input on shlex, including its original syntax errors.
        # U+001C..U+001F, like VT/FF, are split whitespace but not shlex whitespace.
        plain = line.isascii() and not any(char in line for char in "'\"\\#\v\f\x1c\x1d\x1e\x1f")
        words = line.split() if plain else shlex.split(line, comments=True)
    except ValueError as exc:
        raise ValueError('Invalid OBJ/MTL dependency line: ' + line) from exc
    if not words:
        return words, []
    tag = words[0].lower()
    if tag == 'mtllib':
        return words, list(range(1, len(words)))
    if not (tag.startswith('map_') or tag in {'bump', 'norm', 'disp', 'decal', 'refl'}):
        return words, []
    index = 1
    vector_options = {'-o', '-s', '-t'}
    numeric_options = {'-mm': 2, '-bm': 1, '-boost': 1, '-texres': 1}
    string_options = {'-clamp', '-blendu', '-blendv', '-imfchan', '-type', '-cc', '-colorspace'}
    while index < len(words) and words[index].startswith('-'):
        option = words[index]
        index += 1
        if option in vector_options:
            count = 0
            while count < 3 and index < len(words):
                try:
                    float(words[index])
                except ValueError:
                    break
                index += 1
                count += 1
            if not count:
                raise ValueError('Missing OBJ/MTL numeric option: ' + option)
        elif option in numeric_options or option in string_options:
            count = numeric_options.get(option, 1)
            if index + count >= len(words):
                raise ValueError('Missing OBJ/MTL option or texture filename: ' + option)
            index += count
        else:
            raise ValueError('Unsupported OBJ/MTL dependency option: ' + option)
    if index >= len(words):
        raise ValueError('Missing OBJ/MTL texture filename: ' + line)
    # Unquoted spaces in texture filenames are common. Their suffix is one path.
    words[index:] = [' '.join(words[index:])]
    return words, [index]


def _path_items(value, parent_key=None, strict_hashes=False):
    """Yield only schema-declared paths, not arbitrary strings that exist."""
    if isinstance(value, dict):
        metadata = value.get('metadata')
        strict_hashes = strict_hashes or (isinstance(metadata, dict) and bool(metadata.get('cache_key')) and 'assets' in value)
        if value.get('kind') == 'retained_dependency_manifest':
            for item in value.get('files', []):
                yield item['path'], False, item.get('sha256')
            return
        for key, item in value.items():
            if key in OPTIONAL_PROVENANCE_KEYS or key == 'workflow':
                continue
            if key in PATH_KEYS and isinstance(item, str):
                pinned = strict_hashes or value.get('hash_policy') == 'required' or value.get('immutable') is True or value.get('retained') is True
                hash_field = PATH_HASH_FIELDS.get(key)
                yield item, key == 'original_path', value.get(hash_field) if hash_field and pinned else None
            elif parent_key in PATH_COLLECTIONS and isinstance(item, str):
                yield item, False, None
            else:
                yield from _path_items(item, key, strict_hashes)
    elif isinstance(value, list):
        for item in value:
            yield from _path_items(item, parent_key, strict_hashes)
    elif isinstance(value, str) and parent_key in PATH_COLLECTIONS:
        yield value, False, None


class DependencyClosure:
    """One resolver for jobs, project ZIPs, recipe inputs and generated outputs."""
    def __init__(self, source, project_dir):
        self.root = Path(project_dir).resolve()
        self.records = {}
        self.json_documents = {}
        self.gltf_documents = {}
        self.wavefront_documents = {}
        self.opaque = set()
        self._expanded = set()
        self._scanned_json = set()
        self._structured_bytes = {}
        self.edges = {}
        self._stack = []
        self._discover_roles(source)
        self.walk(source)

    def _discover_roles(self, value):
        # Inspect reachable JSON metadata first, so traversal order cannot turn
        # an original.gltf provenance archive into an active dependency source.
        for item, opaque, _ in _path_items(value):
            path = _resolve(item, self.root)
            if path is None:
                continue
            if opaque:
                self.opaque.add(str(path))
            elif path.suffix.lower() == '.json' and str(path) not in self._scanned_json and path.is_file():
                self._scanned_json.add(str(path))
                raw = path.read_bytes()
                self._structured_bytes[str(path)] = raw
                document = json.loads(raw)
                if isinstance(document, dict) and document.get('kind') == 'retained_dependency_manifest' and document.get('paths_relative_to') == 'manifest':
                    self._discover_roles({'dependencies': [str((path.parent/item['path']).resolve()) for item in document.get('files', [])]})
                else:
                    self._discover_roles(document)

    def walk(self, value, parent_key=None):
        for item, opaque, expected in _path_items(value, parent_key):
            path = _resolve(item, self.root)
            if path is not None:
                self.add(path, opaque=opaque, expected_sha256=expected)

    def add(self, path, *, opaque=False, expected_sha256=None):
        path = Path(path).resolve()
        if not path.is_file():
            raise FileNotFoundError('Missing declared project dependency: ' + str(path))
        key = str(path)
        if self._stack:
            self.edges.setdefault(self._stack[-1], set()).add(key)
        self.edges.setdefault(key, set())
        suffix = path.suffix.lower()
        if key not in self.records:
            if suffix in {'.json', '.gltf', '.obj', '.mtl'}:
                raw = self._structured_bytes.setdefault(key, path.read_bytes()) if key not in self._structured_bytes else self._structured_bytes[key]
                sha, size = hashlib.sha256(raw).hexdigest(), len(raw)
            else:
                signature, size = hashlib.sha256(), 0
                with path.open('rb') as stream:
                    while chunk := stream.read(1024 * 1024):
                        signature.update(chunk)
                        size += len(chunk)
                sha = signature.hexdigest()
            self.records[key] = {'path': key, 'sha256': sha, 'bytes': size}
        if expected_sha256 is not None and expected_sha256 != self.records[key]['sha256']:
            raise ValueError('Declared dependency hash mismatch: ' + str(path))
        if opaque or key in self.opaque or key in self._expanded:
            return
        self._expanded.add(key)
        self._stack.append(key)
        try:
            if suffix == '.gltf':
                document = json.loads(self._structured_bytes[key])
                self.gltf_documents[key] = document
                for item in document.get('buffers', []) + document.get('images', []):
                    uri = item.get('uri', '')
                    if uri and not uri.startswith('data:'):
                        self.add(_local_uri(uri, path.parent))
            elif suffix in {'.obj', '.mtl'}:
                lines = self._structured_bytes[key].decode('utf-8').splitlines(keepends=True)
                self.wavefront_documents[key] = lines
                for line in lines:
                    words, indices = _wavefront_dependency_tokens(line)
                    for index in indices:
                        self.add(path.parent / words[index])
            elif suffix == '.json':
                document = json.loads(self._structured_bytes[key])
                self.json_documents[key] = document
                if isinstance(document, dict) and document.get('kind') == 'retained_dependency_manifest':
                    base = path.parent if document.get('paths_relative_to') == 'manifest' else self.root
                    for item in document.get('files', []):
                        self.add(_resolve(item['path'], base), expected_sha256=item.get('sha256'))
                else:
                    self.walk(document)
        finally:
            self._stack.pop()

    def manifest_for(self, value):
        """A source subset from this producer closure, without sampling files again."""
        pending = [str(path) for item, _, _ in _path_items(value) if (path := _resolve(item, self.root)) is not None]
        seen = set()
        while pending:
            key = pending.pop()
            if key in seen:
                continue
            if key not in self.records:
                raise ValueError('Source dependency is outside the captured closure: ' + key)
            seen.add(key)
            pending.extend(self.edges.get(key, ()))
        return [self.records[key] for key in sorted(seen)]

    def manifest(self):
        return [self.records[key] for key in sorted(self.records)]

    def verify_originals(self):
        for key, record in self.records.items():
            if not Path(key).is_file() or file_sha256(key) != record['sha256']:
                raise RuntimeError('Dependency changed during capture: ' + key)


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')


def write_immutable(path, payload):
    """Never overwrite a retained artifact; identical bytes do not change mtime."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        stream = path.open('xb')
    except FileExistsError:
        if path.read_bytes() != payload:
            raise RuntimeError('Retained destination is already occupied by different bytes: ' + str(path))
        return
    try:
        with stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


class RelocationPlan:
    """Compute final rewritten payloads before comparing or publishing copies."""
    def __init__(self, closure, mapping, *, relative_to=None, payload_overrides=None):
        self.closure = closure
        self.mapping = {str(Path(key).resolve()): Path(value).resolve() for key, value in mapping.items()}
        if set(self.mapping) != set(closure.records):
            raise ValueError('Relocation mapping must cover the exact dependency closure')
        if len(set(self.mapping.values())) != len(self.mapping):
            raise ValueError('Distinct dependencies cannot share a relocated filename')
        self.relative_to = Path(relative_to).resolve() if relative_to is not None else None
        self.overrides = payload_overrides or {}
        self.payloads = {}
        self._rendering = set()

    def label(self, target):
        return Path(os.path.relpath(target, self.relative_to)).as_posix() if self.relative_to is not None else str(target)

    def rewrite(self, value, parent_key=None):
        if isinstance(value, dict):
            if value.get('kind') == 'retained_dependency_manifest':
                result = copy.deepcopy(value)
                for item in result.get('files', []):
                    resolved = str(_resolve(item['path'], self.closure.root))
                    payload = self.payload(resolved)
                    item.update(path=self.label(self.mapping[resolved]), sha256=hashlib.sha256(payload).hexdigest(), bytes=len(payload))
                return result
            out = {}
            for key, item in value.items():
                if key in OPTIONAL_PROVENANCE_KEYS or key == 'workflow':
                    out[key] = copy.deepcopy(item)
                elif key in PATH_KEYS and isinstance(item, str):
                    resolved = _resolve(item, self.closure.root)
                    out[key] = self.label(self.mapping[str(resolved)]) if resolved is not None else item
                elif parent_key in PATH_COLLECTIONS and isinstance(item, str):
                    resolved = _resolve(item, self.closure.root)
                    out[key] = self.label(self.mapping[str(resolved)]) if resolved is not None else item
                else:
                    out[key] = self.rewrite(item, key)
            for path_field, hash_field in PATH_HASH_FIELDS.items():
                if isinstance(value.get(path_field), str) and hash_field in value:
                    resolved = _resolve(value[path_field], self.closure.root)
                    if resolved is not None:
                        payload = self.payload(str(resolved))
                        out[hash_field] = hashlib.sha256(payload).hexdigest()
                        if path_field == 'path' and 'bytes' in value:
                            out['bytes'] = len(payload)
            return out
        if isinstance(value, list):
            return [self.rewrite(item, parent_key) for item in value]
        if isinstance(value, str) and parent_key in PATH_COLLECTIONS:
            resolved = _resolve(value, self.closure.root)
            return self.label(self.mapping[str(resolved)]) if resolved is not None else value
        return copy.deepcopy(value)

    def payload(self, key):
        key = str(Path(key).resolve())
        if key in self.payloads:
            return self.payloads[key]
        if key in self._rendering:
            raise ValueError('Cyclic dependency hash declarations cannot be relocated: ' + key)
        self._rendering.add(key)
        try:
            raw = Path(key).read_bytes()
            if hashlib.sha256(raw).hexdigest() != self.closure.records[key]['sha256']:
                raise RuntimeError('Dependency changed during capture: ' + key)
            if key in self.overrides:
                payload = self.overrides[key]
            elif key in self.closure.json_documents:
                document = self.closure.json_documents[key]
                if isinstance(document, dict) and document.get('kind') == 'retained_dependency_manifest':
                    rewritten = copy.deepcopy(document)
                    base = Path(key).parent if document.get('paths_relative_to') == 'manifest' else self.closure.root
                    for item in rewritten.get('files', []):
                        child = str(_resolve(item['path'], base))
                        payload = self.payload(child)
                        item.update(path=Path(os.path.relpath(self.mapping[child], self.mapping[key].parent)).as_posix(),
                                    sha256=hashlib.sha256(payload).hexdigest(), bytes=len(payload))
                    rewritten['paths_relative_to'] = 'manifest'
                else:
                    rewritten = self.rewrite(document)
                payload = raw if rewritten == document else _json_bytes(rewritten)
            elif key in self.closure.gltf_documents:
                document = copy.deepcopy(self.closure.gltf_documents[key])
                changed = False
                for item in document.get('buffers', []) + document.get('images', []):
                    uri = item.get('uri', '')
                    if not uri or uri.startswith('data:'):
                        continue
                    child = _local_uri(uri, Path(key).parent)
                    new = Path(os.path.relpath(self.mapping[str(child)], self.mapping[key].parent)).as_posix()
                    new = quote(new, safe='/@-._~')
                    changed |= new != uri
                    item['uri'] = new
                payload = _json_bytes(document) if changed else raw
            elif key in self.closure.wavefront_documents:
                lines = []
                changed = False
                for line in self.closure.wavefront_documents[key]:
                    words, indices = _wavefront_dependency_tokens(line)
                    line_changed = False
                    for index in indices:
                        child = (Path(key).parent / words[index]).resolve()
                        new = Path(os.path.relpath(self.mapping[str(child)], self.mapping[key].parent)).as_posix()
                        line_changed |= new != words[index]
                        words[index] = new
                    if line_changed:
                        line = ' '.join(json.dumps(word, ensure_ascii=False) if any(c.isspace() for c in word) or '"' in word else word for word in words) + '\n'
                    changed |= line_changed
                    lines.append(line)
                payload = ''.join(lines).encode('utf-8') if changed else raw
            else:
                payload = raw
            self.payloads[key] = payload
            return payload
        finally:
            self._rendering.remove(key)

    def materialize(self):
        # Resolve hash references and reject missing/cyclic dependencies before
        # writing, so a repeated capture compares final JSON against final JSON.
        for key in self.mapping:
            self.payload(key)
        self.closure.verify_originals()
        for key, target in self.mapping.items():
            write_immutable(target, self.payloads[key])
        self.closure.verify_originals()
        return [{'original_path': key, 'path': str(target), 'sha256': hashlib.sha256(self.payloads[key]).hexdigest(), 'bytes': len(self.payloads[key])}
                for key, target in sorted(self.mapping.items())]


def _basis(source, records):
    canonical = copy.deepcopy(source)
    canonical.pop('selection', None)
    basis = {'source_hash': digest(canonical), 'assets': records, 'implementation_hash': implementation_hash()}
    from .geometry import COMPILED_KINDS, compiler_identity
    def has_procedural(value):
        if isinstance(value, dict):
            entities = value.get('entities', [])
            if isinstance(entities, list) and any(isinstance(entity, dict) and entity.get('kind') in COMPILED_KINDS for entity in entities):
                return True
            return any(has_procedural(item) for key, item in value.items() if key != 'workflow')
        if isinstance(value, list):
            return any(has_procedural(item) for item in value)
        return False
    if has_procedural(source):
        basis['geometry_compiler_sha256'] = compiler_identity()['sha256']
    visual = copy.deepcopy(source)
    for key in ('selection', 'revision', 'camera', 'render', 'exports', 'workflow', 'annotations', 'references'):
        visual.pop(key, None)
    visual.get('timeline', {}).pop('time', None)
    visual.get('timeline', {}).pop('evaluate', None)
    basis['content_fingerprint'] = digest({'source': visual, 'assets': records, 'implementation': basis['implementation_hash'],
                                          'geometry_compiler': basis.get('geometry_compiler_sha256')})
    basis['fingerprint'] = digest(basis)
    return basis


def source_basis(source, project_dir):
    return _basis(source, DependencyClosure(source, project_dir).manifest())


def freeze_source(source, project_dir, destination):
    """Retain exact declared input bytes and rewrite their relationships once."""
    root, destination = Path(project_dir).resolve(), Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    closure = DependencyClosure(source, root)
    basis = _basis(source, closure.manifest())
    mapping = {}
    for key in closure.records:
        path = Path(key)
        # One short parent bucket keeps ordinary siblings together and never
        # nests the previous capture's full absolute hierarchy a second time.
        bucket = digest(str(path.parent))[:20]
        name = path.name if len(path.name) <= 80 else digest(path.name)[:20] + path.suffix[:12]
        mapping[key] = destination/'files'/bucket/name
    plan = RelocationPlan(closure, mapping)
    retained = plan.materialize()
    frozen = plan.rewrite(source)
    manifest_path = destination / 'closure.json'
    manifest = {'schema_version': 1, 'kind': 'retained_dependency_manifest', 'basis': basis, 'files': retained}
    payload = _json_bytes(manifest)
    if not manifest_path.is_file() or manifest_path.read_bytes() != payload:
        atomic_json(manifest_path, manifest)
    verify_retained(manifest_path)
    return {'source': frozen, 'basis': basis, 'manifest_path': str(manifest_path)}


def verify_retained(manifest_path):
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    for item in manifest['files']:
        path = manifest_path.parent/item['path'] if manifest.get('paths_relative_to') == 'manifest' else Path(item['path'])
        if not path.is_file() or path.stat().st_size != item['bytes'] or file_sha256(path) != item['sha256']:
            raise RuntimeError('Retained dependency was changed: ' + str(path))
    return manifest['basis']
