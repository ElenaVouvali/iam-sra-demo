"""Offline unit coverage of the studio's data and release contracts."""
from copy import deepcopy
from types import SimpleNamespace
import sqlite3
import pytest
from iam_sra.methodology_studio import (BASELINE, PROFILES, StudioStore, default_config,
    validate_config, guidance, retrieval_passages, pin, config_for, preview_status, check_runtime,
    remote_roadmap_approved, LEGACY_BASE_IDENTITIES, digest, canonical)


@pytest.fixture
def store(tmp_path):
    return StudioStore(tmp_path / 'private' / 'studio.sqlite', identity=lambda: 'base-v1')


def changed(**kwargs):
    return {**default_config(), **kwargs}


def test_hosted_roadmap_permissions_are_operator_scoped(monkeypatch):
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED_PROFILES', 'citizen,organisational,technical')
    assert all(remote_roadmap_approved(profile) for profile in PROFILES)
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED_PROFILES', 'citizen,technical')
    assert remote_roadmap_approved('citizen')
    assert not remote_roadmap_approved('organisational')
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED', '0')
    assert not any(remote_roadmap_approved(profile) for profile in PROFILES)


def test_reviewed_candidate_drafts_remain_readable_after_base_change(store):
    prior = '69f6dbe24e5218b4c6e762e0d4b25e01bb2c0be70758eaac8be7f0d4114d07d7'
    cfg = default_config()
    version = digest({'base': prior, 'configuration': cfg})
    with sqlite3.connect(store.path) as db:
        db.execute('INSERT INTO versions(id,parent,created,base,body) VALUES(?,?,?,?,?)',
                   (version, BASELINE, '2026-12-22T00:00:00Z', prior, canonical(cfg)))
    assert prior in LEGACY_BASE_IDENTITIES
    assert store.get(version) == cfg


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


def test_source_permissions_and_identity(monkeypatch):
    cfg = validate_config(changed(passages=[passage()]))
    row = retrieval_passages(cfg)[0]
    assert row['remote_processing_allowed'] is False
    assert row['data_sharing_allowed'] is False
    assert row['source']['sha256'] == 'a'*64
    assert row['city'] == 'Milan'
    assert row['source']['source_status'] == 'fn_attested_excerpt_not_independently_verified'
    # Researcher-editable draft metadata cannot grant hosted processing.
    allowed = retrieval_passages(validate_config(changed(passages=[passage(remote_processing_allowed=True)])))[0]
    assert not allowed['remote_processing_allowed']
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_REMOTE_APPROVED_SOURCE_SHA256', 'a'*64)
    allowed = retrieval_passages(validate_config(changed(passages=[passage()])))[0]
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


def test_three_registered_profile_roadmaps_preserve_all_four_source_examples():
    cfg = default_config()
    assert set(cfg['roadmaps']) == {'citizen', 'organisational', 'technical'}
    sources = {ref['document'] for roadmap in cfg['roadmaps'].values() for stage in roadmap['stages'] for ref in stage['source_references']}
    assert sources == {'SRAA Citizen interview example 20min.pdf', 'SRAA Citizen interview example 35min.pdf',
                       'SRAA Organisation interview example.pdf', 'SRAA Technology interview example.pdf'}
    assert cfg['roadmaps']['citizen']['stages'][0]['id'] == 'context'
    assert cfg['roadmaps']['technical']['stages'][-1]['id'] == 'operational'
    citizen = cfg['roadmaps']['citizen']['stages']
    refs = {ref['document'] for stage in citizen for ref in stage['source_references']}
    assert refs == {'SRAA Citizen interview example 20min.pdf', 'SRAA Citizen interview example 35min.pdf'}
    assert next(stage for stage in citizen if stage['id'] == 'unfamiliar_issue')['proposed'] is False
    extended_examples = [q for stage in citizen for q in stage['indicative_questions'] if q['optional']]
    assert any(q['id'] == 'air_awareness' for q in extended_examples)


def test_roadmap_validation_protects_context_and_distinguishes_proposals(store):
    cfg = default_config()
    roadmap = cfg['roadmaps']['technical']['stages']
    roadmap[1]['purpose'] = 'A versioned methodological refinement.'
    new = deepcopy(roadmap[1]); new.update(id='additional_boundary', name='Additional boundary', proposed=True,
        source={'document':'FN researcher proposal','sha256':'','locator':'Versioned draft; not part of the registered examples',
                'origin':'proposed_refinement'})
    roadmap.append(new)
    version = store.save(cfg, BASELINE)
    assert store.get(version)['roadmaps']['technical']['stages'][-1]['proposed'] is True
    invalid = deepcopy(cfg)
    invalid['roadmaps']['technical']['stages'].pop(0)
    with pytest.raises(ValueError, match='context'):
        validate_config(invalid)


