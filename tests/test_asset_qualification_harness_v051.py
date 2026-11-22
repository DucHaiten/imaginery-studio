"""Observed lamp repair leaves accepted ancestors awaiting final recheck."""
import copy
import importlib.util
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'qualify_asset_production_v051.py'
spec = importlib.util.spec_from_file_location('asset_qualification_tool', SCRIPT)
qualification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualification)


def observed_lamp_boundary():
    # Minimal retained state from independent_lamp_attempt_a after the owned
    # light repair. Build/observe are accepted, but previous failures remain
    # in current_blockers until the complete original verification finishes.
    return {
        'current_gate': 'visual_review',
        'gates': {'build': {'status': 'accepted'}, 'observe': {'status': 'accepted'},
                  'visual_review': {'status': 'needs_repair'}},
        'current_blockers': ['old-review', 'old-defect', 'old-build', 'new-review'],
        'failures': {
            'old-review': {'earliest_unresolved_gate': 'visual_review', 'requires_repair': False, 'status': 'awaiting_recheck'},
            'old-defect': {'earliest_unresolved_gate': 'visual_review', 'requires_repair': False, 'status': 'awaiting_recheck'},
            'old-build': {'earliest_unresolved_gate': 'build', 'requires_repair': False, 'status': 'awaiting_recheck'},
            'new-review': {'earliest_unresolved_gate': 'visual_review', 'requires_repair': True, 'status': 'open'},
        },
    }


def test_review_recheck_selects_only_actionable_failure_without_erasing_history():
    loop = observed_lamp_boundary()
    unchanged = copy.deepcopy(loop)
    assert qualification.review_recheck_failures(loop) == ['new-review']
    assert loop == unchanged


def test_real_upstream_failure_still_prevents_review_tail_recheck():
    loop = observed_lamp_boundary()
    loop['failures']['old-build'].update(requires_repair=True, status='open')
    with pytest.raises(ValueError, match='actionable upstream failure'):
        qualification.review_recheck_failures(loop)


def test_historical_blockers_alone_do_not_authorize_new_review_repair():
    loop = observed_lamp_boundary()
    loop['failures']['new-review'].update(requires_repair=False, status='awaiting_recheck')
    with pytest.raises(ValueError, match='actionable visual-review failures'):
        qualification.review_recheck_failures(loop)
