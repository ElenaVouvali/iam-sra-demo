"""Flask application factory for the IAM-SRA2 conversation API.

Assessment state stays server-side. The signed HttpOnly cookie contains only an
opaque owner nonce and CSRF nonce; it never contains answers or assessments.
"""
import atexit
import json
import os
import secrets
from flask import Flask, Response, jsonify, request, session
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException
from pydantic import ValidationError
from .adapter import ControllerAdapter
from .errors import APIError
from .schemas import API_VERSION, Empty, SessionStart
from .service import AssessmentService
from ..privacy import PrivacyError
from ..assessment import AssessmentError
from ..settings import config as engine_config


class RotatingSessionInterface(SecureCookieSessionInterface):
    """Verify prior cookies while always signing new cookies with the current key."""
    def open_session(self, app, request):
        value=super().open_session(app,request)
        cookie=request.cookies.get(app.config['SESSION_COOKIE_NAME'])
        if cookie and value and value.get('owner'):
            current=URLSafeTimedSerializer(app.secret_key,salt=self.salt,serializer=self.serializer,
                signer_kwargs={'key_derivation':self.key_derivation,'digest_method':self.digest_method})
            try:current.loads(cookie)
            except BadSignature:value.modified=True
        return value

    def get_signing_serializer(self, app):
        if not app.secret_key:
            return None
        keys=list(app.config.get('SECRET_KEY_FALLBACKS') or ())
        keys.append(app.secret_key)  # itsdangerous signs with the last key.
        return URLSafeTimedSerializer(keys, salt=self.salt, serializer=self.serializer,
            signer_kwargs={'key_derivation':self.key_derivation,'digest_method':self.digest_method})


