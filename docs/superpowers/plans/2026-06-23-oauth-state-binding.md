# OAuth State Binding Fix — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sacar la identidad (`chat_id`) y el secreto de PKCE (`code_verifier`) del navegador, moviéndolos a una tabla `oauth_flows` server-side indexada por un token opaco de un solo uso.

**Architecture:** El bot (proceso Telegram) emite un token aleatorio ligado al `chat_id` autenticado y lo guarda en Supabase. El servidor OAuth (FastAPI) resuelve el `chat_id` y el `code_verifier` desde esa fila, usa el token como `state`, y borra la fila al consumirla. Bot y servidor solo comparten la base de Supabase.

**Tech Stack:** Python 3, FastAPI, python-telegram-bot, supabase-py, google-auth-oauthlib. Tests con pytest + pytest-asyncio + FastAPI TestClient.

## Global Constraints

- No agregar dependencias de runtime nuevas: `secrets` es stdlib. Las únicas deps nuevas son de desarrollo (pytest, pytest-asyncio).
- Mantener el patrón RLS + policy service-role existente en `schema.sql`.
- TTL de los flujos OAuth = 15 minutos.
- Copy visible al usuario en español rioplatense.
- El token se genera con `secrets.token_urlsafe(32)` y cumple doble rol: link-token y `state` de OAuth.

---

### Task 1: Tabla `oauth_flows` en el esquema

**Files:**
- Modify: `schema.sql` (append al final)

**Interfaces:**
- Consumes: nada.
- Produces: tabla `public.oauth_flows(token TEXT PK, chat_id BIGINT NOT NULL, code_verifier TEXT, created_at TIMESTAMPTZ DEFAULT NOW())` disponible para los helpers de `database.py`.

- [ ] **Step 1: Agregar la definición de la tabla**

Append al final de `schema.sql`:

```sql

-- ── OAuth flows ─────────────────────────────────────────────────────────────
-- Estado efímero del flujo OAuth. El bot inserta una fila con un token opaco
-- ligado al chat_id; el servidor la consume y la borra (uso único).
CREATE TABLE IF NOT EXISTS public.oauth_flows (
    token         TEXT          PRIMARY KEY,
    chat_id       BIGINT        NOT NULL,
    code_verifier TEXT,
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);

ALTER TABLE public.oauth_flows ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role full access oauth_flows"
    ON public.oauth_flows
    FOR ALL
    USING (true)
    WITH CHECK (true);
```

- [ ] **Step 2: Verificar visualmente**

Confirmar que el bloque quedó al final de `schema.sql` y replica el patrón RLS de la tabla `usuarios`. (La migración se aplica manualmente en el SQL Editor de Supabase; no hay test automático.)

- [ ] **Step 3: Commit**

```bash
git add schema.sql
git commit -m "Add oauth_flows table for server-side OAuth state"
```

---

### Task 2: Helpers de `oauth_flows` en `database.py`

**Files:**
- Modify: `database.py` (import `secrets`; agregar 4 funciones al final)
- Create: `requirements-dev.txt`
- Create: `pytest.ini`
- Test: `tests/test_database_oauth.py`

**Interfaces:**
- Consumes: `get_supabase()` (ya existe en `database.py`); tabla `oauth_flows` (Task 1).
- Produces:
  - `async def create_oauth_flow(chat_id: int) -> str` — inserta fila y devuelve el `token`.
  - `async def get_oauth_flow(token: str) -> dict | None` — fila por token o `None`.
  - `async def set_oauth_flow_verifier(token: str, code_verifier: str) -> None`
  - `async def delete_oauth_flow(token: str) -> None`

- [ ] **Step 1: Crear dependencias de desarrollo y config de pytest**

Create `requirements-dev.txt`:

```
pytest
pytest-asyncio
```

Create `pytest.ini`:

```ini
[pytest]
asyncio_mode = auto
testpaths = tests
```

Instalar: `pip install -r requirements-dev.txt`

- [ ] **Step 2: Escribir los tests que fallan**

Create `tests/test_database_oauth.py`:

```python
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
```

- [ ] **Step 3: Correr los tests y verificar que fallan**

Run: `pytest tests/test_database_oauth.py -v`
Expected: FAIL con `AttributeError: module 'database' has no attribute 'create_oauth_flow'`.

- [ ] **Step 4: Implementar los helpers**

En `database.py`, cambiar el import del tope:

```python
import os
import logging
import secrets
from datetime import datetime, timezone
```

Agregar al final del archivo:

