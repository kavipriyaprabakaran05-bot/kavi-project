from app.chat import hits_local_blocklist, reset_rate_limits


def test_multilingual_blocklist():
    # English
    assert hits_local_blocklist("you are an idiot") is True
    assert hits_local_blocklist("what a f*cking shot") is False  # non-exact
    assert hits_local_blocklist("fuck this") is True
    assert hits_local_blocklist("f0ck") is False
    assert hits_local_blocklist("sh1t call") is True
    # Hindi romanised & Devanagari
    assert hits_local_blocklist("kya chutiya bowler hai") is True
    assert hits_local_blocklist("बहनचोद") is True
    # Tamil romanised & Tamil script
    assert hits_local_blocklist("dai punda") is True
    assert hits_local_blocklist("மயிரு") is True
    # Clean messages pass
    assert hits_local_blocklist("What a brilliant cover drive by Kohli!") is False
    assert hits_local_blocklist("IND jeetega!") is False


async def test_chat_rate_limit_moderation_and_escaping(app_client, fake_db):
    reset_rate_limits()
    _, client = app_client

    signup = await client.post(
        "/api/auth/signup",
        json={"email": "chatter@example.com", "password": "password123", "name": "Ravi"},
    )
    headers = {"Authorization": f"Bearer {signup.json()['token']}"}

    # Unauthenticated chat rejected.
    assert (await client.post("/api/matches/demo/chat", json={"text": "hi"})).status_code == 401

    # Abusive message returns 422 (first message, before hitting rate limit).
    abuse = await client.post(
        "/api/matches/demo/chat",
        json={"text": "you are an idiot"},
        headers=headers,
    )
    assert abuse.status_code == 422

    # XSS text is escaped when stored and returned.
    xss = await client.post(
        "/api/matches/demo/chat",
        json={"text": "<script>alert(1)</script>"},
        headers=headers,
    )
    assert xss.status_code == 201
    assert "<script>" not in xss.json()["message"]["text"]
    assert "&lt;script&gt;" in xss.json()["message"]["text"]

    # Wait: the abusive attempt already counted as 1 of 5 in the 10s window -> 3 more succeed (total 5).
    for i in range(3):
        r = await client.post(
            "/api/matches/demo/chat",
            json={"text": f"Go India #{i}!"},
            headers=headers,
        )
        assert r.status_code == 201

    # 6th message within 10 seconds returns 429!
    sixth = await client.post(
        "/api/matches/demo/chat",
        json={"text": "Too fast!"},
        headers=headers,
    )
    assert sixth.status_code == 429

    # History endpoint returns stored clean messages (oldest first).
    hist = await client.get("/api/matches/demo/chat")
    assert hist.status_code == 200
    assert len(hist.json()["messages"]) == 4
    assert "&lt;script&gt;" in hist.json()["messages"][0]["text"]
