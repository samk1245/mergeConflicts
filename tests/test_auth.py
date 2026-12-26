import time


def test_signup_me_logout_login_flow(client):
    # Initially unauthenticated
    r = client.get("/auth/me")
    assert r.status_code == 200
    assert r.json() == {"authenticated": False, "user": None}

    # Sign up sets HttpOnly session cookie and returns public user fields (never password/hash)
    r = client.post("/auth/signup", json={"name": "Alex Rivera", "email": "Alex@Example.com", "password": "strong-password-123"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["authenticated"] is True
    assert body["user"]["name"] == "Alex Rivera"
    assert body["user"]["email"] == "alex@example.com"
    assert "password" not in body["user"] and "password_hash" not in body["user"]
    set_cookie = r.headers.get("set-cookie", "").lower()
    assert "verity_session=" in set_cookie and "httponly" in set_cookie and "samesite=lax" in set_cookie
    assert "max-age=" in set_cookie

    # Duplicate email rejected
    dup = client.post("/auth/signup", json={"name": "Other", "email": "alex@example.com", "password": "another-password-123"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "email_exists"

    # /auth/me reflects active session
    me = client.get("/auth/me")
    assert me.status_code == 200 and me.json()["authenticated"] is True
    assert me.json()["user"]["email"] == "alex@example.com"

    # Logout invalidates session
    out = client.post("/auth/logout")
    assert out.status_code == 200 and out.json()["authenticated"] is False
    assert client.get("/auth/me").json() == {"authenticated": False, "user": None}

    # Wrong password rejected
    bad = client.post("/auth/login", json={"email": "alex@example.com", "password": "wrong-password"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_credentials"

    # Unknown user rejected with same error code
    unk = client.post("/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"})
    assert unk.status_code == 401 and unk.json()["error"]["code"] == "invalid_credentials"

    # Valid login with remember_me=False creates a session cookie (no Max-Age)
    ok_short = client.post("/auth/login", json={"email": "ALEX@example.com", "password": "strong-password-123", "remember_me": False})
    assert ok_short.status_code == 200 and ok_short.json()["authenticated"] is True
    assert "max-age=" not in ok_short.headers.get("set-cookie", "").lower()
    assert client.get("/auth/me").json()["user"]["id"] == body["user"]["id"]

    # Valid login with remember_me=True creates a persistent cookie (with Max-Age)
    ok_long = client.post("/auth/login", json={"email": "alex@example.com", "password": "strong-password-123", "remember_me": True})
    assert ok_long.status_code == 200 and "max-age=" in ok_long.headers.get("set-cookie", "").lower()


def test_auth_validation_and_hashed_storage(client):
    assert client.post("/auth/signup", json={"name": "A", "email": "not-an-email", "password": "strong-password-123"}).status_code == 422
    assert client.post("/auth/signup", json={"name": "A", "email": "a@example.com", "password": "short"}).status_code == 422
    assert client.post("/auth/signup", json={"name": "   ", "email": "a@example.com", "password": "strong-password-123"}).status_code == 422

    r = client.post("/auth/signup", json={"name": "Sam", "email": "sam@example.com", "password": "super-secret-password"})
    assert r.status_code == 201
    token = r.cookies.get("verity_session")
    assert token

    # Verify DB stores Argon2id hash (not plaintext password) and SHA-256 hash (not raw token)
    db = client.app.state.store._db
    pw_hash = db.execute("SELECT password_hash FROM users WHERE email='sam@example.com'").fetchone()[0]
    assert pw_hash.startswith("$argon2") and "super-secret-password" not in pw_hash
    stored_token = db.execute("SELECT token_hash FROM sessions").fetchone()[0]
    assert stored_token != token and len(stored_token) == 64


def test_route_protection_and_redirects(client):
    # Unauthenticated visitor hitting /, /dashboard, or /ui/* gets redirected to /login
    for path in ("/", "/dashboard", "/ui", "/ui/", "/ui/index.html", "/ui/login.html"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302, f"{path} returned {r.status_code}"
        assert r.headers["location"] == "/login"

    # /ui/signup.html redirects to /signup
    r = client.get("/ui/signup.html", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/signup"

    # /login and /signup are separate standalone pages (no dashboard or embedded switch form)
    login_page = client.get("/login", follow_redirects=False)
    assert login_page.status_code == 200
    assert 'id="loginForm"' in login_page.text and 'id="signupForm"' not in login_page.text
    assert 'id="view-home"' not in login_page.text and 'href="/signup"' in login_page.text
    assert login_page.headers.get("cache-control") == "no-store"

    signup_page = client.get("/signup", follow_redirects=False)
    assert signup_page.status_code == 200
    assert 'id="signupForm"' in signup_page.text and 'id="loginForm"' not in signup_page.text
    assert 'id="view-home"' not in signup_page.text and 'href="/login"' in signup_page.text
    assert signup_page.headers.get("cache-control") == "no-store"

    # Static assets required by /login and /signup remain accessible
    assert client.get("/ui/styles.css").status_code == 200
    assert client.get("/ui/auth.js").status_code == 200

    # Register -> now authenticated
    reg = client.post("/auth/signup", json={"name": "Dana", "email": "dana@example.com", "password": "strong-password-123"})
    assert reg.status_code == 201

    # Authenticated user visiting /, /login, /signup, or /ui/ is redirected straight to /dashboard
    for path in ("/", "/login", "/signup", "/ui", "/ui/", "/ui/index.html"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302, f"{path} returned {r.status_code}"
        assert r.headers["location"] == "/dashboard"

    # Authenticated user can open /dashboard; dashboard has no auth forms inside it
    dash = client.get("/dashboard", follow_redirects=False)
    assert dash.status_code == 200
    assert 'id="view-home"' in dash.text
    assert 'id="view-signin"' not in dash.text
    assert 'id="loginForm"' not in dash.text and 'id="signupForm"' not in dash.text
    assert dash.headers.get("cache-control") == "no-store"

    # Expired session is rejected and redirects back to /login
    db = client.app.state.store._db
    db.execute("UPDATE sessions SET expires_at = ?", (time.time() - 10,))
    db.commit()
    assert client.get("/auth/me").json() == {"authenticated": False, "user": None}
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/login"

    # Log back in, then log out -> /dashboard redirects to /login again
    assert client.post("/auth/login", json={"email": "dana@example.com", "password": "strong-password-123"}).status_code == 200
    assert client.get("/dashboard", follow_redirects=False).status_code == 200
    assert client.post("/auth/logout").status_code == 200
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/login"
