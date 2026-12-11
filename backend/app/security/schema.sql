-- Schéma SQLite de la couche sécurité BioMed-ID (partie E2).
-- Ces tables appartiennent à E2 ; E4 possède `patients` et `biometric_references`.
-- Aucune donnée biométrique, image, clé ou secret en clair n'est stockée ici.

-- Comptes du personnel (5 rôles). mfa_secret_encrypted : secret TOTP chiffré.
CREATE TABLE IF NOT EXISTS staff (
    staff_id             TEXT PRIMARY KEY,
    role                 TEXT NOT NULL,
    hospital_id          TEXT NOT NULL DEFAULT 'HOP_DEMO',
    password_hash        TEXT NOT NULL,
    mfa_secret_encrypted BLOB NOT NULL,
    mfa_last_timestep    INTEGER,                      -- dernier pas TOTP accepté (anti-rejeu)
    failed_attempts      INTEGER NOT NULL DEFAULT 0,
    locked_until         REAL,                          -- epoch s ; NULL si non verrouillé
    status               TEXT NOT NULL DEFAULT 'active' -- active | suspended
);

-- Autorisations médicales de recherche 1:N (usage unique, courte durée).
CREATE TABLE IF NOT EXISTS search_authorizations (
    authorization_id TEXT PRIMARY KEY,
    case_id          TEXT NOT NULL,
    doctor_id        TEXT NOT NULL,
    medical_reason   TEXT NOT NULL,
    issued_at        REAL NOT NULL,
    expires_at       REAL NOT NULL,
    status           TEXT NOT NULL DEFAULT 'active',    -- active | consumed | revoked
    consumed_at      REAL
);
CREATE INDEX IF NOT EXISTS idx_auth_case ON search_authorizations(case_id);

-- Accès exceptionnel au résumé médical fictif (seconde décision du médecin).
CREATE TABLE IF NOT EXISTS summary_access_grants (
    grant_id     TEXT PRIMARY KEY,
    case_id      TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    doctor_id    TEXT NOT NULL,
    reason       TEXT NOT NULL,
    granted_at   REAL NOT NULL,
    expires_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_grant_case ON summary_access_grants(case_id);

-- Nonces de requête consommés (hachés SHA-256, jamais en clair) — anti-rejeu.
CREATE TABLE IF NOT EXISTS request_nonces (
    nonce_hash TEXT PRIMARY KEY,
    actor      TEXT,
    expires_at REAL NOT NULL
);

-- Journal d'audit chaîné par HMAC (expurgé, lecture auditeur uniquement).
CREATE TABLE IF NOT EXISTS audit_events (
    event_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp        TEXT NOT NULL,                     -- ISO 8601 UTC
    actor            TEXT NOT NULL,
    role             TEXT NOT NULL,
    action           TEXT NOT NULL,
    object_ref       TEXT,
    outcome          TEXT NOT NULL,
    reason_code      TEXT,
    case_id          TEXT,
    authorization_id TEXT,
    prev_hmac        TEXT NOT NULL,
    hmac             TEXT NOT NULL
);

-- Sessions révoquées (jetons invalidés avant expiration).
CREATE TABLE IF NOT EXISTS revoked_sessions (
    session_id TEXT PRIMARY KEY,
    revoked_at REAL NOT NULL,
    expires_at REAL
);

-- Limitation d'essais par adresse IP (en complément du compteur par compte).
CREATE TABLE IF NOT EXISTS ip_throttle (
    ip              TEXT PRIMARY KEY,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    REAL
);
