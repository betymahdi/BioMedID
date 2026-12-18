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
-- Liée (usecase §3.a) à : case_id + agent désigné + hôpital + finalité.
-- Cycle de vie (usecase §3.a) : pending | active | consumed | expired | revoked.
CREATE TABLE IF NOT EXISTS search_authorizations (
    authorization_id TEXT PRIMARY KEY,
    case_id          TEXT NOT NULL,
    doctor_id        TEXT NOT NULL,
    agent_id         TEXT,                              -- agent des urgences désigné (NULL = non restreint)
    hospital_id      TEXT,                              -- hôpital de l'autorisation (NULL = non restreint)
    purpose          TEXT,                              -- finalité (ex. 'emergency_1n')
    attested_at      REAL,                              -- deux attestations et nouveau TOTP
    medical_reason   TEXT NOT NULL,
    issued_at        REAL NOT NULL,
    expires_at       REAL NOT NULL,
    status           TEXT NOT NULL DEFAULT 'active',    -- pending | active | consumed | expired | revoked
    consumed_at      REAL
);
CREATE INDEX IF NOT EXISTS idx_auth_case ON search_authorizations(case_id);

-- Résultat de la recherche 1:N réellement exécutée, enregistré côté SERVEUR
-- (usecase §3.d) : provenance vérifiée de la candidature avant tout accès résumé.
-- Le serveur ne fait pas confiance au client pour la décision ni le candidate_id.
CREATE TABLE IF NOT EXISTS authorized_search_results (
    case_id           TEXT PRIMARY KEY,
    authorization_id  TEXT NOT NULL,
    candidate_id      TEXT,                             -- NULL si non concluant / ambigu
    decision          TEXT NOT NULL,                    -- candidate | inconclusive
    candidate_consent INTEGER NOT NULL DEFAULT 0,       -- 1 si le candidat est une référence active consentante
    recorded_at       REAL NOT NULL
);

-- Accès exceptionnel au résumé médical fictif (seconde décision du médecin).
CREATE TABLE IF NOT EXISTS summary_access_grants (
    grant_id     TEXT PRIMARY KEY,
    authorization_id TEXT,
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
