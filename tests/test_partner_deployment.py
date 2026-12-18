"""No live process, credential or database is used by deployment failure tests."""
import importlib.util
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock, patch, call
import pytest

spec = importlib.util.spec_from_file_location('partner_deployment', Path(__file__).parents[1] / 'scripts/partner_deployment.py')
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


def test_active_interviews_and_pending_jobs_fail_closed():
    env = {'IAM_SRA_SESSION_TTL': '3600', 'IAM_SRA_SESSION_MAX_AGE': '14400'}
    def row(stage, pending=None, created=900, touched=990):
        return ('private-id', created, touched, 1, json.dumps({'state': {'stage': stage}, 'pending': pending}))
    values = [row('conversation'), row('ended'), row('ended', {'job': True}), row('conversation', touched=-3000)]
    assert d.active(values, env, now=1000) == [values[0], values[2]]


def test_dirty_checkout_is_refused():
    with patch.object(d, 'git', return_value=' M unrelated.py'):
        with pytest.raises(RuntimeError, match='Tracked working tree changes'):
            d.clean()


def test_process_identity_mismatch_never_sends_signal():
    with patch.object(d, 'owned', return_value={'launcher_pid': 999}), patch.object(d.os, 'kill') as kill:
        with pytest.raises(RuntimeError, match='identity changed'):
            d.stop({'launcher_pid': 123})
        kill.assert_not_called()


def test_private_files_reject_world_readable_and_symlinks(tmp_path):
    file = tmp_path / 'private.json'
    file.write_text('{}'); file.chmod(0o644)
    with pytest.raises(RuntimeError, match='owner-only'):
        d.private(file)
    file.chmod(0o600); d.private(file)
    link = tmp_path / 'link'; link.symlink_to(file)
    with pytest.raises(RuntimeError, match='owner-only'):
        d.private(link)


def test_failed_health_attempts_previous_code_and_assets_without_replacing_databases():
    source, old = Path('/staged/new'), Path('/staged/old')
    with patch.multiple(d, stop=Mock(), owned=Mock(return_value={'new': True}), compatibility=Mock(),
                        clean=Mock(), git=Mock(), install=Mock(), start=Mock(),
                        health=Mock(side_effect=[RuntimeError('test health failure'), None]),
                        tunnel=Mock(return_value={'stable': True}), write=Mock()):
        with pytest.raises(RuntimeError, match='test health failure'):
            d.activate('new', 'old', source, old, {}, {'stable': True}, {'original': True}, {})
        assert d.install.call_args_list[0].args == (source,)
        assert d.install.call_args_list[1].args == (old,)
        assert d.git.call_args_list[-1].args == ('switch', '--detach', 'old')
        assert d.start.call_count == 2
        d.write.assert_not_called()


def test_automatic_rollback_does_not_stop_candidate_if_previous_code_cannot_restore_database(capsys):
    with patch.multiple(d, stop=Mock(), owned=Mock(return_value={'candidate':True}),
                        compatibility=Mock(side_effect=[None,RuntimeError('reverse restore rejected')]),
                        clean=Mock(), git=Mock(), install=Mock(), start=Mock(),
                        health=Mock(side_effect=RuntimeError('candidate health failure')),
                        tunnel=Mock(return_value={'stable':True}), write=Mock()):
        with pytest.raises(RuntimeError,match='candidate health failure'):
            d.activate('candidate','previous',Path('/candidate'),Path('/previous'),{},
                {'stable':True},{'candidate':True},{'target':'candidate'})
        assert d.stop.call_count==1
        assert not any(item.args[:1]==('switch',) for item in d.git.call_args_list)
        assert d.install.call_args_list==[call(Path('/candidate'))]
        assert 'AUTOMATIC ROLLBACK BLOCKED' in capsys.readouterr().err


def test_success_records_release_only_after_health():
    with patch.multiple(d, stop=Mock(), compatibility=Mock(), clean=Mock(), git=Mock(),
                        install=Mock(), start=Mock(), health=Mock(),
                        tunnel=Mock(return_value={'stable': True}), write=Mock()):
        d.activate('new', 'old', Path('/new'), Path('/old'), {}, {'stable': True}, {}, {'target': 'new'})
        d.stop.assert_called_once()
        d.git.assert_called_once_with('merge', '--ff-only', 'new')
        d.write.assert_called_once_with(d.OPS / 'last-deployment.json', {'target': 'new'})


