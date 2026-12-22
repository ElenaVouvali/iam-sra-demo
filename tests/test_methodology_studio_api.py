"""Shared researcher configuration, publication, rollback, and owner boundaries."""
from copy import deepcopy

import pytest

from iam_sra.methodology_studio import BASELINE, PROFILES, StudioStore, default_config
from test_architecture_records import SyntheticAdapter, application, new_service
from test_api_integration import Browser


STUDIO_HEADERS = {'Authorization': 'Bearer methodology-studio-test-token-32-characters'}


def _studio_request(browser, method, path, *, json=None):
    headers = {**STUDIO_HEADERS}
    if method != 'get':
        headers['X-CSRF-Token'] = browser.csrf
    return getattr(browser.client, method)(path, json=json, headers=headers)


def _make_releasable(manager, session_id, profile):
    record = manager.records[session_id]
    chat = record.engine
    chat.profile = profile
    chat.stage = 'ended'
    chat.participant_review_completed = True
    chat.assessment_evidence_review = {
        'status': 'completed', 'messages': [{'evidence_id': 'synthetic-evidence', 'disposition': 'testimony'}]}
    chat.suggestion = {'status': 'completed', 'scoring_outcome': 'validated_score', 'level': 1, 'gaps': []}


def _review_all_profiles(browser, manager, version):
    session_ids = []
    for profile in PROFILES:
        response = _studio_request(browser, 'post', '/v1/studio/previews', json={
            'version': version, 'profile': profile, 'depth': 'short'})
        assert response.status_code == 201, response.json
        sid = response.json['session']['id']
        _make_releasable(manager, sid, profile)
        session_ids.append(sid)
    return session_ids


def _release(browser, version, expected, *, rollback=False):
    return _studio_request(browser, 'post', '/v1/studio/releases', json={
        'version': version, 'expected_active': expected, 'reviewed': True, 'rollback': rollback})


