EMAIL = "operator@example.com"
PASSWORD = "correct-horse-battery"


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_register_login_me_flow(client):
    register = client.post(
        "/api/auth/register",
        json={"email": EMAIL, "password": PASSWORD, "full_name": "Test Operator"},
    )
    assert register.status_code == 201
    body = register.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == EMAIL
    assert "hashed_password" not in body["user"]

    login = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == EMAIL
    assert me.json()["full_name"] == "Test Operator"


def test_duplicate_registration_rejected(client):
    response = client.post(
        "/api/auth/register", json={"email": EMAIL, "password": PASSWORD}
    )
    assert response.status_code == 409


def test_wrong_password_rejected(client):
    response = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": "wrong-password"}
    )
    assert response.status_code == 401


def test_overview_requires_auth(client):
    assert client.get("/api/overview").status_code == 401
    assert (
        client.get(
            "/api/overview", headers={"Authorization": "Bearer not-a-token"}
        ).status_code
        == 401
    )


def test_overview_empty_state(client):
    login = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    token = login.json()["access_token"]
    response = client.get(
        "/api/overview", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["services"] == 0
    assert body["incidents"] == 0
    assert body["alerts"] == 0
    assert len(body["modules"]) == 8
