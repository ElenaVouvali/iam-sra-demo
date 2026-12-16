from flask import Flask, session
from http.cookies import SimpleCookie


def test_rotated_cookie_key_preserves_owner_session_and_resigns_with_new_key(monkeypatch):
    old_key = 'previous-session-signing-key-that-was-long-enough'
    new_key = 'replacement-session-signing-key-that-is-also-long'
    old_app = Flask('before-rotation')
    old_app.config['SECRET_KEY'] = old_key
    old_serializer = old_app.session_interface.get_signing_serializer(old_app)
    cookie = old_serializer.dumps({'owner': 'opaque-owner-nonce', 'csrf': 'opaque-csrf-nonce'})

    monkeypatch.setenv('IAM_SRA_API_SECRET', new_key)
    monkeypatch.setenv('IAM_SRA_API_SECRET_FALLBACK', old_key)
    from iam_sra.api import create_app
    app = create_app({'TESTING': True})
    serializer = app.session_interface.get_signing_serializer(app)
    restored = serializer.loads(cookie)

    assert restored == {'owner': 'opaque-owner-nonce', 'csrf': 'opaque-csrf-nonce'}
    renewed = serializer.dumps(restored)

    current_only = Flask('after-rotation')
    current_only.config['SECRET_KEY'] = new_key
    assert current_only.session_interface.get_signing_serializer(current_only).loads(renewed) == restored


def test_legacy_owner_cookie_is_resigned_by_first_response():
    from iam_sra.api import RotatingSessionInterface

    old_key = 'previous-session-signing-key-that-was-long-enough'
    new_key = 'replacement-session-signing-key-that-is-also-long'
    before = Flask('before-rotation')
    before.secret_key = old_key
    old_cookie = before.session_interface.get_signing_serializer(before).dumps(
        {'owner': 'opaque-owner-nonce', 'csrf': 'opaque-csrf-nonce'})

    after = Flask('after-rotation')
    after.secret_key = new_key
    after.config['SECRET_KEY_FALLBACKS'] = [old_key]
    after.session_interface = RotatingSessionInterface()

    @after.get('/owner')
    def owner():
        return session['owner']

    client = after.test_client()
    client.set_cookie(after.config['SESSION_COOKIE_NAME'], old_cookie)
    response = client.get('/owner')

    assert response.text == 'opaque-owner-nonce'
    cookies = SimpleCookie();cookies.load(response.headers['Set-Cookie'])
    renewed = cookies[after.config['SESSION_COOKIE_NAME']].value
    current_only = Flask('current-only')
    current_only.secret_key = new_key
    assert current_only.session_interface.get_signing_serializer(current_only).loads(renewed)['owner'] == 'opaque-owner-nonce'
