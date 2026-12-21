"""Offline unit coverage of the studio's data and release contracts."""
from copy import deepcopy
from types import SimpleNamespace
import sqlite3
import pytest
from iam_sra.methodology_studio import (BASELINE, PROFILES, StudioStore, default_config,
    validate_config, guidance, retrieval_passages, pin, config_for, preview_status, check_runtime)


@pytest.fixture
def store(tmp_path):
    return StudioStore(tmp_path / 'private' / 'studio.sqlite', identity=lambda: 'base-v1')


def changed(**kwargs):
    return {**default_config(), **kwargs}


def test_immutable_versions_and_reopen(store):
    source = changed(general='Ask one neutral question at a time.')
    version = store.save(source, BASELINE)
    source['general'] = 'Different text'
    assert store.get(version)['general'] == 'Ask one neutral question at a time.'
    assert store.active() == BASELINE
    again = StudioStore(store.path, identity=lambda: 'base-v1')
    assert again.get(version) == store.get(version)
    assert again.save(store.get(version), BASELINE) == version
    assert len(again.history()['versions']) == 1


def test_release_requires_all_profiles_and_expected_active(store):
    version = store.save(changed(general='Be concise.'), BASELINE)
    with pytest.raises(ValueError):
        store.activate(version, BASELINE, checked_profiles=['citizen'])
    store.activate(version, BASELINE, checked_profiles=PROFILES)
    assert store.active() == version
    second = store.save(changed(general='Use neutral words.'), version)
    with pytest.raises(ValueError):
        store.activate(second, BASELINE, checked_profiles=PROFILES)
    assert store.active() == version


def test_rollback_only_released_versions(store):
    draft = store.save(changed(general='Draft.'), BASELINE)
    with pytest.raises(ValueError):
        store.activate(draft, BASELINE, rollback=True)
    store.activate(draft, BASELINE, checked_profiles=PROFILES)
    store.activate(BASELINE, draft, rollback=True)
    assert store.active() == BASELINE
    assert store.get(draft)['general'] == 'Draft.'
    assert store.history()['releases'][0]['kind'] == 'rollback'


def test_base_mismatch(store):
    v = store.save(changed(general='Draft.'), BASELINE)
    different = StudioStore(store.path, identity=lambda: 'base-v2')
    assert not different.history()['versions'][0]['compatible']
    with pytest.raises(ValueError, match='different base'):
        different.get(v)


def test_tampering_is_detected(store):
    v = store.save(changed(general='Draft.'), BASELINE)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE versions SET body='{}' WHERE id=?", (v,))
    with pytest.raises(ValueError, match='integrity'):
        store.get(v)


@pytest.mark.parametrize('bad', [None, {}, {'general': 'x'}, changed(retrieval_enabled=1), changed(general='x'*3001), changed(passages=[{}]), {**default_config(), 'python': 'print(1)'}])
def test_invalid_configs_rejected(bad):
    with pytest.raises(ValueError):
        validate_config(bad)


def passage(**kwargs):
    return {'document':'Example public note', 'source_sha256':'a'*64, 'locator':'page 1',
            'version':'2026', 'text':'A fictional reference on delivery.', 'city':'Milan',
            'language':'en', 'remote_processing_allowed':False, **kwargs}


def test_source_permissions_and_identity():
    cfg = validate_config(changed(passages=[passage()]))
    row = retrieval_passages(cfg)[0]
    assert row['remote_processing_allowed'] is False
    assert row['data_sharing_allowed'] is False
    assert row['source']['sha256'] == 'a'*64
    assert row['city'] == 'Milan'
    assert row['source']['source_status'] == 'fn_attested_excerpt_not_independently_verified'
    allowed = retrieval_passages(validate_config(changed(passages=[passage(remote_processing_allowed=True)])))[0]
    assert allowed['remote_processing_allowed'] and not allowed['data_sharing_allowed']
    with pytest.raises(ValueError):
        validate_config(changed(passages=[passage(), passage()]))
    with pytest.raises(ValueError):
        validate_config(changed(passages=[passage(source_sha256='wrong')]))


def test_privacy_screen_is_invoked_before_persistence(tmp_path):
    def reject(_):
        raise ValueError('screening failed')
    store = StudioStore(tmp_path/'private'/'s.sqlite', identity=lambda:'base', screen=reject)
    with pytest.raises(ValueError, match='screening failed'):
        store.save(changed(general='Unapproved text'), BASELINE)
    assert not store.history()['versions']


def test_guidance_stage_and_profile_isolation():
    cfg = changed(general='General.', citizen='Citizen only.', technical='Technical only.', evidence='Evidence only.', assessment='Score only.')
    interviewer = guidance('BASE', cfg, 'interviewer', 'citizen')
    assert interviewer.startswith('BASE') and 'General.' in interviewer and 'Citizen only.' in interviewer
    assert 'Technical only.' not in interviewer and 'Evidence only.' not in interviewer and 'Score only.' not in interviewer
    assert 'Evidence only.' in guidance('BASE', cfg, 'evidence')
    assert 'Score only.' not in guidance('BASE', cfg, 'evidence')
    assert 'Score only.' in guidance('BASE', cfg, 'assessment')
    assert guidance('BASE', default_config(), 'interviewer', 'citizen') == 'BASE'


def test_pinned_sessions_do_not_change_on_release(store, monkeypatch):
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    adapter = SimpleNamespace(methodology_store=store, provider=None)
    first = store.save(changed(general='First.'), BASELINE)
    second = store.save(changed(general='Second.'), first)
    engine = SimpleNamespace(synthetic=True, architecture_v2=True, inference_configuration={})
    pin(adapter, engine, first, True)
    store.activate(second, BASELINE, checked_profiles=PROFILES)
    assert config_for(adapter, engine)['general'] == 'First.'
    assert engine.inference_configuration['methodology_preview'] is True
    engine.synthetic = False
    with pytest.raises(ValueError):
        config_for(adapter, engine)


def test_remote_runtime_fails_closed(monkeypatch):
    monkeypatch.delenv('IAM_CHAT_SYNTHETIC_REHEARSAL', raising=False)
    with pytest.raises(ValueError):
        check_runtime(None)
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    monkeypatch.delenv('IAM_SRA_STUDIO_REMOTE_APPROVED', raising=False)
    provider = SimpleNamespace(name='openai', usage_mode='synthetic_private')
    with pytest.raises(ValueError):
        check_runtime(provider)
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED', '1')
    check_runtime(provider)
    for mode in ('complimentary_synthetic', 'approved_research'):
        provider.usage_mode = mode
        with pytest.raises(ValueError):
            check_runtime(provider)


def test_release_preview_gate_excludes_no_evidence_and_unavailable():
    chat = SimpleNamespace(stage='ended', participant_review_completed=True,
        suggestion={'status':'abstained', 'scoring_outcome':'not_run_no_respondent_evidence', 'level':None},
        assessment_evidence_review={'status':'completed', 'messages':[]}, profile='citizen',
        messages=[{'role':'respondent'}], question_feedback={}, inference_configuration={'methodology_version':'v'},
        respondent_messages=lambda:[], active_evidence=lambda:[])
    assert not preview_status(chat)['release_check_passed']
    chat.assessment_evidence_review['messages'] = [{'evidence_id':'m1'}]
    chat.suggestion = {'status':'suggested','scoring_outcome':'validated_score','level':5}
    assert preview_status(chat)['release_check_passed']
    chat.participant_review_completed = False
    assert not preview_status(chat)['release_check_passed']