def test_failed_rotated_release_restores_previous_credentials():
    with patch.multiple(d, stop=Mock(), owned=Mock(return_value={}), compatibility=Mock(),
                        clean=Mock(), git=Mock(), install=Mock(), start=Mock(),
                        apply_configuration=Mock(), health=Mock(side_effect=[RuntimeError('test'), None]),
                        tunnel=Mock(return_value={}), write=Mock()):
        with pytest.raises(RuntimeError):
            d.activate('new', 'old', Path('/new'), Path('/old'), {'config': 'new'}, {}, {}, {},
                       previous_env={'config': 'old'}, previous_keys={'key': 'old'}, keys={'key': 'new'})
        assert d.apply_configuration.call_args_list[0].args == ({'config': 'new'}, {'key': 'new'})
        assert d.apply_configuration.call_args_list[1].args == ({'config': 'old'}, {'key': 'old'})
        assert d.start.call_args_list[-1].args == ({'config': 'old'},)


def test_restoration_program_compiles_and_private_copy_is_removed(tmp_path):
    import sqlite3
    runtime = tmp_path / 'runtime'; runtime.mkdir()
    ops = runtime / 'deployment'; ops.mkdir()
    with sqlite3.connect(runtime / 'sessions.sqlite') as db:
        db.execute('create table sample(value text)')
    def checked_run(args, **kwargs):
        compile(args[2], '<restore-preflight>', 'exec')
        return json.dumps({'restored': 0, 'feedback': 0})
    with patch.multiple(d, OPS=ops, RUNTIME=runtime, run=Mock(side_effect=checked_run), rows=Mock(return_value=[])):
        assert d.compatibility(Path('/source'), {'IAM_SRA_SESSION_TTL':'3600','IAM_SRA_SESSION_MAX_AGE':'14400'})['restored'] == 0
    assert list(ops.iterdir()) == []


def test_recorded_exited_launcher_is_missing_not_identity_mismatch(tmp_path):
    (tmp_path / 'owned-processes.json').write_text(json.dumps({'launcher_pid':999999999,'children':[1,2]}))
    with patch.object(d,'RUNTIME',tmp_path), pytest.raises(FileNotFoundError):
        d.owned()


def test_only_the_reviewed_forward_interviewer_policy_transition_is_allowed():
    checkout=Path(__file__).parents[1]
    def candidate_git(*args):
        return subprocess.check_output(['git',*args],cwd=checkout,text=True).strip()
    with patch.object(d,'git',side_effect=candidate_git):
        base=d.POLICY_TRANSITION_BASE
        target=candidate_git('rev-parse','HEAD')
        forward=d.runtime_compatibility(base,target)
        assert forward['transition']=='fn-natural-turn-3.0.0-to-3.6.0' and forward['direction']=='forward'
        rollback=d.runtime_compatibility(target,base)
    assert rollback['direction']=='rollback' and rollback['database_restore_required_before_switch']


def test_deployment_keeps_the_current_fn_https_origin():
    assert d.ORIGIN=='https://iam-cc-fn.ngrok.app'


def test_clarification_permission_requires_explicit_nonsharing_approval():
    source={'IAM_LLM_PROVIDER':'openai','IAM_HOSTED_USAGE_MODE':'approved_research',
            'IAM_RESEARCH_PROCESSING_APPROVED':'1','IAM_PROVIDER_DATA_SHARING_DISABLED_CONFIRMED':'1',
            'IAM_REMOTE_RESULT_CLARIFICATION_APPROVED':'0'}
    unchanged=d.result_clarification_environment(source)
    assert unchanged['IAM_REMOTE_RESULT_CLARIFICATION_APPROVED']=='0'
    enabled=d.result_clarification_environment(source,confirmed=True)
    assert enabled['IAM_REMOTE_RESULT_CLARIFICATION_APPROVED']=='1'
    assert source['IAM_REMOTE_RESULT_CLARIFICATION_APPROVED']=='0'
    with pytest.raises(RuntimeError,match='provider data-sharing mode'):
        d.result_clarification_environment({**source,'IAM_HOSTED_USAGE_MODE':'complimentary_synthetic'},True)
    with pytest.raises(RuntimeError,match='disabled provider sharing'):
        d.result_clarification_environment({**source,'IAM_PROVIDER_DATA_SHARING_DISABLED_CONFIRMED':'0'},True)


def test_restart_waits_out_transient_port_reuse():
    socket = Mock()
    socket.__enter__ = Mock(return_value=socket)
    socket.__exit__ = Mock(return_value=False)
    socket.bind.side_effect = [OSError('TIME_WAIT'),None,None]
    with patch.object(d.socket,'socket',return_value=socket), patch.object(d.time,'sleep') as sleep:
        d.wait_ports()
        sleep.assert_called_once_with(1)
