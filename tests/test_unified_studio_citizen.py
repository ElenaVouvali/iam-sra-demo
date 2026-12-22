"""The new Studio path has one citizen interview policy, independent of depth."""
import json
from pathlib import Path

from iam_sra.chat_policy import rubric
from iam_sra.fn_interview import methodological_guide, specification
from iam_sra.methodology_studio import (
    BASELINE, LEGACY_BASE_IDENTITIES, StudioStore, default_config, validate_config,
)
from test_architecture_records import SyntheticAdapter, application, new_service
from test_api_integration import Browser


def test_unified_citizen_guide_preserves_both_sources_without_duration_language():
    spec = specification()
    nodes = [question for stage in spec['flows']['citizen_adaptive'] for question in stage['questions']]
    assert not any(question['id'] == 'citizen_duration' for question in nodes)
    assert len(spec['topic_suggestions']['citizen_adaptive']) == len(set(
        spec['topic_suggestions']['citizen_short'] + spec['topic_suggestions']['citizen_extended']))
    assert all(any(ref['key'] == key for stage in spec['flows']['citizen_adaptive']
                   for ref in stage['source_references'])
               for key in ('citizen_short', 'citizen_extended'))
    guide = methodological_guide('citizen', 'adaptive', roadmaps=default_config()['roadmaps'])
    serialized = json.dumps(guide, ensure_ascii=False).casefold()
    for term in ('20min', '35min', '20-minute', '35-minute', 'short depth', 'extended depth',
                 'duration', 'citizen_duration'):
        assert term not in serialized
    assert 'participant’s knowledge' in guide['depth_guidance']
    assert all(stage['id'] != 'citizen_duration' for stage in guide['roadmap'])