def test_pinned_roadmap_edit_reaches_guide_without_changing_other_profiles(store, monkeypatch):
    from iam_sra.fn_interview import methodological_guide
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    cfg = default_config()
    cfg['roadmaps']['citizen']['stages'][1]['guidance'] = 'Candidate-specific recognition refinement.'
    version = store.save(cfg, BASELINE)
    adapter = SimpleNamespace(methodology_store=store, provider=None)
    engine = SimpleNamespace(synthetic=True, architecture_v2=True, inference_configuration={})
    pin(adapter, engine, version, True)
    selected = config_for(adapter, engine)
    citizen = methodological_guide('citizen', 'short', roadmaps=selected['roadmaps'])['roadmap']
    organisation = methodological_guide('organisational', roadmaps=selected['roadmaps'])['roadmap']
    assert citizen[1]['guidance'] == 'Candidate-specific recognition refinement.'
    assert citizen[1]['proposed_refinement'] is True
    assert all(row['guidance'] != 'Candidate-specific recognition refinement.' for row in organisation)
    assert all(not row['proposed_refinement'] for row in organisation)


def test_published_roadmap_does_not_change_existing_pinned_interview(store, monkeypatch):
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    adapter = SimpleNamespace(methodology_store=store, provider=None)
    original = store.save(default_config(), BASELINE)
    pinned = SimpleNamespace(synthetic=True, architecture_v2=True, inference_configuration={})
    pin(adapter, pinned, original, True)
    revised = store.get(original)
    revised['roadmaps']['technical']['stages'][2]['purpose'] = 'Approved stage refinement.'
    candidate = store.save(revised, original)
    store.activate(candidate, BASELINE, checked_profiles=PROFILES)
    assert config_for(adapter, pinned)['roadmaps']['technical']['stages'][2]['purpose'] != 'Approved stage refinement.'


def test_retrospective_coverage_uses_pinned_roadmap_and_does_not_infer_added_objective_coverage(store):
    cfg = default_config()
    stages = cfg['roadmaps']['citizen']['stages']
    stages[1]['objectives'] = ['A newly edited objective with no registered evidence crosswalk.']
    stages.append({'id':'proposed_stage','name':'Proposed stage','purpose':'New exploration.',
        'objectives':['A capability not in the registered ledger.'],'indicative_questions':[],
        'conditional_probes':[],'topics':[],'progression_guidance':'','safeguards':[],
        'readiness_anchors':[],'source':{'document':'FN researcher proposal','sha256':'',
        'locator':'Versioned draft; not part of the registered examples','origin':'proposed_refinement'},
        'source_references':[],'proposed':True})
    version = store.save(cfg, BASELINE)
    class Ledger:
        strategy = 'model_led_fn'
        def export(self, *args, **kwargs):
            return {'stages':[{'id':'recognition','status':'explored','goals':[
                {'id':'drone_recognition','status':'explored','evidence_ids':['e1']}]}]}
    chat = SimpleNamespace(profile='citizen', depth='short', concerns=[], fn=Ledger(), suggestion={},
        assessment_evidence_review={'messages':[{'evidence_id':'e1','disposition':'testimony'}]},
        inference_configuration={'methodology_version':version}, stage='conversation', messages=[],
        respondent_messages=lambda:[], active_evidence=lambda:[], question_feedback=[] ,
        participant_review_completed=False)
    result = preview_status(chat, store)['methodological_coverage']
    assert result['methodology_version'] == version
    edited = next(row for row in result['stages'] if row['id']=='recognition')
    added = next(row for row in result['stages'] if row['id']=='proposed_stage')
    assert edited['status'] == 'not mapped to registered evidence ledger'
    assert edited['grounded_evidence_ids'] == []
    assert added['status'] == 'not mapped to registered evidence ledger'
    assert added['explored_capabilities'] == []
    assert added['unexamined_aspects'] == ['A capability not in the registered ledger.']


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


def test_preview_intent_and_methodology_version_restore_from_session_snapshot(store, monkeypatch):
    from iam_sra.api.session_repository import encode, restore
    from iam_sra.chat_session import ChatSession
    from iam_sra.natural_turn import VERSION
    from indicator_fixtures import bank
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    adapter=SimpleNamespace(methodology_store=store,provider=SimpleNamespace(name='mock'))
    version=store.save(default_config(),BASELINE)
    def make_chat():
        chat=ChatSession(bank(),depth='extended',synthetic=True)
        chat.architecture_v2=True
        chat.fn.strategy='model_led_fn'
        chat.inference_configuration.update(fn_interview_strategy='model_led_fn',
            interviewer_prompt=VERSION,provider_mode='mock')
        pin(adapter,chat,version,True)
        return chat
    original=make_chat()
    original.inference_configuration.update(methodology_intended_profile='citizen',methodology_intended_depth='extended')
    body=encode(original,generation=0,receipts=[],pending=None,preview=None,retry=None)
    restored=make_chat()
    restore(restored,body)
    assert restored.inference_configuration['methodology_version']==version
    assert restored.inference_configuration['methodology_preview'] is True
    assert restored.inference_configuration['methodology_intended_profile']=='citizen'
    assert restored.inference_configuration['methodology_intended_depth']=='extended'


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
