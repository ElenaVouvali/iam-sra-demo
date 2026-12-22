"""Per-stage external-processing approvals for final FN assessment.

Source hashes identify the exact registered methodology supplied to a provider;
they do not grant permission by themselves. Each stage also needs its own
operator approval. Provider model-improvement sharing is a separate opt-in.
"""
import os
import json
from hashlib import sha256


STAGE_ENV = {
    'chat_evidence_review': 'IAM_REMOTE_EVIDENCE_REVIEW_APPROVED',
    'chat_profile_match': 'IAM_REMOTE_PROFILE_SCORING_APPROVED',
    'chat_result_clarification': 'IAM_REMOTE_RESULT_CLARIFICATION_APPROVED',
    'fn_indicator_batch': 'IAM_REMOTE_INDICATOR_SCORING_APPROVED',
}
PROFILE_SCORING_ENV = {
    'citizen': 'IAM_REMOTE_CITIZEN_SCORING_APPROVED',
    'organisational': 'IAM_REMOTE_ORGANISATIONAL_SCORING_APPROVED',
    'technical': 'IAM_REMOTE_TECHNICAL_SCORING_APPROVED',
}
SHARED_ENV = {
    'chat_evidence_review': 'IAM_SHARED_EVIDENCE_REVIEW_APPROVED',
    'chat_profile_match': 'IAM_SHARED_PROFILE_SCORING_APPROVED',
    'chat_result_clarification': 'IAM_SHARED_RESULT_CLARIFICATION_APPROVED',
    'fn_indicator_batch': 'IAM_SHARED_INDICATOR_SCORING_APPROVED',
}


def required_source_hashes(chat, stage):
    if stage in {'chat_profile_match','chat_result_clarification'}:
        # A profile is selected during ordinary onboarding. Do not resolve a
        # profile-specific rubric before that choice; the profile assessment
        # remains unavailable until a supported profile has been established.
        if chat.profile not in {'citizen', 'organisational', 'technical'}:
            return []
        key=('citizen_extended' if chat.profile=='citizen' and chat.depth=='adaptive'
             else 'citizen_'+chat.depth) if chat.profile=='citizen' else chat.profile
        source=chat.source_register['sources'][key]
        scale=chat._rubric()
        transmitted={'anchors':[{k:v for k,v in row.items() if k!='source'} for row in scale['anchors']],
                     'guidance':scale['guidance']}
        encoded=json.dumps(transmitted,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        return sorted({source['sha256'],chat.source_register['derived']['sha256'],sha256(encoded).hexdigest()})
    if stage == 'fn_indicator_batch':
        return sorted({value for value in (chat.bank.get('source',{}).get('sha256'),
                                            chat.bank.get('bank_sha256')) if value})
    return []


def stage_permissions(chat, provider):
    """Return effective approval state and exact source IDs for each stage."""
    hosted=provider is not None and provider.name in {'openai','anthropic'}
    approved_hashes={value.strip().lower() for value in
        os.getenv('IAM_REMOTE_SCORING_SOURCE_SHA256','').split(',') if value.strip()}
    sharing=getattr(provider,'usage_mode','')=='complimentary_synthetic'
    result={}
    for stage,approval_env in STAGE_ENV.items():
        hashes=required_source_hashes(chat,stage) if hosted else []
        required_count={'chat_evidence_review':0,'chat_profile_match':3,
                        'chat_result_clarification':3,'fn_indicator_batch':2}[stage]
        hashes_present=(not hosted or
            (len(hashes)==required_count and all(value.lower() in approved_hashes for value in hashes)))
        effective_approval=approval_env
        if stage=='chat_profile_match' and chat.profile in PROFILE_SCORING_ENV:
            effective_approval=PROFILE_SCORING_ENV[chat.profile]
        explicit=(not hosted) or os.getenv(effective_approval)=='1' or (
            stage=='chat_profile_match' and os.getenv(approval_env)=='1')
        if hosted and stage=='chat_result_clarification':
            profile_approval=PROFILE_SCORING_ENV.get(chat.profile)
            explicit=(os.getenv(approval_env)=='1' and profile_approval is not None
                      and os.getenv(profile_approval)=='1')
        shared_ok=not sharing or os.getenv(SHARED_ENV[stage])=='1'
        result[stage]={'allowed':explicit and hashes_present and shared_ok,
            'approval_setting':effective_approval,'explicitly_approved':explicit,
            'required_source_hashes':hashes,'hashes_configured':hashes_present,
            'provider_data_sharing':sharing,
            'sharing_approval_setting':SHARED_ENV[stage] if sharing else None,
            'sharing_explicitly_approved':(os.getenv(SHARED_ENV[stage])=='1') if sharing else False}
    # Transcript review needs no registered private source, but retains its
    # own explicit processing approval. `hashes_configured` is true by design.
    review=result['chat_evidence_review']
    review['required_source_hashes']=[]
    review['hashes_configured']=True
    return result


def configure_clients(chat, clients, provider):
    permissions=stage_permissions(chat,provider)
    # Local, mock and offline clients do not cross the external-processing
    # boundary. Avoid mutating fixture/provider objects that intentionally
    # expose only their callable contract; hosted clients receive the per-stage
    # decisions below.
    if provider is None or provider.name not in {'openai','anthropic'}:
        return permissions
    for name in ('chat','chat_score','indicator'):
        client=clients.get(name)
        if client is not None:
            client.remote_stage_permissions={key:row['allowed'] for key,row in permissions.items()}
            client.remote_permission_details=permissions
            # Compatibility for older audit integrations; stage checks use the
            # exact permission key through remote_permission_for().
            client.remote_scoring_allowed=bool(client.remote_stage_permissions.get('chat_profile_match'))
    return permissions
