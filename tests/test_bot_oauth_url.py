import os

# bot.py instancia el cliente de OpenAI en el import; necesita una key presente.
os.environ.setdefault("OPENAI_API_KEY", "test-key")

import bot


async def test_make_oauth_url_uses_token(monkeypatch):
    async def fake_create(chat_id):
        assert chat_id == 999
        return "TOKEN123"

    monkeypatch.setattr(bot, "create_oauth_flow", fake_create)
    monkeypatch.setattr(bot, "BASE_URL", "https://srv.test")
    url = await bot._make_oauth_url(999)
    assert url == "https://srv.test/oauth/start?token=TOKEN123"
    assert "chat_id=" not in url
