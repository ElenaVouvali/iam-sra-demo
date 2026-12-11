"""Synthetic evaluation of the D3.1 draft aggregation proposal."""
from collections import Counter, defaultdict
from statistics import median

from .readiness_bank import PROFILES

SCOPE_FIELDS = {
    'citizen': (),
    'organisational': ('organisation_or_unit', 'responsibilities'),
    'technical': ('technical_object', 'object_version', 'intended_environment'),
}


def aggregate_indicator_results(records, policy):
    if policy.get('mode') != 'synthetic_evaluation':
        return {'policy_version': policy['version'], 'status': 'disabled', 'groups': [], 'cross_profile': []}
    groups = defaultdict(Counter)
    levels = defaultdict(list)
    evidence_units = defaultdict(list)
    exclusions = Counter()
    for record in records:
        profile = record.get('profile')
        scope = record.get('assessment_scope', {})
        eligibility = record.get('aggregation_eligibility', {})
        cohort = (scope.get('city'), scope.get('use_case'), eligibility.get('assessment_round'),
                  record.get('scoring_policy_version'))
        if record.get('withdrawn') or record.get('deleted') or record.get('classification') != 'synthetic':
            exclusions['record_excluded'] += 1
            continue
        if profile not in PROFILES or not all(cohort):
            exclusions['scope_or_round_missing'] += 1
            continue
        object_scope = tuple(scope.get(field) for field in SCOPE_FIELDS[profile])
        if not all(object_scope):
            exclusions['scope_or_round_missing'] += 1
            continue
        respondent = eligibility.get('respondent_key')
        for row in record['indicator_assessments']:
            if row.get('profile') != profile or not row.get('bank_version') or not (row.get('source') or {}).get('sha256'):
                exclusions['indicator_provenance_missing'] += 1
                continue
            key = (*cohort, row['bank_version'], row['source']['sha256'], row['policy_version'],
                   row['indicator_id'], PROFILES[profile], object_scope)
            status = row['status']
            count = groups[key]
            count['record_count'] += 1
            if status == 'not_applicable':
                count['out_of_scope'] += 1
                continue
            if status == 'unavailable':
                count['missing'] += 1
                continue
            if status in {'not_explored', 'insufficient_evidence', 'invalidated'}:
                count['unassessed'] += 1
                continue
            level = row.get('level')
            if not (eligibility.get('eligible') and respondent and eligibility.get('reviewed_revision') == record.get('assessment_revision')
                    and row.get('aggregation_eligible') and status == 'reviewed_accepted'
                    and type(level) is int and 1 <= level <= 9):
                count['ineligible'] += 1
                continue
            evidence_units[key, respondent].append(level)
    for (key, _respondent), values in evidence_units.items():
        # No approved rule selects one of several submissions in the same round.
        if len(values) != 1:
            groups[key]['duplicates'] += len(values)
        else:
            levels[key].extend(values)
            groups[key]['eligible'] += 1
    names = ('city', 'use_case', 'round', 'scoring_policy_version', 'bank_version', 'bank_source_sha256',
             'indicator_policy', 'indicator_id', 'profile', 'assessed_scope')
    rows = []
    for key, counts in sorted(groups.items()):
        values = levels[key]
        count = counts['record_count']
        stats = {k: counts[k] for k in ('eligible', 'missing', 'unassessed', 'out_of_scope', 'ineligible', 'duplicates')}
        rows.append({**dict(zip(names, key)), 'record_count': count, 'counts': stats,
                     'proportions': {k: n/count for k,n in stats.items()},
                     'median': median(values) if values else None,
                     'distribution': dict(sorted(Counter(values).items())), 'representative': False})
    matches = defaultdict(dict)
    if policy.get('scale_alignment') == 'synthetic_same_threshold':
        # The policy must explicitly link the organisation and technical object.
        for key, values in levels.items():
            if not values:
                continue
            *cohort, profile, scope = key
            for link in policy.get('scope_links', []):
                if tuple(link.get('cohort', ())) == tuple(cohort) and tuple(link['scopes'].get(profile, (None,))) == scope:
                    matches[(link['id'], *cohort)][profile] = median(values)
    cross = [{'link_id': key[0], **dict(zip(names[:-2], key[1:])), 'profile_medians': scores,
              'draft_weakest_link': int(min(scores.values()))}
             for key, scores in matches.items() if set(scores) == set(PROFILES.values())]
    return {'policy_version': policy['version'], 'status': 'synthetic_evaluation', 'groups': rows,
            'cross_profile': cross, 'exclusions': dict(exclusions)}
