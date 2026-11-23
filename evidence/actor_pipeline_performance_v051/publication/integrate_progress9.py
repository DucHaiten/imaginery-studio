"""Integrate the already qualified fast bytes only over published progress8."""
from pathlib import Path
import copy
import hashlib
import json
import shutil
import subprocess
import sys

WORK = Path('/workspace/scratch/b20a889985af')
REPO = WORK / 'imaginery-studio'
PREP = WORK / 'progress9-publication-preparation'
E = 'evidence/actor_pipeline_performance_v051/'
ORIGINAL = 'faf14ff214216f6256beb40745c539924d7127c2a6e028644bc7297116617483'
FAST = '5c882d14cbc204ea1fe8e6954cec03fe38e72d821be9259e70c5de59b000744a'


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def app_hash():
    return subprocess.check_output([sys.executable, '-c',
        'from imaginery.provenance import implementation_hash; print(implementation_hash())'],
        cwd=REPO, text=True).strip()


def ref(relative):
    path = REPO / relative
    return {'path': relative, 'bytes': path.stat().st_size, 'sha256': sha(path)}


def copy_exact(source, target):
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        assert sha(source) == sha(target), str(target)
    else:
        shutil.copyfile(source, target)
    assert sha(source) == sha(target)


def main():
    publication = read(WORK / 'progress8-publication-receipt.json')
    assert publication['passed'] and publication['publication_performed']
    assert publication['repository_version'] == 'v0.5.1-progress.8'
    assert publication['live_head'] == publication['commit']
    parent = publication['commit']
    version8 = read(REPO / 'REPOSITORY_VERSION.json')
    assert version8['repository_version'] == 'v0.5.1-progress.8'
    assert app_hash() == ORIGINAL
    preparation = read(PREP / 'preparation-verification.json')
    assert preparation['passed']
    code = read(PREP / 'code-inventory.json')
    code_rows = []
    for row in code['files']:
        source = Path(row['support_copy']); target = REPO / row['repository_path']
        assert sha(source) == row['sha256']
        if row['previous']:
            assert target.is_file() and sha(target) == row['previous']['sha256']
        else:
            assert not target.exists()
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        assert sha(target) == row['sha256']
        code_rows.append(ref(row['repository_path']))
    assert app_hash() == FAST
    projection = PREP / 'evidence/actor_pipeline_performance_v051'
    for source in sorted(projection.rglob('*')):
        if source.is_file():
            copy_exact(source, REPO / E / source.relative_to(projection))
    for language in ('en', 'vi'):
        relative = f'docs/development/actor_pipeline_performance_v051.{language}.md'
        text = (PREP / 'drafts' / relative).read_text()
        paragraphs = text.split('\n\n')
        assert 'progress.9' in paragraphs[1] and ('pending' in paragraphs[1].lower() or 'chưa' in paragraphs[1].lower())
        if language == 'vi':
            paragraphs[1] = f'Phạm vi phát hành: v0.5.1-progress.9, kế tiếp commit progress.8 {parent}. Quyết định nghiệm thu giới hạn ở phép đối chiếu và số đo được dẫn dưới đây; mục tiêu sản phẩm tổng thể tiếp tục được giữ trong execution_index.json.'
        else:
            paragraphs[1] = f'Release scope: v0.5.1-progress.9, following progress.8 commit {parent}. The release decision covers the recorded comparison and measurements below; the complete product goal remains governed by execution_index.json.'
        (REPO / relative).write_text('\n\n'.join(paragraphs))
    copy_exact(WORK / 'progress8-publication-receipt.json', REPO / E / 'progress8-publication-receipt.json')
    prepared = read(REPO / E / 'qualification.json')
    actual = prepared['actual_character']
    assert actual['passed'] and all(actual['checks'].values())
    assert prepared['application_bases'] == {'original': ORIGINAL, 'fast': FAST}
    retained = read(REPO / E / 'retention/summary.json')
    assert retained['roundtrip']['passed'] and retained['assembly']['passed']
    assert all(retained['roundtrip']['checks'].values()) and all(retained['assembly']['checks'].values())
    integration = {'schema': 'imaginery.actor-pipeline-performance-integration.v1',
        'passed': True, 'previous_commit': parent, 'before_application_sha256': ORIGINAL,
        'after_application_sha256': FAST, 'qualified_fast_bytes_exact': True, 'files': code_rows,
        'test_execution_repeated_after_copy': False,
        'verification': 'Every integrated code byte matches the tested isolated implementation; fresh-process full application identity matches the four-trial qualified basis.'}
    write(REPO / E / 'integration.json', integration)
    proof_paths = ['actual/comparison.json', 'actual/verification.json', 'actual/observer-failures.json',
        'normal-admission/comparison.json', 'wavefront/result.json', 'wavefront/test-receipt.json',
        'retention/summary.json', 'retention/transport-assembly-proof.json',
        'retained-data-manifest.json', 'retained-transport/transport-manifest.json',
        'qualification.json', 'integration.json', 'progress8-publication-receipt.json']
    decision = {'schema': 'imaginery.actor-pipeline-performance-qualification-decision.v1',
        'passed': True, 'status': 'qualified_recorded_same_output_performance_change',
        'repository_version': 'v0.5.1-progress.9', 'application_version': '0.5.1',
        'application_implementation_hash': FAST, 'previous_published_commit': parent,
        'previous_qualified_implementation': ORIGINAL, 'goal_id': 'IS-MASTER-2026-11-22-R1',
        'scope': prepared['scope'], 'actual_character': actual,
        'evidence': [ref(E + path) for path in proof_paths],
        'test_scope': prepared['tests'], 'timing_limit': prepared['timing_limit'],
        'concurrency': prepared['concurrency'], 'observer_recovery': prepared['observer_recovery'],
        'source_or_binding_rebaked': False, 'source_inputs_preserved': True,
        'historical_progress8_evidence_rewritten': False, 'historical_evidence_rewritten': False,
        'whole_video_throughput_qualified': False, 'product_accepted': False,
        'publication_performed': False,
        'publication_record': 'Actual commit and additive tree verification are recorded separately after publication.'}
    decision_rel = 'qualification-receipts/actor-pipeline-performance-qualification-decision-v051.json'
    write(REPO / decision_rel, decision); decision_sha = sha(REPO / decision_rel)
    version = copy.deepcopy(version8)
    version.update(repository_version='v0.5.1-progress.9', progress_sequence=9,
        change_scope='same_output_face_admission_and_wavefront_capture_performance',
        application_implementation_hash=FAST, previous_published_commit=parent,
        qualification_decision=decision_rel, qualification_decision_sha256=decision_sha)
    version['summary'] = ['Reuse only the completed face admission from the same synchronous compose invocation; retain independent surface and standalone validation.',
        'Use equivalent fast parsing for simple ASCII OBJ/MTL lines, preserving the original parser and errors for ambiguous syntax.',
        'Verify the identical retained character in four original/fast/fast/original fresh processes with all prepared PLY, material texture, PNG and raw EXR checks passing.',
        'Measure the captured pipeline mean from 48.821793 to 32.567971 seconds on this host, a 33.292145 percent reduction in the bounded observation.',
        'Preserve all prior normal-correction proof on its original application basis and retain the complete new performance evidence separately.',
        'Keep the six-character, detailed town-game and two-film goal unchanged.']
    write(REPO / 'REPOSITORY_VERSION.json', version)
    index_path = REPO / 'docs/development/execution_index.json'
    index = read(index_path)
    index.setdefault('published_update_history', {})['v0.5.1-progress.8'] = copy.deepcopy(index['current_update'])
    index.setdefault('verification_history', {})['v0.5.1-progress.8'] = copy.deepcopy(index['verification'])
    index['repository_progress_version'] = 'v0.5.1-progress.9'
    index['active_slice'] = 'actor_capture_and_normal_admission_performance_qualified'
    index['active_work_index'] = 'docs/development/actor_pipeline_performance_v051.vi.md'
    index['upstream_checked'] = parent
    index['previous_published_update'] = {'version': 'v0.5.1-progress.8', 'commit_sha': parent,
        'tree_sha': publication['tree_sha'], 'publication_receipt': E + 'progress8-publication-receipt.json'}
    index['current_update'] = {'version': 'v0.5.1-progress.9', 'publication_state': 'published_with_this_version',
        'previous_published_commit': parent, 'application_changed': True, 'application_version': '0.5.1',
        'implementation_hash': FAST, 'scope': version['change_scope'], 'new_visual_qualification': False,
        'native_proof': E + 'actual/verification.json', 'consumer_proof': E + 'actual/comparison.json',
        'decision': decision_rel, 'decision_sha256': decision_sha, 'retention_roundtrip': E + 'retention/summary.json',
        'publication_retention_pending': False, 'repository_version_and_readme_update_pending': False,
        'historical_evidence_rewritten': False, 'product_accepted': False,
        'published_commit_sha': None, 'publication_record': 'Actual publication is recorded separately after the atomic ref update.'}
    index['verification'] = {'state': 'bounded_same_output_actor_pipeline_performance_qualified',
        'application_implementation_hash': FAST, 'actual_frame_trials': 4,
        'measurements': actual['timing'], 'checks': actual['checks'], 'tests': prepared['tests'],
        'decision': decision_rel, 'decision_sha256': decision_sha,
        'historical_progress8_normal_correction': 'verification_history.v0.5.1-progress.8'}
    index['implemented'] += ['One-call validated facial admission reuse without cross-call cache or removal of independent consumers.',
        'Equivalent plain-ASCII Wavefront tokenization fast path retaining full fallback syntax behavior.']
    index['completed_in_slice'] += ['Combined optimized implementation produces byte-identical actual native PNG/raw EXR and prepared geometry in four alternating original/fast trials; capture/prepare mean improves on the recorded host.']
    index['next_dependency_ready_work'] = {'goal': 'Continue complete character anatomy, appearance and natural expression on the current editable source under the unchanged representative outcomes.',
        'status': 'dependency_ready_character_quality_frontier',
        'starts_from': 'Qualified original ocular/oral/body ownership, explicit normal correction and output-equivalent optimized pipeline.',
        'preserve': copy.deepcopy(index['preserve']), 'goal_file': index['goal_file'],
        'evidence': [decision_rel, 'qualification-receipts/actor-normal-correction-qualification-decision-v051.json'],
        'subsequent_frontier': 'Six representative characters, the detailed small-town game and both accepted film modes.'}
    write(index_path, index)
    readme = (REPO / 'README.md').read_text()
    readme = readme.replace('[v0.5.1-progress.8](REPOSITORY_VERSION.json)',
        f'[v0.5.1-progress.8](https://github.com/DucHaiten/imaginery-studio/blob/{parent}/REPOSITORY_VERSION.json)', 1)
    assert readme.startswith('# Imaginery Studio\n')
    previous = readme.split('\n', 1)[1].lstrip()
    intro = '''# Imaginery Studio

Phiên bản repo: [v0.5.1-progress.9](REPOSITORY_VERSION.json), ngày23/11/2026. Phiên bản ứng dụng:0.5.1.

## Giảm thời gian chuẩn bị khung hình

Đã đưa vào hai thay đổi: dùng lại kết quả kiểm tra khuôn mặt vừa hoàn tất trong cùng lượt xử lý và đọc nhanh các dòng OBJ/MTL đơn giản. Các consumer độc lập tiếp tục kiểm tra nguồn của mình.

Bốn lượt đối chiếu trên cùng nhân vật cho thời gian trung bình từ48,82 xuống32,57giây, giảm33,29%. Phần giảm nằm ở khâu chuẩn bị và lưu dữ liệu phụ thuộc. Cả17 bộ phận PLY,11 định nghĩa vật liệu,11 tham chiếu texture, PNG và EXR thô đều giữ nguyên theo phép đối chiếu đã ghi. Đây là số đo cho khung hình480×480,24spp trên máy thực hiện; thời gian service/giao diện nằm ngoài phép đo.

[Ghi chú hiệu năng](docs/development/actor_pipeline_performance_v051.vi.md), [bằng chứng](evidence/actor_pipeline_performance_v051/README.md) và [quyết định phạm vi](qualification-receipts/actor-pipeline-performance-qualification-decision-v051.json) ghi đầy đủ điều kiện và số đo. Bản sửa pháp tuyến progress.8 và các bằng chứng trước đó giữ nguyên định danh nguồn.

## Hiệu chỉnh pháp tuyến đã công bố ở progress.8

'''
    for a, b in {'ngày23':'ngày 23', 'dụng:0.5.1':'dụng: 0.5.1', 'từ48':'từ 48', 'xuống32':'xuống 32',
                 '57giây':'57 giây', 'giảm33':'giảm 33', 'Cả17':'Cả 17', 'PLY,11':'PLY, 11',
                 'liệu,11':'liệu, 11', 'hình480×480,24spp':'hình 480 × 480, 24 spp'}.items():
        intro = intro.replace(a, b)
    (REPO / 'README.md').write_text(intro + previous)
    evidence_readme = REPO / E / 'README.md'
    paragraphs = evidence_readme.read_text().split('\n\n')
    paragraphs[1] = f'This is the published progress.9 evidence scope, following progress.8 commit {parent}. qualification.json retains the original local prepublication observation unchanged. The final release decision is ../../qualification-receipts/actor-pipeline-performance-qualification-decision-v051.json. Complete-product acceptance remains open.'
    evidence_readme.write_text('\n\n'.join(paragraphs))
    assert app_hash() == FAST
    print(json.dumps({'passed': True, 'version': 'v0.5.1-progress.9', 'parent': parent,
        'application_sha256': FAST, 'decision': decision_rel, 'decision_sha256': decision_sha}))


if __name__ == '__main__':
    main()