def test_new_studio_preview_uses_unified_policy_and_legacy_drafts_remain_readable(tmp_path, monkeypatch):
    monkeypatch.setenv('IAM_CHAT_SYNTHETIC_REHEARSAL', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_ENABLED', '1')
    monkeypatch.setenv('IAM_SRA_STUDIO_TOKEN', 'methodology-studio-test-token-32-characters')
    store = StudioStore(tmp_path / 'private' / 'methodology.sqlite', identity=lambda: 'current-studio-base')
    adapter = SyntheticAdapter(); adapter.methodology_store = store
    manager = new_service(tmp_path, adapter)
    try:
        browser = Browser(application(manager))
        response = browser.client.post('/v1/studio/previews', json={
            'version': BASELINE, 'profile': 'citizen'}, headers={
                'Authorization': 'Bearer methodology-studio-test-token-32-characters',
                'X-CSRF-Token': browser.csrf,
            })
        assert response.status_code == 201, response.json
        chat = manager.records[response.json['session']['id']].engine
        assert chat.depth == 'adaptive'
        assert chat.inference_configuration['studio_unified_citizen'] is True
        assert chat.inference_configuration['methodology_version'] == BASELINE
        assert 'depth' not in response.json['session']['chat']
        assert 'citizen_depth' not in response.json['session']['chat']
        assert response.json['session']['chat']['stage'] == 'conversation'
        introduction = next(row['text'] for row in chat.messages if row.get('act') == 'introduction')
        assert '20-minute' not in introduction and '35-minute' not in introduction
        assert response.json['session']['preview'] is None
        assert 'chat_message' in response.json['session']['allowed_actions']
        assert not any(row.get('response_type') == 'citizen_depth'
                       for row in chat.fn.nodes('citizen', chat.depth))
        chat.profile = 'citizen'
        assert chat._rubric()['source']['document'] == 'SRAA Citizen interview example 35min.pdf'

        # The exact adaptive policy and methodology pin survive a process restore.
        manager.close()
        restored_adapter = SyntheticAdapter(); restored_adapter.methodology_store = store
        restored = new_service(tmp_path, restored_adapter)
        try:
            recovered = restored.records[response.json['session']['id']].engine
            assert recovered.depth == 'adaptive'
            assert recovered.inference_configuration['studio_unified_citizen'] is True
            assert recovered.inference_configuration['methodology_version'] == BASELINE
        finally:
            restored.close()

        # A session created before the Studio flag keeps its historical policy.
        historical = SyntheticAdapter().create_chat('short')
        assert historical.depth == 'short'
        assert historical.view()['depth'] == 'short'
    finally:
        manager.close()


def test_studio_citizen_context_update_skips_historical_depth_prompt():
    from iam_sra.chat_session import ChatSession
    from iam_sra.natural_turn import run_turn
    from test_architecture_records import bank

    chat = ChatSession(bank(), 'adaptive', True)
    chat.architecture_v2 = True
    chat.inference_configuration['studio_unified_citizen'] = True
    class Client:
        _natural_request = {'guide': {}}
        last_metrics = {'generation_calls': 1}
        knowledge_sources = {}
        def natural_turn(self, request, collection=None):
            quote = 'I choose the citizen perspective.'
            return {'reply': 'Thank you. What would you like to discuss?', 'action': 'continue', 'focus': None,
                    'context_update': {'perspective': 'citizen', 'perspective_explicit': True, 'perspective_quote': quote}}

    run_turn(chat, 'I choose the citizen perspective.', Client())
    assert chat.profile == 'citizen'
    assert chat.objective != 'citizen_duration'
    assert not any('short or extended' in row.get('text', '').lower() for row in chat.messages)
    assert chat.respondent_messages()[-1]['text'] == 'I choose the citizen perspective.'


def test_studio_store_accepts_only_the_reviewed_pre_unification_identity(tmp_path):
    prior = next(iter(LEGACY_BASE_IDENTITIES))
    old_store = StudioStore(tmp_path / 'private' / 'methodology.sqlite', identity=lambda: prior)
    cfg = default_config(); cfg['general'] = 'A saved review note remains attached to this version.'
    version = old_store.save(cfg, BASELINE)
    current_store = StudioStore(tmp_path / 'private' / 'methodology.sqlite', identity=lambda: 'new-studio-base')
    assert current_store.get(version)['general'] == cfg['general']
    assert next(row for row in current_store.history()['versions'] if row['id'] == version)['compatible']


def test_legacy_merged_citizen_source_identity_survives_without_relaxing_new_drafts():
    from iam_sra.settings import ROOT
    register = json.loads((ROOT / 'references/chat-source-register.json').read_text(encoding='utf-8'))
    short_source = register['sources']['citizen_short']
    cfg = default_config()
    for stage in cfg['roadmaps']['citizen']['stages']:
        if not stage['proposed']:
            stage['source'] = {'document': short_source['document'], 'sha256': short_source['sha256'],
                               'locator': stage['source']['locator'], 'origin': 'registered_fn_example'}
    assert validate_config(cfg, legacy_base=True)['roadmaps']['citizen'] == cfg['roadmaps']['citizen']
    with __import__('pytest').raises(ValueError, match='Registered stages keep their source identity'):
        validate_config(cfg)


def test_citizen_scale_basis_is_explicit_and_unmodified():
    scales, register = __import__('iam_sra.chat_policy', fromlist=['load_rubrics']).load_rubrics()
    unified = rubric({'generic_scales': {'CRL': [], 'ORL': [], 'TRL': []}, 'source': {}}, 'citizen', 'adaptive')
    assert unified['anchors'] == scales['citizen_extended']
    assert unified['source'] == register['sources']['citizen_extended']
    assert scales['citizen_short'] != scales['citizen_extended']


def test_studio_and_existing_participant_ui_do_not_offer_interview_depth():
    studio = Path('app/src/components/MethodologyStudio.vue').read_text()
    participant = Path('app/src/components/ChatConversation.vue').read_text()
    assert "'Chatbot', 'Version Management'" in studio
    assert 'ChatConversation' in studio and 'studio-version="selectedVersion"' in studio
    assert 'Save &amp; Test' not in studio and 'Lock studio' not in studio
    assert 'Approximate interview depth' not in studio
    assert 'intendedDepth' not in studio
    assert "'/v1/studio/previews'" in Path('app/src/composables/useAssessment.js').read_text()
    assert 'Fictional participant response' not in studio
    assert 'approximately 20-minute pilot estimate' not in participant
    assert '35-minute' not in participant and '20-minute' not in participant


def test_final_studio_navigation_and_chatbot_use_the_selected_version():
    studio = Path('app/src/components/MethodologyStudio.vue').read_text()
    router = Path('app/src/router.js').read_text()
    assessment = Path('app/src/composables/useAssessment.js').read_text()
    expected = "['General Interview Guidelines', 'Interview Workflow', 'Knowledge Base', 'Assessment Methodology', 'Chatbot', 'Version Management']"
    assert expected in studio
    assert "name: 'Design'" in studio and "name: 'Test'" in studio and "name: 'Manage'" in studio
    assert "path: '/configurable', component:" in router
    assert "{ path: '/', redirect: '/configurable' }" in router
    assert "{ path: '/chat', alias: '/iam-sra-fn-review', redirect: '/configurable' }" in router
    assert "{ path: '/methodology', redirect: '/configurable' }" in router
    assert 'studio-version="selectedVersion"' in studio
    assert "? { version: options.studioPreview.version, profile: options.studioPreview.profile }" in assessment
    assert ": { version: options.studioPreview.version }" in assessment
    assert 'Save &amp; Test' not in studio and 'Save draft' not in studio
    assert 'perform(\'chat_message\'' not in studio
    assert 'intendedProfile' not in studio
    assert 'v-if="chatOpen"' in studio
    assert 'Start new interview' in studio and 'Saved interviews' in studio
    chat = Path('app/src/components/ChatConversation.vue').read_text()
    assert "depth: 'adaptive'" not in chat
    assert "{ mode: 'chat', assisted:" in chat
    assert 'methodStage.guidance' in studio
    assert 'config.retrieval_enabled" type="checkbox"' not in studio
    for obsolete in ('IAM-CC</p>', 'The same adaptive Citizen methodology applies', 'Hosted-use approval',
                     '20-minute', '35-minute', 'Citizen scale provenance'):
        assert obsolete not in studio