```python


async def create_oauth_flow(chat_id: int) -> str:
    token = secrets.token_urlsafe(32)
    get_supabase().table("oauth_flows").insert(
        {
            "token": token,
            "chat_id": chat_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    ).execute()
    return token


async def get_oauth_flow(token: str) -> dict | None:
    try:
        result = (
            get_supabase().table("oauth_flows").select("*").eq("token", token).execute()
        )
        return result.data[0] if result.data else None
    except Exception as e:
        logger.error(f"Error getting oauth flow: {e}")
        return None


async def set_oauth_flow_verifier(token: str, code_verifier: str) -> None:
    get_supabase().table("oauth_flows").update(
        {"code_verifier": code_verifier}
    ).eq("token", token).execute()


async def delete_oauth_flow(token: str) -> None:
    get_supabase().table("oauth_flows").delete().eq("token", token).execute()
```

- [ ] **Step 5: Correr los tests y verificar que pasan**

Run: `pytest tests/test_database_oauth.py -v`
Expected: PASS (4 passed).

- [ ] **Step 6: Commit**

```bash
git add database.py requirements-dev.txt pytest.ini tests/test_database_oauth.py
git commit -m "Add oauth_flows DB helpers with mocked unit tests"
```

---

### Task 3: Reescribir endpoints OAuth en `server.py`

**Files:**
- Modify: `server.py` (imports, constante TTL, helper `_flow_expired`, `oauth_start`, `oauth_callback`)
- Test: `tests/test_server_oauth.py`

**Interfaces:**
- Consumes: `get_oauth_flow`, `set_oauth_flow_verifier`, `delete_oauth_flow` (Task 2); `update_user_tokens`, `update_user_sheet_id` (ya existen).
- Produces: `GET /oauth/start?token=<token>` (302 a Google o 400) y `GET /oauth/callback?code=&state=<token>` (200/400/500).

- [ ] **Step 1: Escribir los tests que fallan**

Create `tests/test_server_oauth.py`:

```python
from fastapi.testclient import TestClient

import server


def test_oauth_start_unknown_token_returns_400(monkeypatch):
    async def fake_get(token):
        return None

    monkeypatch.setattr(server, "get_oauth_flow", fake_get)
    client = TestClient(server.app)
    resp = client.get("/oauth/start?token=nope")
    assert resp.status_code == 400


def test_oauth_callback_unknown_state_returns_400(monkeypatch):
    async def fake_get(token):
        return None

    monkeypatch.setattr(server, "get_oauth_flow", fake_get)
    client = TestClient(server.app)
    resp = client.get("/oauth/callback?code=x&state=nope")
    assert resp.status_code == 400


def test_oauth_callback_missing_params_returns_400():
    client = TestClient(server.app)
    resp = client.get("/oauth/callback")
    assert resp.status_code == 400
```

- [ ] **Step 2: Correr los tests y verificar que fallan**

Run: `pytest tests/test_server_oauth.py -v`
Expected: FAIL — `test_oauth_start_unknown_token_returns_400` da 422 (el endpoint actual exige `chat_id: int`), no 400.

- [ ] **Step 3: Actualizar imports y agregar constante + helper**

En `server.py`, reemplazar el import de `database`:

```python
from database import (
    delete_oauth_flow,
    get_oauth_flow,
    set_oauth_flow_verifier,
    update_user_sheet_id,
    update_user_tokens,
)
```

Agregar `timedelta` al import de datetime (al tope del archivo, junto a los demás imports):

```python
from datetime import datetime, timezone, timedelta
```

Agregar la constante después de `SCOPES = [...]`:

```python
OAUTH_FLOW_TTL = timedelta(minutes=15)
```

Agregar el helper de expiración (cerca de `_make_code_challenge`):

```python
def _flow_expired(flow_row: dict) -> bool:
    created = datetime.fromisoformat(flow_row["created_at"])
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - created > OAUTH_FLOW_TTL
```

- [ ] **Step 4: Reescribir `oauth_start`**

Reemplazar la función `oauth_start` completa por:

```python
@app.get("/oauth/start")
async def oauth_start(token: str):
    flow_row = await get_oauth_flow(token)
    if not flow_row or _flow_expired(flow_row):
        if flow_row:
            await delete_oauth_flow(token)
        return HTMLResponse(
            _ERROR_HTML.format(
                message="Link inválido o expirado. Pedí uno nuevo desde Telegram."
            ),
            status_code=400,
        )

    code_verifier = _make_code_verifier()
    code_challenge = _make_code_challenge(code_verifier)
    await set_oauth_flow_verifier(token, code_verifier)

    flow = _build_flow()
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        state=token,
        prompt="consent",
        code_challenge=code_challenge,
        code_challenge_method="S256",
    )
    return RedirectResponse(auth_url)
```

- [ ] **Step 5: Reescribir `oauth_callback`**

Reemplazar el bloque inicial de `oauth_callback` (desde la lectura de `code`/`state` hasta justo antes de `loop = asyncio.get_running_loop()`) por:

```python
@app.get("/oauth/callback")
async def oauth_callback(request: Request):
    code = request.query_params.get("code")
    state = request.query_params.get("state")

    if not code or not state:
        return HTMLResponse(
            _ERROR_HTML.format(message="Faltan parámetros en la respuesta de Google."),
            status_code=400,
        )

    flow_row = await get_oauth_flow(state)
    if not flow_row or not flow_row.get("code_verifier") or _flow_expired(flow_row):
        if flow_row:
            await delete_oauth_flow(state)
        return HTMLResponse(
            _ERROR_HTML.format(message="Estado inválido o expirado. Pedí el link de nuevo."),
            status_code=400,
        )

    chat_id = flow_row["chat_id"]
    code_verifier = flow_row["code_verifier"]
    await delete_oauth_flow(state)  # uso único
```

El resto de `oauth_callback` (intercambio de token con `code_verifier`, userinfo, `update_user_tokens`, creación de la Sheet, notificación a Telegram, `return HTMLResponse(_SUCCESS_HTML)`) queda **sin cambios**. Verificar que ya no queda ninguna referencia a `state.split(":", 1)` ni a `int(chat_id_str)`.

- [ ] **Step 6: Correr los tests y verificar que pasan**

Run: `pytest tests/test_server_oauth.py -v`
Expected: PASS (3 passed).

- [ ] **Step 7: Commit**

```bash
git add server.py tests/test_server_oauth.py
git commit -m "Resolve OAuth identity from server-side token, drop chat_id from state"
```

---

### Task 4: Emitir el token desde el bot (`bot.py`)

**Files:**
- Modify: `bot.py` (import, helper `_make_oauth_url`, dos reemplazos de URL)
- Test: `tests/test_bot_oauth_url.py`

**Interfaces:**
- Consumes: `create_oauth_flow(chat_id) -> str` (Task 2); `BASE_URL` (ya existe en `bot.py`).
- Produces: `async def _make_oauth_url(chat_id: int) -> str` que devuelve `{BASE_URL}/oauth/start?token=<token>`.

- [ ] **Step 1: Escribir el test que falla**

Create `tests/test_bot_oauth_url.py`:

```python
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
```

- [ ] **Step 2: Correr el test y verificar que falla**

Run: `pytest tests/test_bot_oauth_url.py -v`
Expected: FAIL — `AttributeError: module 'bot' has no attribute 'create_oauth_flow'` (o `_make_oauth_url`).

- [ ] **Step 3: Actualizar el import de `database`**

En `bot.py`, cambiar:

```python
from database import create_user, get_user
```

por:

```python
from database import create_oauth_flow, create_user, get_user
```

- [ ] **Step 4: Agregar el helper `_make_oauth_url`**

Agregar (por ejemplo justo antes de `async def handle_message`):

```python
async def _make_oauth_url(chat_id: int) -> str:
    token = await create_oauth_flow(chat_id)
    return f"{BASE_URL}/oauth/start?token={token}"
```

- [ ] **Step 5: Reemplazar las dos construcciones de URL**

En `handle_message` (rama sin `access_token`), reemplazar:

```python
        oauth_url = f"{BASE_URL}/oauth/start?chat_id={chat_id}"
```

por:

```python
        oauth_url = await _make_oauth_url(chat_id)
```

En `_start_onboarding`, reemplazar:

```python
    oauth_url = f"{BASE_URL}/oauth/start?chat_id={chat_id}"
```

por:

```python
    oauth_url = await _make_oauth_url(chat_id)
```

Verificar con `grep -n "oauth/start?chat_id" bot.py` que no queda ninguna ocurrencia.

- [ ] **Step 6: Correr el test y verificar que pasa**

Run: `pytest tests/test_bot_oauth_url.py -v`
Expected: PASS (1 passed).

- [ ] **Step 7: Correr toda la suite**

Run: `pytest -v`
Expected: PASS (8 passed en total).

- [ ] **Step 8: Commit**

```bash
git add bot.py tests/test_bot_oauth_url.py
git commit -m "Issue opaque OAuth token from bot instead of chat_id in URL"
```

---

## Verificación manual de integración (post-implementación)

Tras aplicar `schema.sql` en Supabase y desplegar:

1. **Camino feliz:** `/start` en Telegram → seguir el link → consentir en Google → confirmar que llega la notificación "Cuenta conectada" al chat correcto y que la fila en `oauth_flows` desapareció.
2. **Negativo:** abrir `…/oauth/start?token=inexistente` → HTML 400. Reusar un link ya consumido → HTML 400.
3. **Regresión variante B:** intentar `…/oauth/start?token=<token-de-otro-chat>` no es posible sin poseer ese token; confirmar que ya no existe `?chat_id=` en ningún link emitido.

## Riesgo residual

La variante A (phishing para vincular el Google de la víctima al chat del atacante) queda abierta por diseño (ver spec). Mitigación futura opcional: pre-vincular el email esperado y rechazar en el callback si no coincide.