def test_two_researchers_share_methodology_but_not_interviews_and_versions_pin(tmp_path, monkeypatch):
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_ENABLED', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_TOKEN', STUDIO_HEADERS['Authorization'].removeprefix('Bearer '))

    adapter = SyntheticAdapter()
    store = StudioStore(tmp_path / 'private' / 'methodology.sqlite', identity=lambda: 'api-base-v1')
    adapter.methodology_store = store
    manager = new_service(tmp_path, adapter)
    try:
        app = application(manager)
        researcher_a, researcher_b = Browser(app), Browser(app)

        # Researcher A saves a shared immutable draft. Researcher B can read it,
        # while the release pointer remains unchanged.
        draft_config = deepcopy(default_config())
        draft_config['general'] = 'Explore the participant’s own concerns before offering examples.'
        saved = _studio_request(researcher_a, 'post', '/v1/studio/drafts', json={
            'configuration': draft_config, 'parent': BASELINE})
        assert saved.status_code == 201, saved.json
        first_version = saved.json['version']
        assert store.active() == BASELINE
        loaded = _studio_request(researcher_b, 'get', f'/v1/studio/versions/{first_version}')
        assert loaded.status_code == 200 and loaded.json['configuration']['general'] == draft_config['general']
        assert _studio_request(researcher_b, 'get', '/v1/studio').json['active'] == BASELINE

        # A's transcript and question feedback remain invisible to B, including
        # through the shared Studio evaluation endpoint.
        private_preview = _studio_request(researcher_a, 'post', '/v1/studio/previews', json={
            'version': first_version, 'profile': 'citizen', 'depth': 'short'})
        assert private_preview.status_code == 201
        private_sid = private_preview.json['session']['id']
        private_record = manager.records[private_sid]
        private_record.engine._assistant('A private fictional question?')
        private_record.engine._user('A private fictional interview answer.')
        private_record.engine.question_feedback['m1'] = {
            'question_number': 1, 'text': 'This private interview feedback belongs to Researcher A.'}
        private_record.view = adapter.present(private_record.engine, private_sid, private_record.version)
        owner_view = researcher_a.client.get(f'/v1/sessions/{private_sid}')
        assert owner_view.status_code == 200
        assert 'A private fictional interview answer.' in str(owner_view.json)
        assert 'This private interview feedback belongs to Researcher A.' in str(owner_view.json)
        assert researcher_b.client.get(f'/v1/sessions/{private_sid}').status_code == 404
        b_eval = _studio_request(researcher_b, 'get', '/v1/studio/evaluation')
        assert b_eval.status_code == 200, b_eval.json
        assert private_sid not in {row['session_id'] for row in b_eval.json['previews']}

        # Researcher B supplies eligible retained previews, then publishes.
        _review_all_profiles(researcher_b, manager, first_version)
        published = _release(researcher_b, first_version, BASELINE)
        assert published.status_code == 200, published.json
        assert store.active() == first_version
        existing = researcher_b.new({'mode': 'chat'})
        existing_sid = existing['id']
        assert manager.records[existing_sid].engine.inference_configuration['methodology_version'] == first_version

        # A's second draft stays inactive until B publishes it. The pre-existing
        # session remains pinned to the first released version.
        second_config = deepcopy(store.get(first_version))
        second_config['general'] = 'Let the participant finish their own concerns before offering examples.'
        second = _studio_request(researcher_a, 'post', '/v1/studio/drafts', json={
            'configuration': second_config, 'parent': first_version})
        assert second.status_code == 201, second.json
        second_version = second.json['version']
        assert _studio_request(researcher_b, 'get', f'/v1/studio/versions/{second_version}').status_code == 200
        assert store.active() == first_version
        assert manager.records[existing_sid].engine.inference_configuration['methodology_version'] == first_version

        _review_all_profiles(researcher_b, manager, second_version)
        second_release = _release(researcher_b, second_version, first_version)
        assert second_release.status_code == 200, second_release.json
        newly_created = researcher_b.new({'mode': 'chat'})
        new_sid = newly_created['id']
        assert manager.records[new_sid].engine.inference_configuration['methodology_version'] == second_version
        assert manager.records[existing_sid].engine.inference_configuration['methodology_version'] == first_version

        # Rollback also evaluates retained previews through the shared store and
        # changes only the default for later sessions.
        rolled_back = _release(researcher_b, first_version, second_version, rollback=True)
        assert rolled_back.status_code == 200, rolled_back.json
        after_rollback = researcher_b.new({'mode': 'chat'})
        assert manager.records[after_rollback['id']].engine.inference_configuration['methodology_version'] == first_version
        assert manager.records[existing_sid].engine.inference_configuration['methodology_version'] == first_version
        assert manager.records[new_sid].engine.inference_configuration['methodology_version'] == second_version
    finally:
        manager.close()


def test_studio_preview_starts_without_profile_and_pins_selected_version(tmp_path, monkeypatch):
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_ENABLED', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_TOKEN', STUDIO_HEADERS['Authorization'].removeprefix('Bearer '))
    adapter = SyntheticAdapter()
    store = StudioStore(tmp_path / 'methodology.sqlite', identity=lambda: 'preview-base-v1')
    adapter.methodology_store = store
    manager = new_service(tmp_path, adapter)
    try:
        browser = Browser(application(manager))
        config = deepcopy(default_config())
        config['roadmaps']['citizen']['stages'][1]['guidance'] = 'Explore the resident’s own experience in detail.'
        saved = _studio_request(browser, 'post', '/v1/studio/drafts', json={'configuration': config, 'parent': BASELINE})
        assert saved.status_code == 201
        version = saved.json['version']

        created = _studio_request(browser, 'post', '/v1/studio/previews', json={'version': version})
        assert created.status_code == 201, created.json
        chat = manager.records[created.json['session']['id']].engine
        assert chat.profile is None
        assert chat.inference_configuration['methodology_version'] == version
        assert chat.inference_configuration.get('methodology_intended_profile') is None
        assert created.json['preview_context']['interview_policy'] == 'unified_adaptive'
    finally:
        manager.close()
