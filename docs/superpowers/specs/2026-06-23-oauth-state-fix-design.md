# Fix de seguridad OAuth: binding con token opaco + state server-side

Fecha: 2026-06-23

## Contexto y problema

El bot (`bot.py`, proceso de polling de Telegram) y el servidor OAuth
(`server.py`, FastAPI) son dos procesos separados que solo comparten la base de
datos de Supabase. El flujo OAuth actual tiene dos vulnerabilidades:

- **Vuln 1 — Account-linking / falta de validación de `state` (HIGH).**
  `/oauth/start` recibe `chat_id` como query param arbitrario y lo incrusta crudo
  en el `state` (`state = f"{chat_id}:{code_verifier}"`). `/oauth/callback`
  vuelve a leer ese `chat_id` del `state` y asocia los tokens de Google a esa
  fila, sin verificar nada server-side. El `chat_id` es totalmente controlable
  por el atacante. Habilita:
  - **Variante A (phishing / robo de datos):** el atacante usa su propio
    `chat_id` en el link, la víctima autoriza su Google y los tokens caen en la
    cuenta del atacante.
  - **Variante B (secuestro de conexión):** conociendo el `chat_id` de la
    víctima, el atacante inicia un flujo para ese `chat_id` y conecta su propio
    Google, redirigiendo la actividad futura de la víctima a su Drive/Calendar.
    Confirmada como práctica (los `user_id` de Telegram se obtienen sin esfuerzo
    a través de grupos compartidos o bots de ID).

- **Vuln 2 — `code_verifier` de PKCE expuesto en el navegador (MEDIUM).**
  El `code_verifier` viaja dentro del `state` por la URL del navegador, hacia
  Google y de vuelta al callback, anulando la protección de PKCE.

## Alcance

- **En alcance:** cerrar por completo la variante B y la Vuln 2.
- **Fuera de alcance:** cerrar la variante A. Es un residual inherente al
  account-linking de OAuth que solo se mitiga agregando fricción al onboarding
  (p. ej. pre-vincular el email de Google). Se documenta como riesgo residual.

## Diseño

### Idea central

La identidad (`chat_id`) deja de viajar por el navegador. El bot —que conoce el
`chat_id` real autenticado por Telegram— emite un **token opaco aleatorio de un
solo uso** ligado a ese `chat_id` y almacenado server-side. El servidor resuelve
el `chat_id` a partir del token, nunca de un valor controlable por el cliente.

Un único valor aleatorio (`secrets.token_urlsafe(32)`) cumple dos roles:
1. Token del link que el bot entrega al usuario (`?token=<token>`).
2. Parámetro `state` de OAuth enviado a Google.

Es seguro porque su fuerza viene de ser inadivinable y verificado server-side; el
secreto real de PKCE (`code_verifier`) se guarda en la base y nunca sale al
navegador.

### Tabla nueva: `oauth_flows`

```sql
CREATE TABLE IF NOT EXISTS public.oauth_flows (
    token         TEXT          PRIMARY KEY,   -- aleatorio; link-token y OAuth state
    chat_id       BIGINT        NOT NULL,
    code_verifier TEXT,                        -- null hasta /oauth/start
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);

ALTER TABLE public.oauth_flows ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Service role full access oauth_flows"
    ON public.oauth_flows
    FOR ALL
    USING (true)
    WITH CHECK (true);
```

### Flujo

1. **Bot** → `create_oauth_flow(chat_id)` genera `token = secrets.token_urlsafe(32)`,
   inserta `{token, chat_id, created_at}` y construye `{BASE_URL}/oauth/start?token=<token>`.
2. **`GET /oauth/start?token=T`** → busca la fila por `token`. Si no existe o
   pasó el TTL → HTML 400. Genera `code_verifier` + `code_challenge`, los guarda
   con `set_oauth_flow_verifier(T, code_verifier)`, y redirige a Google con
   `state=T`, `code_challenge_method=S256`.
3. **`GET /oauth/callback?code=…&state=T`** → busca la fila por `token=T`. Si
   falta, no tiene `code_verifier`, o pasó el TTL → HTML 400. Extrae `chat_id` +
   `code_verifier`, **borra la fila (uso único)**, canjea el código y continúa
   igual que hoy: userinfo → `update_user_tokens` → `create_user_sheet` →
   notificación a Telegram.

### Archivos a modificar

- **`schema.sql`** — agregar la tabla `oauth_flows` + RLS + policy.
- **`database.py`** — `import secrets` y 4 helpers:
  - `create_oauth_flow(chat_id: int) -> str`
  - `get_oauth_flow(token: str) -> dict | None`
  - `set_oauth_flow_verifier(token: str, code_verifier: str) -> None`
  - `delete_oauth_flow(token: str) -> None`
- **`bot.py`** — helper async `_make_oauth_url(chat_id)`; reemplazar las dos
  construcciones de URL que hoy usan `?chat_id=` (en la rama "sin access_token"
  de `handle_message` y en `_start_onboarding`); importar `create_oauth_flow`.
- **`server.py`** — reescribir `oauth_start(token: str)` y `oauth_callback`;
  eliminar el parseo `chat_id:verifier` del `state`; agregar constante
  `OAUTH_FLOW_TTL` (15 min); importar los nuevos helpers.

### Manejo de errores y ciclo de vida

- Token inexistente o expirado en `start` o `callback` → HTML 400 con mensaje
  "Link inválido o expirado. Pedí uno nuevo desde Telegram."
- TTL = 15 minutos, definido como constante en `server.py`.
- La fila se borra al consumirse en el callback (uso único). Las filas
  abandonadas (flujos nunca completados) quedan inertes y no son explotables; no
  se implementa job de limpieza (no es relevante para este review).

### Seguridad resultante

- **Variante B: cerrada.** El atacante no puede iniciar un flujo para un
  `chat_id` ajeno porque no posee un token que mapee a él; los tokens solo los
  emite el bot para el chat autenticado por Telegram.
- **Vuln 2: cerrada.** El `code_verifier` vive solo en la base; nunca toca el
  navegador.
- **Variante A: residual documentado.** Mitigación futura opcional:
  pre-vincular el email de Google esperado y rechazar en el callback si la cuenta
  autorizada no coincide.

## Testing

El repositorio no tiene infraestructura de tests y el flujo depende de Supabase y
Google. Verificación propuesta:

- **Manual (camino feliz):** start → consentimiento en Google → callback →
  tokens guardados en `usuarios` → notificación recibida en Telegram.
- **Manual (negativo):** `GET /oauth/start?token=<inexistente>` y
  `GET /oauth/callback?state=<inexistente>` devuelven HTML 400.
- **Opcional:** test unitario de los 4 helpers de `database.py` con un cliente
  Supabase mockeado (no se monta un harness nuevo solo para esto).