def create_app(config=None, *, service=None):
    app = Flask(__name__)
    origin_port = os.getenv('IAM_SRA_UI_PORT', '5001')
    prior_cookie_key = os.getenv('IAM_SRA_API_SECRET_FALLBACK')
    app.config.update(
        SECRET_KEY=os.getenv('IAM_SRA_API_SECRET') or secrets.token_hex(32),
        SESSION_COOKIE_NAME='iam_sra_owner', SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Strict', SESSION_COOKIE_SECURE=os.getenv('IAM_SRA_COOKIE_SECURE', '0') == '1',
        SESSION_COOKIE_PATH='/', MAX_CONTENT_LENGTH=160 * 1024,
        ALLOWED_ORIGINS=[value.strip() for value in os.getenv(
            'IAM_SRA_ALLOWED_ORIGINS', f'http://127.0.0.1:{origin_port},http://localhost:{origin_port}').split(',') if value.strip()],
    )
    if prior_cookie_key:
        if len(prior_cookie_key) < 32 or prior_cookie_key == app.config['SECRET_KEY']:
            raise ValueError('The previous API cookie key is invalid.')
        # Verify existing owner cookies during credential rotation. Flask
        # signs every renewed cookie with the new SECRET_KEY, allowing sessions
        # to keep their owner binding without restoring the exposed key as the
        # active signing key.
        app.config['SECRET_KEY_FALLBACKS'] = [prior_cookie_key]
        app.session_interface = RotatingSessionInterface()
    if config:
        app.config.update(config)
    if len(app.config['SECRET_KEY']) < 32:
        raise ValueError('IAM_SRA_API_SECRET must contain at least 32 characters.')
    from ..inference import make_provider
    provider = make_provider() if service is None else None
    adapter = ControllerAdapter(provider=provider)
    if service is None:
        from ..methodology_studio import configured_store
        adapter.methodology_store = configured_store(provider)
    if service is not None and not app.config['TESTING']:
        raise ValueError('Injected assessment services require explicit TESTING configuration.')

    def setting(name, default, maximum):
        value = int(os.getenv(name, str(default)))
        if not 1 <= value <= maximum:
            raise ValueError(f'{name} is outside its supported bounds.')
        return value

    database = os.getenv('IAM_SRA_SESSION_DB') if service is None else None
    if database and not (config or {}).get('SECRET_KEY') and not os.getenv('IAM_SRA_API_SECRET'):
        raise ValueError('Persistent sessions require a stable IAM_SRA_API_SECRET.')
    if database:
        from .session_repository import SessionRepository
        repository = SessionRepository(database)
    else:
        repository = None
    if provider and provider.name in {'openai', 'anthropic'} and len(os.getenv('IAM_SRA_SYNTHETIC_ACCESS_TOKEN', '')) < 32:
        raise ValueError('Hosted synthetic testing requires a separate access token of at least 32 characters.')
    if os.getenv('IAM_CHAT_DEV_TRACE_TOKEN') and os.getenv('IAM_CHAT_DEV_TRACE_TOKEN')==os.getenv('IAM_SRA_SYNTHETIC_ACCESS_TOKEN'):
        raise ValueError('Developer and interview access credentials must differ.')
    manager = service or AssessmentService(
        adapter, capacity=setting('IAM_SRA_MAX_SESSIONS', 64 if provider or repository else 32, 1000),
        repository=repository, workers=setting('IAM_SRA_INFERENCE_WORKERS', 4, 16) if provider else 1,
        queue_size=setting('IAM_SRA_QUEUE_SIZE', 8, 64),
        session_ttl=setting('IAM_SRA_SESSION_TTL', 3600, 86400),
        session_max_age=setting('IAM_SRA_SESSION_MAX_AGE', 14400, 86400),
        job_timeout=setting('IAM_SRA_JOB_TIMEOUT', 600, 1800),
        result_ttl=setting('IAM_SRA_RESULT_TTL', 300, 3600),
        result_capacity=setting('IAM_SRA_MAX_RESULTS', 128, 1000))
    app.extensions['iam_sra'] = manager
    if service is None:
        # Preflight is startup work, outside a browser/proxy request. A missing
        # dependency leaves the API available to explain its readiness failure.
        try:
            manager.adapter.readiness()
        except APIError:
            pass
    atexit.register(manager.close)

    def owner():
        value = session.get('owner')
        if not value:
            raise APIError('csrf', 403)
        return value

    @app.before_request
    def boundary():
        if request.environ.get('wsgi.multiprocess'):
            raise APIError('deployment', 503)
        if (provider and provider.name in {'openai', 'anthropic'} and not session.get('synthetic_access')
                and request.endpoint not in {'export_research_session', 'hosted_usage', 'developer_trace', 'developer_note', 'developer_replay', 'developer_status', 'developer_assessment_retry', 'developer_assessment_permissions', 'developer_assessment_result', 'developer_job'}):
            expected = 'Bearer ' + os.environ['IAM_SRA_SYNTHETIC_ACCESS_TOKEN']
            if not secrets.compare_digest(expected, request.headers.get('Authorization', '')):
                raise APIError('csrf', 403)
            session['synthetic_access'] = True
        if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
            request_origin = request.headers.get('Origin')
            allowed = set(app.config['ALLOWED_ORIGINS']) | {request.host_url.rstrip('/')}
            if (request_origin and request_origin not in allowed
                    or request.headers.get('Sec-Fetch-Site') == 'cross-site'):
                raise APIError('origin', 403)
            if request.endpoint!='developer_assessment_retry':
                expected = session.get('csrf')
                supplied = request.headers.get('X-CSRF-Token', '')
                if not expected or not secrets.compare_digest(expected, supplied):
                    raise APIError('csrf', 403)
            if request.method != 'DELETE' and not request.is_json:
                raise APIError('invalid_request', 415)

    @app.after_request
    def response_headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Pragma'] = 'no-cache'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-IAM-SRA-API-Version'] = API_VERSION
        return response

    @app.errorhandler(APIError)
    def public_error(exc, original=None):
        sid=(request.view_args or {}).get('sid')
        if sid and session.get('owner'):manager.record_api_attempt(sid,session['owner'],exc.code,exception=original or exc)
        response = jsonify(api_version=API_VERSION, error=exc.public())
        if exc.code in {'capacity', 'queue_full'}:
            response.headers['Retry-After'] = '5'
        return response, exc.status

    @app.errorhandler(PrivacyError)
    def privacy_error(exc):
        return public_error(APIError(exc.code, 503 if exc.code == 'privacy_unavailable' else 422),original=exc)

    @app.errorhandler(AssessmentError)
    def assessment_error(exc):
        code=exc.code if exc.code in {'service_busy','timeout','budget_exhausted'} else 'model_failure'
        return public_error(APIError(code,503),original=exc)

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return public_error(APIError('not_found' if exc.code == 404 else 'invalid_request', exc.code))

    @app.errorhandler(Exception)
    def unexpected_error(exc):
        # Detailed frame metadata is gated and owner-scoped; no messages/locals.
        return public_error(APIError('model_failure', 500),original=exc)

    @app.get('/v1/health')
    def health():
        readiness = manager.adapter.readiness()
        return jsonify(api_version=API_VERSION, status='ready', components=readiness,
                       deployment='single-process-sqlite' if manager.repository else 'single-process-in-memory',
                       inference_lanes=manager.worker_count)

    from ..methodology_studio import register_routes
    register_routes(app, manager, owner)

    @app.get('/v1/inference-status')
    def inference_status():
        return jsonify(inference=inference_view())

    def inference_view():
        configured_provider = getattr(manager.adapter, 'provider', None)
        if configured_provider is not None:
            return {'mode': 'hosted' if configured_provider.name != 'mock' else 'synthetic'}
        from ..model_lifecycle import public_status
        return public_status()

    @app.get('/v1/capabilities')
    def capabilities():
        if 'owner' not in session:
            session['owner'] = secrets.token_hex(32)
            session['csrf'] = secrets.token_hex(32)
        try:
            readiness = {'ready': True, 'components': manager.adapter.readiness()}
        except APIError as exc:
            readiness = {'ready': False, 'error': exc.public()}
        return jsonify(inference=inference_view(), api_version=API_VERSION, application='IAM-SRA', assessment='IAM-SRA2',
                       tool_id='sra-assessment', mode='retrieval_grounded_conversation',
                       engine_version=engine_config('conversation')['version'],
                       synthetic_fixture=manager.adapter.fixture,
                       chat={'available': True, 'saving_enabled': False, 'synthetic_rehearsal': os.getenv('IAM_CHAT_SYNTHETIC_REHEARSAL')=='1', 'rubric_status': 'registered_example_scales_prototype'},
                       csrf_token=session['csrf'], onboarding=manager.adapter.onboarding(),
                       sessions=manager.owned_sessions(session['owner']), readiness=readiness,
                       limitations=['Draft instrument; self-reports are not externally verified.',
                                    'Profile judgments are provisional; this tool does not establish an overall societal SRL.'])

    @app.post('/v1/sessions')
    def create_session():
        try:
            options = SessionStart.model_validate(request.get_json())
        except (ValueError, TypeError):
            raise APIError('invalid_request') from None
        if provider is not None and options.mode != 'chat':
            raise APIError('invalid_action', 409)
        return jsonify(session=manager.create(owner(), **options.model_dump())), 201

    def developer_token():
        token=os.getenv('IAM_CHAT_DEV_TRACE_TOKEN','')
        if (not (app.testing or os.getenv('IAM_CHAT_ENV')=='development') or os.getenv('IAM_CHAT_DEV_TRACE_ENABLED')!='1'
                or len(token)<32):raise APIError('not_found',404)
        if not secrets.compare_digest('Bearer '+token,request.headers.get('Authorization','')):
            raise APIError('csrf',403)

    def developer():
        developer_token()
        owner()  # A developer bearer cannot bootstrap participant ownership.

    @app.get('/v1/dev/status')
    def developer_status():
        developer()
        return jsonify(enabled=True,sessions=manager.owned_sessions(owner(),diagnostics=True))

    @app.get('/v1/dev/sessions/<sid>/trace')
    def developer_trace(sid):
        developer()
        value=manager.developer_trace(sid,owner())
        if request.args.get('format')=='markdown':
            from ..execution_trace import markdown
            return Response(markdown(value),content_type='text/markdown; charset=utf-8')
        return jsonify(trace=value)

    @app.post('/v1/dev/sessions/<sid>/notes')
    def developer_note(sid):
        developer()
        try:manager.developer_note(sid,owner(),request.get_json())
        except (ValueError,TypeError):raise APIError('invalid_request') from None
        return jsonify(saved=True)

    @app.post('/v1/dev/sessions/<sid>/replay')
    def developer_replay(sid):
        developer()
        from ..execution_trace import replay
        value=manager.developer_trace(sid,owner())
        number=(request.get_json() or {}).get('turn_id')
        turn=next((t for t in value['turns'] if t['turn_id']==number),None)
        if turn is None:raise APIError('not_found',404)
        return jsonify(replay=replay(turn))

    @app.post('/v1/dev/sessions/<sid>/assessment-retry')
    def developer_assessment_retry(sid):
        developer_token()
        from .schemas import DeveloperAssessmentRetry
        try:body=DeveloperAssessmentRetry.model_validate(request.get_json())
        except (ValueError,TypeError):raise APIError('invalid_request') from None
        status,value=manager.developer_retry_assessment(sid,body.expected_version,str(body.request_id))
        return jsonify(value),status

    @app.get('/v1/dev/sessions/<sid>/assessment-permissions')
    def developer_assessment_permissions(sid):
        developer_token()
        return jsonify(permissions=manager.developer_assessment_permissions(sid))

    @app.get('/v1/dev/sessions/<sid>/assessment-result')
    def developer_assessment_result(sid):
        developer_token()
        return jsonify(result=manager.developer_assessment_result(sid))

    @app.get('/v1/dev/jobs/<jid>')
    def developer_job(jid):
        developer_token()
        return jsonify(job=manager.developer_job(jid))

    @app.get('/v1/sessions/<sid>')
    def read_session(sid):
        return jsonify(session=manager.read(sid, owner()))

    @app.post('/v1/sessions/<sid>/actions')
    def action(sid):
        status, value = manager.submit(sid, owner(), request.get_json())
        return jsonify(value), status

    @app.get('/v1/jobs/<jid>')
    def read_job(jid):
        return jsonify(job=manager.job(jid, owner()))

    @app.get('/v1/sessions/<sid>/export')
    def export_session(sid):
        format = request.args.get('format', 'json')
        if format not in {'json', 'jsonl'} or set(request.args) - {'format'}:
            raise APIError('invalid_request')
        value = manager.export(sid, owner())
        body = json.dumps(value, ensure_ascii=False, indent=2 if format == 'json' else None,
                          separators=None if format == 'json' else (',', ':')) + '\n'
        response = Response(body, content_type='application/json' if format == 'json' else 'application/x-ndjson')
        response.headers['Content-Disposition'] = f'attachment; filename="iam-sra2.{format}"'
        return response

    def researcher():
        token = os.getenv('IAM_SRA_RESEARCH_EXPORT_TOKEN', '')
        supplied = request.headers.get('Authorization', '')
        if len(token) < 32 or not secrets.compare_digest('Bearer ' + token, supplied):
            raise APIError('not_found', 404)

    @app.get('/v1/research/inference-usage')
    def hosted_usage():
        researcher()
        budget = getattr(provider, 'budget', None)
        if budget is None:
            raise APIError('not_found', 404)
        return jsonify({**budget.snapshot(), 'provider': provider.name, 'model': provider.model,
                        'usage_mode': getattr(provider, 'usage_mode', 'synthetic_private'),
                        'complimentary_allowance_verified': False,
                        'billing_notice': 'Local limits do not establish provider-wide free allowance. Tool charges may apply.'})

    @app.get('/v1/research/sessions/<sid>/export')
    def export_research_session(sid):
        researcher()
        response = jsonify(manager.research_export(sid))
        response.headers['Content-Disposition'] = 'attachment; filename="iam-sraa-research.json"'
        return response

    @app.delete('/v1/sessions/<sid>')
    def end_session(sid):
        try:
            raw_version = request.headers.get('X-Session-Version', '')
            if not raw_version.isdigit():
                raise ValueError()
            version = int(raw_version)
        except ValueError:
            raise APIError('invalid_request') from None
        manager.delete(sid, owner(), version)
        return '', 204

    return app
