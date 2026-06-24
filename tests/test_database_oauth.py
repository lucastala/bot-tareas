import database


class FakeChain:
    """Cliente Supabase falso: encadenable, registra llamadas, execute() devuelve result_data."""

    def __init__(self, result_data, recorder):
        self.result_data = result_data
        self.rec = recorder

    def table(self, name):
        self.rec["table"] = name
        return self

    def insert(self, payload):
        self.rec["insert"] = payload
        return self

    def update(self, payload):
        self.rec["update"] = payload
        return self

    def delete(self):
        self.rec["delete"] = True
        return self

    def select(self, *args):
        self.rec["select"] = args
        return self

    def eq(self, col, val):
        self.rec.setdefault("eq", []).append((col, val))
        return self

    def execute(self):
        class R:
            pass

        r = R()
        r.data = self.result_data
        return r


async def test_create_oauth_flow_inserts_and_returns_token(monkeypatch):
    rec = {}
    monkeypatch.setattr(database, "get_supabase", lambda: FakeChain([], rec))
    token = await database.create_oauth_flow(12345)
    assert isinstance(token, str) and len(token) > 20
    assert rec["table"] == "oauth_flows"
    assert rec["insert"]["chat_id"] == 12345
    assert rec["insert"]["token"] == token


async def test_get_oauth_flow_returns_first_row(monkeypatch):
    rec = {}
    row = {"token": "abc", "chat_id": 7, "code_verifier": None}
    monkeypatch.setattr(database, "get_supabase", lambda: FakeChain([row], rec))
    got = await database.get_oauth_flow("abc")
    assert got == row
    assert ("token", "abc") in rec["eq"]


async def test_get_oauth_flow_returns_none_when_empty(monkeypatch):
    monkeypatch.setattr(database, "get_supabase", lambda: FakeChain([], {}))
    assert await database.get_oauth_flow("missing") is None


async def test_delete_oauth_flow_targets_token(monkeypatch):
    rec = {}
    monkeypatch.setattr(database, "get_supabase", lambda: FakeChain([], rec))
    await database.delete_oauth_flow("xyz")
    assert rec["delete"] is True
    assert ("token", "xyz") in rec["eq"]
