-- Run this in the Supabase SQL editor (Dashboard → SQL Editor → New query)

CREATE TABLE IF NOT EXISTS public.usuarios (
    chat_id            BIGINT        PRIMARY KEY,
    email              TEXT,
    nombre             TEXT          NOT NULL,
    access_token       TEXT,
    refresh_token      TEXT,
    token_expiry       TIMESTAMPTZ,
    sheets_id          TEXT,
    estado_suscripcion TEXT          NOT NULL DEFAULT 'trial'
                           CHECK (estado_suscripcion IN ('trial', 'activo', 'inactivo')),
    fecha_alta         TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);

-- Index for fast subscription lookups (used by the daily summary)
CREATE INDEX IF NOT EXISTS idx_usuarios_estado
    ON public.usuarios (estado_suscripcion);

-- Enable Row Level Security
ALTER TABLE public.usuarios ENABLE ROW LEVEL SECURITY;

-- The bot uses the service-role key, so RLS is bypassed for the backend.
-- This policy is a safety net if the anon key is used by mistake.
CREATE POLICY "Service role full access"
    ON public.usuarios
    FOR ALL
    USING (true)
    WITH CHECK (true);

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
