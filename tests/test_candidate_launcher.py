import importlib.util
from pathlib import Path

import pytest


spec=importlib.util.spec_from_file_location('observable_launcher',Path(__file__).parents[1]/'scripts/start-observable-assistant.py')
launcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(launcher)


def test_candidate_launcher_reuses_only_an_existing_private_usage_journal(tmp_path):
    runtime=tmp_path/'candidate';runtime.mkdir(mode=0o700)
    journal=tmp_path/'partner-usage.sqlite';journal.write_bytes(b'')
    journal.chmod(0o600)
    limits={'IAM_LLM_TEST_TOKEN_BUDGET':'1000','IAM_LLM_DAILY_TOKEN_LIMIT':'1000',
            'IAM_LLM_MAX_REQUESTS':'10','IAM_LLM_MAX_INTERVIEW_REQUESTS':'5'}
    assert launcher.usage_journal_path(runtime,str(journal),limits)==journal
    assert launcher.usage_journal_path(runtime,None,{})==runtime/'usage.sqlite'
    with pytest.raises(ValueError,match='limits'):
        launcher.usage_journal_path(runtime,str(journal),{})
    public=tmp_path/'public.sqlite';public.write_bytes(b'');public.chmod(0o644)
    with pytest.raises(ValueError,match='owner-only'):
        launcher.usage_journal_path(runtime,str(public),limits)
    link=tmp_path/'journal-link';link.symlink_to(journal)
    with pytest.raises(ValueError,match='regular file'):
        launcher.usage_journal_path(runtime,str(link),limits)
