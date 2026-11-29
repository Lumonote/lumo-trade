"""Frozen bundles carry code fingerprints, never require unpacked .py sources."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import types

import pytest

from analysis import scoring_runtime as runtime


ROOT = Path(__file__).resolve().parents[1]


def _freeze(monkeypatch, root):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(root), raising=False)
    monkeypatch.setattr(runtime, '__file__', str(root / 'analysis/scoring_runtime.py'))


def test_frozen_hash_equals_source_without_unpacking_any_source(tmp_path, monkeypatch):
    expected = runtime.scoring_code_hash()
    builder = runpy.run_path(str(ROOT / 'packaging/scripts/build_scoring_manifest.py'))
    path = builder['write_scoring_manifest'](ROOT, tmp_path)
    assert list(tmp_path.rglob('*')) == [path]
    _freeze(monkeypatch, tmp_path)
    assert runtime.scoring_code_hash() == expected


def test_manifest_is_regenerated_after_source_change(tmp_path, monkeypatch):
    builder = runpy.run_path(str(ROOT / 'packaging/scripts/build_scoring_manifest.py'))
    path = builder['write_scoring_manifest'](ROOT, tmp_path)
    before = json.loads(path.read_text())['scoring_code_hash']
    original_read = Path.read_bytes
    def edited(path):
        value = original_read(path)
        return value + b'\n# scoring dependency edited\n' if path.name == 'factor_history.py' else value
    monkeypatch.setattr(Path, 'read_bytes', edited)
    builder['write_scoring_manifest'](ROOT, tmp_path)
    after = json.loads(path.read_text())['scoring_code_hash']
    assert before != after == runtime.scoring_code_hash()


@pytest.mark.parametrize('mutation', ['missing', 'invalid_json', 'version', 'ruleset',
                                     'algorithm', 'file_missing', 'file_added',
                                     'invalid_digest', 'changed_digest', 'aggregate'])
def test_frozen_rejects_missing_or_corrupt_manifest(tmp_path, monkeypatch, mutation):
    manifest = runtime.build_scoring_code_manifest()
    if mutation == 'version':
        manifest['schema_version'] = True
    elif mutation == 'ruleset':
        manifest['ruleset_version'] = 'unknown'
    elif mutation == 'algorithm':
        manifest['algorithm'] = 'unknown'
    elif mutation == 'file_missing':
        manifest['files'].pop(runtime.SCORING_CODE_FILES[0])
    elif mutation == 'file_added':
        manifest['files']['unexpected.py'] = 'a' * 64
    elif mutation in ('invalid_digest', 'changed_digest'):
        manifest['files'][runtime.SCORING_CODE_FILES[0]] = ('x' if mutation == 'invalid_digest' else '0') * 64
    elif mutation == 'aggregate':
        manifest['scoring_code_hash'] = '0' * 64
    if mutation != 'missing':
        (tmp_path / runtime.SCORING_MANIFEST_FILENAME).write_text(
            '{broken' if mutation == 'invalid_json' else json.dumps(manifest), encoding='utf-8')
    _freeze(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match='[Mm]anifest|digest'):
        runtime.scoring_code_hash()


def test_source_mode_never_trusts_a_stale_bundle_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, '__file__', str(tmp_path / 'analysis/scoring_runtime.py'))
    (tmp_path / runtime.SCORING_MANIFEST_FILENAME).write_text(
        json.dumps(runtime.build_scoring_code_manifest(ROOT)), encoding='utf-8')
    with pytest.raises(FileNotFoundError):
        runtime.scoring_code_hash()


def test_packaged_fingerprint_check_does_not_initialize_user_runtime(monkeypatch, capsys):
    entry = runpy.run_path(str(ROOT / 'packaging/scripts/lumo_webui_backend.py'))
    monkeypatch.setattr(sys, 'argv', ['backend', '--scoring-code-check'])
    def forbidden():
        raise AssertionError('fingerprint check must not configure user directories or DB')
    entry['main'].__globals__['_configure_runtime'] = forbidden
    entry['main']()
    assert capsys.readouterr().out.strip() == runtime.scoring_code_hash()


def test_fingerprint_cli_works_outside_project_without_pythonpath(tmp_path):
    env = dict(os.environ, KRONOS_USER_DIR=str(tmp_path / 'unused-user-dir'))
    env.pop('PYTHONPATH', None)
    result = subprocess.run(
        [sys.executable, str(ROOT / 'packaging/scripts/lumo_webui_backend.py'), '--scoring-code-check'],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == runtime.scoring_code_hash()
    assert not (tmp_path / 'unused-user-dir').exists()


def test_backend_spec_generates_and_collects_manifest_without_plaintext_sources(tmp_path, monkeypatch):
    hooks = types.ModuleType('PyInstaller.utils.hooks')
    hooks.collect_data_files = lambda *args, **kwargs: []
    hooks.collect_submodules = lambda *args, **kwargs: []
    monkeypatch.setitem(sys.modules, 'PyInstaller', types.ModuleType('PyInstaller'))
    monkeypatch.setitem(sys.modules, 'PyInstaller.utils', types.ModuleType('PyInstaller.utils'))
    monkeypatch.setitem(sys.modules, 'PyInstaller.utils.hooks', hooks)
    collected = {}
    def analysis(*args, **kwargs):
        collected.update(kwargs)
        return types.SimpleNamespace(pure=[], zipped_data=[], scripts=[], binaries=[], zipfiles=[], datas=[])
    runpy.run_path(str(ROOT / 'packaging/scripts/lumo_webui_backend.spec'), init_globals={
        'SPECPATH': str(ROOT / 'packaging/scripts'), 'workpath': str(tmp_path),
        'Analysis': analysis, 'PYZ': lambda *args: None,
        'EXE': lambda *args, **kwargs: None, 'COLLECT': lambda *args, **kwargs: None,
    })
    manifests = [(Path(source), dest) for source, dest in collected['datas']
                 if Path(source).name == runtime.SCORING_MANIFEST_FILENAME]
    assert len(manifests) == 1
    path, dest = manifests[0]
    assert path.is_relative_to(tmp_path)
    assert dest == '.'
    assert json.loads(path.read_text())['scoring_code_hash'] == runtime.scoring_code_hash()
    assert not any(Path(source).suffix in ('.py', '.pyc', '.pyo', '.pyi')
                   for source, dest in collected['datas'])
