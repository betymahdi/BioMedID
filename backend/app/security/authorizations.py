"""Autorisation médicale de recherche et accès résumé — SEC-13, SEC-14, EF-19.

Corrections du cas d'usage « un seul hôpital, 1:N » (voir docs/CHANGELOG_USECASE.md) :

- **§3.a** L'autorisation est liée à ``case_id`` + **agent désigné** + **hôpital**
  + **finalité** ; elle **expire à 10 min** (``authorization_ttl_seconds``) ; usage
  **unique** ; cycle de vie ``pending | active | consumed | expired | revoked``.
- **§3.b** Elle est consommée **atomiquement** à la **première recherche réellement
  exécutée**, pas avant : ``verify_search_authorization`` (lecture seule) est
  appelée avant le contrôle qualité ; ``consume_search_authorization`` (atomique)
  n'est appelée qu'une fois la capture jugée exploitable. Une capture de mauvaise
  qualité ne consomme donc pas l'autorisation.
- **§3.c** Le **même compte ne peut pas autoriser et capturer** : le médecin ne
  peut pas se désigner lui-même comme agent (en plus de la séparation RBAC
  doctor ≠ emergency_agent).
- **§3.d** Pour le résumé médical, le serveur **ne fait pas confiance au client**
  pour la décision ni pour ``candidate_id`` : le candidat doit **provenir de CE
  dossier** (``authorized_search_results``, provenance vérifiée), consentement
  vérifié, et seul un candidat non ambigu ouvre l'accès.

``verify``/``consume`` vérifient AVANT toute extraction biométrique ; le refus
survient sans jamais appeler le moteur (anti-IDOR : un ``case_id`` /
``authorization_id`` ne vaut que pour lui-même, l'agent désigné et l'hôpital).
"""
from __future__ import annotations

import sqlite3
import time
import uuid

from backend.app.security.audit import AuditAction, AuditLogger
from backend.app.security.config import SecuritySettings
from backend.app.security.errors import (
    AuthorizationAlreadyUsedError,
    AuthorizationError,
    AuthorizationExpiredError,
    InputValidationError,
    LifecycleError,
    MfaRequiredError,
    SearchNotAuthorizedError,
)
from backend.app.security.models import Actor, AuthorizationStatus
from backend.app.security.rbac import Permission, require_permission

DEFAULT_PURPOSE = "emergency_1n"
RESULT_TTL_SECONDS = 24 * 60 * 60  # Durée proposée pour un exercice local.
# Fenêtre de vie d'une DEMANDE (pending) avant approbation : le minuteur strict de
# 10 min (usage unique) ne démarre qu'à l'approbation par le médecin.
REQUEST_TTL_SECONDS = 30 * 60


class SummaryAccessError(AuthorizationError):
    code = "SUMMARY_ACCESS_DENIED"
    http_status = 403


def _require_mfa(actor: Actor) -> None:
    if not actor.mfa_satisfied:
        raise MfaRequiredError("Second facteur requis")


class AuthorizationService:
    """Gestion des autorisations médicales et des accès résumé (SQLite)."""

    def __init__(self, conn: sqlite3.Connection, settings: SecuritySettings, audit: AuditLogger):
        self._conn = conn
        self._settings = settings
        self._audit = audit

    # ------------------------------------------------------------------
    # Décision 1 : autorisation de recherche (médecin)
    # ------------------------------------------------------------------
    def create_search_authorization(
        self, doctor: Actor, case_id: str, medical_reason: str,
        *, agent_id: str, hospital_id: str,
        purpose: str = DEFAULT_PURPOSE, pending: bool = False, attested: bool = False,
        ttl: int | None = None, now: float | None = None,
    ) -> str:
        """Le médecin autorise AVANT toute recherche une recherche 1:N liée à un
        ``case_id``, un **agent désigné**, un **hôpital** et une **finalité**.

        ``agent_id`` et ``hospital_id`` sont **obligatoires** (défense en
        profondeur) : plus de « NULL = non restreint ». ``pending=True`` crée un
        brouillon (``pending``) à confirmer via ``activate_authorization``.
        """
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        _require_mfa(doctor)
        if not isinstance(case_id, str) or not case_id.strip():
            raise InputValidationError("case_id obligatoire")
        if not isinstance(medical_reason, str) or not medical_reason.strip():
            raise InputValidationError("Justification médicale obligatoire")
        if not isinstance(purpose, str) or not purpose.strip():
            raise InputValidationError("Finalité obligatoire")
        # Défense en profondeur : agent désigné et hôpital obligatoires, jamais NULL.
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise InputValidationError("agent_id (agent désigné) obligatoire")
        if not isinstance(hospital_id, str) or not hospital_id.strip():
            raise InputValidationError("hospital_id obligatoire")
        # §3.c : le compte qui autorise ≠ le compte qui capture.
        if agent_id == doctor.staff_id:
            raise AuthorizationError("Le médecin qui autorise ne peut pas être l'agent de capture")
        now = time.time() if now is None else now
        ttl = self._settings.authorization_ttl_seconds if ttl is None else ttl
        if attested:
            ttl = min(600, ttl)
        status = AuthorizationStatus.PENDING.value if pending else AuthorizationStatus.ACTIVE.value
        authorization_id = "AUTH_" + uuid.uuid4().hex
        self._conn.execute(
            "INSERT INTO search_authorizations "
            "(authorization_id, case_id, doctor_id, agent_id, hospital_id, purpose, "
            " medical_reason, issued_at, expires_at, status, attested_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (authorization_id, case_id, doctor.staff_id, agent_id, hospital_id, purpose,
             medical_reason, now, now + ttl, status, now if attested else None),
        )
        self._conn.commit()
        self._audit.record(
            AuditAction.AUTHORIZATION_CREATED, actor=doctor.staff_id, role=doctor.role,
            outcome=status, case_id=case_id, authorization_id=authorization_id,
        )
        return authorization_id

    def activate_authorization(self, doctor: Actor, authorization_id: str, *, now: float | None = None) -> None:
        """Confirme un brouillon ``pending`` → ``active`` (médecin émetteur uniquement)."""
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        _require_mfa(doctor)
        now = time.time() if now is None else now
        cur = self._conn.execute(
            "UPDATE search_authorizations SET status = 'active' "
            "WHERE authorization_id = ? AND doctor_id = ? AND status = 'pending' AND expires_at > ?",
            (authorization_id, doctor.staff_id, now),
        )
        self._conn.commit()
        if cur.rowcount != 1:
            raise SearchNotAuthorizedError("Autorisation non activable")
        self._audit.record(
            AuditAction.AUTHORIZATION_ACTIVATED, actor=doctor.staff_id, role=doctor.role,
            outcome="success", authorization_id=authorization_id,
        )

    def revoke_authorization(self, doctor: Actor, authorization_id: str, *, now: float | None = None) -> None:
        """Annule une autorisation ``pending``/``active`` → ``revoked`` (médecin émetteur)."""
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        _require_mfa(doctor)
        cur = self._conn.execute(
            "UPDATE search_authorizations SET status = 'revoked' "
            "WHERE authorization_id = ? AND doctor_id = ? AND status IN ('pending', 'active')",
            (authorization_id, doctor.staff_id),
        )
        self._conn.commit()
        if cur.rowcount != 1:
            raise SearchNotAuthorizedError("Autorisation non révocable")
        self._audit.record(
            AuditAction.AUTHORIZATION_REVOKED, actor=doctor.staff_id, role=doctor.role,
            outcome="success", authorization_id=authorization_id,
        )

    def revoke_incomplete_authorizations(self, *, now: float | None = None) -> int:
        """Migration de défense en profondeur : révoque (audité) toute autorisation
        ``pending``/``active`` **sans agent_id ou sans hospital_id** (donnée d'une
        version antérieure où ``NULL = non restreint``). Idempotente (ne touche que
        les statuts non terminaux). Renvoie le nombre d'autorisations révoquées.
        """
        now = time.time() if now is None else now
        rows = self._conn.execute(
            "SELECT authorization_id, case_id FROM search_authorizations "
            "WHERE status IN ('pending', 'active') AND (agent_id IS NULL OR hospital_id IS NULL)"
        ).fetchall()
        for row in rows:
            self._conn.execute(
                "UPDATE search_authorizations SET status = 'revoked' WHERE authorization_id = ?",
                (row["authorization_id"],),
            )
            self._audit.record(
                AuditAction.AUTHORIZATION_REVOKED, actor="system-migration", role="system",
                outcome="revoked", reason_code="INCOMPLETE_BINDING",
                case_id=row["case_id"], authorization_id=row["authorization_id"],
            )
        self._conn.commit()
        return len(rows)

    # ------------------------------------------------------------------
    # §2–§4 : flux demande → approbation/refus (sans copier-coller de code)
    # ------------------------------------------------------------------
    def create_authorization_request(
        self, agent: Actor, case_id: str, *, hospital_id: str,
        purpose: str = DEFAULT_PURPOSE, now: float | None = None,
    ) -> str:
        """§2 : à l'ouverture d'un dossier, l'agent crée **automatiquement** une
        **demande** en statut ``pending`` liée au dossier + agent demandeur +
        hôpital. Pas de médecin, pas d'attestation, pas de TOTP : une demande
        ``pending`` ne peut **jamais** être vérifiée/consommée. Son identifiant
        n'est **jamais** renvoyé à l'utilisateur (usage interne serveur).
        """
        require_permission(agent.role, Permission.SEARCH_1N)
        _require_mfa(agent)
        if not isinstance(case_id, str) or not case_id.strip():
            raise InputValidationError("case_id obligatoire")
        if not isinstance(hospital_id, str) or not hospital_id.strip():
            raise InputValidationError("hospital_id obligatoire")
        if hospital_id != agent.hospital_id:
            raise InputValidationError("Hôpital de l'agent incohérent")
        now = time.time() if now is None else now
        # Une seule demande vivante (pending/active) par dossier.
        if self._conn.execute(
            "SELECT 1 FROM search_authorizations WHERE case_id=? AND status IN ('pending','active')",
            (case_id,),
        ).fetchone():
            raise LifecycleError("Une demande d'autorisation existe déjà pour ce dossier")
        authorization_id = "AUTH_" + uuid.uuid4().hex
        # doctor_id / medical_reason : remplis à l'approbation (NOT NULL -> '').
        self._conn.execute(
            "INSERT INTO search_authorizations "
            "(authorization_id, case_id, doctor_id, agent_id, hospital_id, purpose, "
            " medical_reason, issued_at, expires_at, status, attested_at) "
            "VALUES (?, ?, '', ?, ?, ?, '', ?, ?, 'pending', NULL)",
            (authorization_id, case_id, agent.staff_id, hospital_id, purpose,
             now, now + REQUEST_TTL_SECONDS),
        )
        self._conn.commit()
        self._audit.record(
            AuditAction.AUTHORIZATION_REQUESTED, actor=agent.staff_id, role=agent.role,
            outcome="pending", case_id=case_id, authorization_id=authorization_id,
        )
        return authorization_id

    def list_pending_requests(self, doctor: Actor, *, now: float | None = None) -> list[dict]:
        """§3 : demandes ``pending`` de **l'hôpital du médecin** (boîte « À autoriser »).
        N'expose **jamais** ``authorization_id``. Un médecin d'un autre hôpital ne
        voit rien (filtre ``hospital_id``).
        """
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        _require_mfa(doctor)
        now = time.time() if now is None else now
        rows = self._conn.execute(
            "SELECT case_id, agent_id, issued_at FROM search_authorizations "
            "WHERE status='pending' AND hospital_id=? AND expires_at>? ORDER BY issued_at ASC",
            (doctor.hospital_id, now),
        ).fetchall()
        return [{"case_id": r["case_id"], "agent_id": r["agent_id"], "requested_at": r["issued_at"]}
                for r in rows]

    def approve_authorization_request(
        self, doctor: Actor, case_id: str, *, medical_reason: str, attested: bool = True,
        purpose: str = DEFAULT_PURPOSE, ttl: int | None = None, now: float | None = None,
    ) -> str:
        """§3 : le médecin approuve la demande ``pending`` de CE dossier → ``active``.

        Conserve toutes les règles : RBAC ``AUTHORIZE_SEARCH`` + MFA (TOTP frais
        vérifié en amont par le routeur), **deux attestations**, **hôpital du
        médecin**, **séparation agent/médecin**, liaison dossier+agent+hôpital+
        finalité, **expiration 10 min**, usage unique. Transition **atomique**
        (``WHERE status='pending'``) : une demande déjà traitée ne peut être rejouée.
        """
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        _require_mfa(doctor)
        if not isinstance(case_id, str) or not case_id.strip():
            raise InputValidationError("case_id obligatoire")
        if not isinstance(medical_reason, str) or not medical_reason.strip():
            raise InputValidationError("Justification médicale obligatoire")
        if not attested:
            raise InputValidationError("Les deux attestations sont requises")
        now = time.time() if now is None else now
        row = self._conn.execute(
            "SELECT * FROM search_authorizations WHERE case_id=? AND status='pending' AND hospital_id=?",
            (case_id, doctor.hospital_id),
        ).fetchone()
        if row is None:
            self._audit.record(
                AuditAction.SEARCH_REFUSED, actor=doctor.staff_id, role=doctor.role,
                outcome="refused", reason_code="NO_PENDING_REQUEST", case_id=case_id)
            raise SearchNotAuthorizedError("Aucune demande à approuver pour ce dossier")
        # §3.c : le médecin qui autorise ne peut pas être l'agent de capture.
        if row["agent_id"] == doctor.staff_id:
            raise AuthorizationError("Le médecin qui autorise ne peut pas être l'agent de capture")
        authorization_id = row["authorization_id"]
        if row["expires_at"] <= now:
            self._conn.execute(
                "UPDATE search_authorizations SET status='expired' "
                "WHERE authorization_id=? AND status='pending'", (authorization_id,))
            self._conn.commit()
            self._audit.record(
                AuditAction.AUTHORIZATION_EXPIRED, actor=doctor.staff_id, role=doctor.role,
                outcome="refused", case_id=case_id, authorization_id=authorization_id)
            raise AuthorizationExpiredError("Demande expirée")
        ttl = self._settings.authorization_ttl_seconds if ttl is None else ttl
        ttl = min(600, ttl)  # usage unique, 10 min maximum à partir de l'approbation
        cur = self._conn.execute(
            "UPDATE search_authorizations SET status='active', doctor_id=?, medical_reason=?, "
            "purpose=?, attested_at=?, issued_at=?, expires_at=? "
            "WHERE authorization_id=? AND case_id=? AND status='pending'",
            (doctor.staff_id, medical_reason, purpose, now, now, now + ttl, authorization_id, case_id),
        )
        self._conn.commit()
        if cur.rowcount != 1:
            raise AuthorizationAlreadyUsedError("Demande déjà traitée")
        self._audit.record(
            AuditAction.AUTHORIZATION_ACTIVATED, actor=doctor.staff_id, role=doctor.role,
            outcome="active", case_id=case_id, authorization_id=authorization_id,
        )
        return authorization_id

    def refuse_authorization_request(self, doctor: Actor, case_id: str, *, now: float | None = None) -> str:
        """§3 : le médecin **refuse** la demande ``pending`` de CE dossier → ``revoked``.
        Transition atomique (anti-rejeu) ; auditée (``authorization_refused``)."""
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        _require_mfa(doctor)
        now = time.time() if now is None else now
        row = self._conn.execute(
            "SELECT authorization_id FROM search_authorizations "
            "WHERE case_id=? AND status='pending' AND hospital_id=?",
            (case_id, doctor.hospital_id),
        ).fetchone()
        if row is None:
            raise SearchNotAuthorizedError("Aucune demande à refuser pour ce dossier")
        cur = self._conn.execute(
            "UPDATE search_authorizations SET status='revoked' "
            "WHERE authorization_id=? AND status='pending'", (row["authorization_id"],))
        self._conn.commit()
        if cur.rowcount != 1:
            raise AuthorizationAlreadyUsedError("Demande déjà traitée")
        self._audit.record(
            AuditAction.AUTHORIZATION_REFUSED, actor=doctor.staff_id, role=doctor.role,
            outcome="refused", case_id=case_id, authorization_id=row["authorization_id"],
        )
        return row["authorization_id"]

    def case_authorization_status(self, agent: Actor, case_id: str, *, now: float | None = None) -> dict:
        """§4 : statut de l'autorisation du dossier pour **cet agent** (sondage 3 s).
        Lecture seule (ne mute rien) ; n'expose **jamais** ``authorization_id``.
        Renvoie ``status`` (none/pending/active/consumed/revoked/expired) et le
        **temps restant** (secondes) quand la recherche est débloquée (active)."""
        require_permission(agent.role, Permission.SEARCH_1N)
        _require_mfa(agent)
        now = time.time() if now is None else now
        row = self._conn.execute(
            "SELECT status, expires_at FROM search_authorizations "
            "WHERE case_id=? AND agent_id=? AND hospital_id=? ORDER BY issued_at DESC LIMIT 1",
            (case_id, agent.staff_id, agent.hospital_id),
        ).fetchone()
        if row is None:
            return {"status": "none", "remaining_seconds": 0}
        status, remaining = row["status"], 0
        if status == AuthorizationStatus.ACTIVE.value:
            if row["expires_at"] <= now:
                status = AuthorizationStatus.EXPIRED.value
            else:
                remaining = int(row["expires_at"] - now)
        elif status == AuthorizationStatus.PENDING.value and row["expires_at"] <= now:
            status = AuthorizationStatus.EXPIRED.value
        return {"status": status, "remaining_seconds": remaining}

    def active_authorization_for(self, case_id: str, agent: Actor, *, now: float | None = None) -> str | None:
        """§4 : résout **côté serveur** l'autorisation ACTIVE liée à ce dossier +
        cet agent + son hôpital + la finalité + attestée. L'agent ne saisit donc
        jamais d'identifiant. Ne consomme rien ; renvoie ``None`` si aucune."""
        require_permission(agent.role, Permission.SEARCH_1N)
        _require_mfa(agent)
        now = time.time() if now is None else now
        row = self._conn.execute(
            "SELECT authorization_id FROM search_authorizations "
            "WHERE case_id=? AND agent_id=? AND hospital_id=? AND purpose=? "
            "AND status='active' AND attested_at IS NOT NULL AND expires_at>? "
            "ORDER BY issued_at DESC LIMIT 1",
            (case_id, agent.staff_id, agent.hospital_id, DEFAULT_PURPOSE, now),
        ).fetchone()
        return row["authorization_id"] if row else None

    # ------------------------------------------------------------------
    # Contrôles pour l'agent des urgences (RBAC + liaison + cycle de vie)
    # ------------------------------------------------------------------
    def _audit_refuse(self, agent: Actor, case_id: str, authorization_id: str, exc: AuthorizationError):
        self._audit.record(
            AuditAction.SEARCH_REFUSED, actor=agent.staff_id, role=agent.role,
            outcome="refused", reason_code=exc.code, case_id=case_id,
            authorization_id=authorization_id,
        )
        raise exc

    def _load_and_check_binding(self, case_id: str, authorization_id: str, agent: Actor):
        """Charge l'autorisation et vérifie case_id, agent désigné, hôpital et médecin actif.

        Lève (et audite) un refus précis ; sinon renvoie la ligne SQLite.
        """
        row = self._conn.execute(
            "SELECT * FROM search_authorizations WHERE authorization_id = ?", (authorization_id,)
        ).fetchone()
        if row is None or row["case_id"] != case_id:
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Aucune autorisation valide pour ce cas"))
        # Défense en profondeur : agent et hôpital OBLIGATOIRES. Une autorisation
        # dont agent_id ou hospital_id est NULL (ancienne donnée) est refusée.
        if row["agent_id"] is None or row["hospital_id"] is None:
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Autorisation incomplète (agent/hôpital manquant)"))
        # §3.a : agent désigné et hôpital (anti-IDOR).
        if row["agent_id"] != agent.staff_id:
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Agent non désigné pour cette autorisation"))
        if row["hospital_id"] != agent.hospital_id:
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Autorisation d'un autre hôpital"))
        doctor = self._conn.execute(
            "SELECT status FROM staff WHERE staff_id = ?", (row["doctor_id"],)
        ).fetchone()
        if doctor is None or doctor["status"] != "active":
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Médecin émetteur non actif"))
        return row

    def _mark_expired(self, agent: Actor, case_id: str, authorization_id: str) -> None:
        self._conn.execute(
            "UPDATE search_authorizations SET status = 'expired' "
            "WHERE authorization_id = ? AND status = 'active'",
            (authorization_id,),
        )
        self._conn.commit()
        self._audit.record(
            AuditAction.AUTHORIZATION_EXPIRED, actor=agent.staff_id, role=agent.role,
            outcome="refused", case_id=case_id, authorization_id=authorization_id,
        )
        raise AuthorizationExpiredError("Autorisation expirée")

    def verify_search_authorization(
        self, case_id: str, authorization_id: str, agent: Actor, *, now: float | None = None,
    ) -> sqlite3.Row:
        """§3.b : vérifie la validité **sans consommer** (avant le contrôle qualité).

        Permet de refuser tôt (anti-IDOR, expiration, réutilisation) tout en
        laissant l'autorisation intacte si la capture n'est finalement pas
        exploitable.
        """
        require_permission(agent.role, Permission.SEARCH_1N)
        _require_mfa(agent)
        now = time.time() if now is None else now
        row = self._load_and_check_binding(case_id, authorization_id, agent)
        status = row["status"]
        if status == AuthorizationStatus.PENDING.value:
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Autorisation non confirmée"))
        if status in (AuthorizationStatus.CONSUMED.value, AuthorizationStatus.REVOKED.value,
                      AuthorizationStatus.EXPIRED.value):
            self._audit_refuse(agent, case_id, authorization_id,
                               AuthorizationAlreadyUsedError("Autorisation déjà utilisée ou annulée"))
        if row["expires_at"] <= now:
            self._mark_expired(agent, case_id, authorization_id)
        return row

    def consume_search_authorization(
        self, case_id: str, authorization_id: str, agent: Actor, *, now: float | None = None,
    ) -> sqlite3.Row:
        """§3.b : consomme l'autorisation **atomiquement** (usage unique) à la
        première recherche réellement exécutée. Robuste à la concurrence."""
        require_permission(agent.role, Permission.SEARCH_1N)
        _require_mfa(agent)
        now = time.time() if now is None else now
        row = self._load_and_check_binding(case_id, authorization_id, agent)

        cur = self._conn.execute(
            "UPDATE search_authorizations SET status = 'consumed', consumed_at = ? "
            "WHERE authorization_id = ? AND case_id = ? AND status = 'active' "
            "AND consumed_at IS NULL AND expires_at > ?",
            (now, authorization_id, case_id, now),
        )
        self._conn.commit()
        if cur.rowcount == 1:
            self._audit.record(
                AuditAction.AUTHORIZATION_CONSUMED, actor=agent.staff_id, role=agent.role,
                outcome="success", case_id=case_id, authorization_id=authorization_id,
            )
            return row

        # rowcount == 0 : déterminer la raison précise (sans divulgation inutile).
        fresh = self._conn.execute(
            "SELECT status, expires_at FROM search_authorizations WHERE authorization_id = ?",
            (authorization_id,),
        ).fetchone()
        if fresh and fresh["status"] == AuthorizationStatus.ACTIVE.value and fresh["expires_at"] <= now:
            self._mark_expired(agent, case_id, authorization_id)
        if fresh and fresh["status"] == AuthorizationStatus.PENDING.value:
            self._audit_refuse(agent, case_id, authorization_id,
                               SearchNotAuthorizedError("Autorisation non confirmée"))
        if fresh and fresh["status"] != AuthorizationStatus.ACTIVE.value:
            self._audit_refuse(agent, case_id, authorization_id,
                               AuthorizationAlreadyUsedError("Autorisation déjà utilisée"))
        self._audit_refuse(agent, case_id, authorization_id,
                           SearchNotAuthorizedError("Aucune autorisation valide pour ce cas"))

    def require_search_authorization(
        self, case_id: str, authorization_id: str, agent: Actor, *, now: float | None = None,
    ) -> sqlite3.Row:
        """Compat : vérifie **et** consomme (verify + consume) en un appel.

        La brique ``run_authorized_search`` et les tests historiques l'utilisent.
        Le flux urgence détaillé (``emergency/``) utilise ``verify`` puis
        ``consume`` séparés, avec le contrôle qualité entre les deux (§3.b).
        """
        self.verify_search_authorization(case_id, authorization_id, agent, now=now)
        return self.consume_search_authorization(case_id, authorization_id, agent, now=now)

    # ------------------------------------------------------------------
    # Provenance du résultat de recherche (§3.d) — enregistré côté serveur
    # ------------------------------------------------------------------
    def record_search_result(
        self, agent: Actor, case_id: str, *, authorization_id: str,
        candidate_id: str | None, decision: str, candidate_consent: bool, now: float | None = None,
    ) -> None:
        """Enregistre le résultat de la recherche réellement exécutée (serveur).

        Le résumé médical ne pourra viser qu'un candidat **issu de ce dossier**.
        """
        require_permission(agent.role, Permission.SEARCH_1N)
        if decision not in {"candidate", "inconclusive"}:
            raise InputValidationError("Décision de recherche invalide")
        now = time.time() if now is None else now
        self._conn.execute(
            "INSERT INTO authorized_search_results "
            "(case_id, authorization_id, candidate_id, decision, candidate_consent, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(case_id) DO UPDATE SET authorization_id=excluded.authorization_id, "
            "candidate_id=excluded.candidate_id, decision=excluded.decision, "
            "candidate_consent=excluded.candidate_consent, recorded_at=excluded.recorded_at",
            (case_id, authorization_id, candidate_id, decision, 1 if candidate_consent else 0, now),
        )
        self._conn.commit()
        self._audit.record(
            AuditAction.SEARCH_RESULT_RECORDED, actor=agent.staff_id, role=agent.role,
            outcome=decision, case_id=case_id, authorization_id=authorization_id,
            object_ref=candidate_id,
        )

    # ------------------------------------------------------------------
    # Décision 2 : accès au résumé médical (médecin) — provenance vérifiée
    # ------------------------------------------------------------------
    def result_available(self, case_id: str, *, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return self._conn.execute(
            "SELECT 1 FROM authorized_search_results WHERE case_id=? AND recorded_at>?",
            (case_id, now - RESULT_TTL_SECONDS),
        ).fetchone() is not None

    def request_summary_access(
        self, doctor: Actor, case_id: str, candidate_id: str, *, reason: str,
        ttl: int | None = None, now: float | None = None,
    ) -> str:
        """Seconde décision distincte. Le serveur **ne fait pas confiance au client**
        (§3.d) : la décision ``candidate`` et le ``candidate_id`` proviennent du
        **résultat enregistré de CE dossier** ; le consentement est vérifié ; un
        candidat ambigu ou non concluant est refusé.
        """
        require_permission(doctor.role, Permission.ACCESS_MEDICAL_SUMMARY)
        _require_mfa(doctor)
        now = time.time() if now is None else now
        if not isinstance(reason, str) or not reason.strip():
            raise InputValidationError("Justification obligatoire")

        result = self._conn.execute(
            "SELECT * FROM authorized_search_results WHERE case_id = ?", (case_id,)
        ).fetchone()

        def _refuse(reason_code: str):
            self._audit.record(
                AuditAction.SUMMARY_ACCESS_REFUSED, actor=doctor.staff_id, role=doctor.role,
                outcome="refused", reason_code=reason_code, case_id=case_id,
            )
            raise SummaryAccessError("Accès résumé impossible : candidat non confirmé par ce dossier")

        # Provenance : un résultat de recherche de CE dossier doit exister.
        if result is None:
            _refuse("NO_SEARCH_RESULT")
        if result["recorded_at"] <= now - RESULT_TTL_SECONDS:
            _refuse("SEARCH_RESULT_EXPIRED")
        # Décision serveur, jamais le client : doit être 'candidate' non ambigu.
        if result["decision"] != "candidate" or not result["candidate_id"]:
            _refuse("NO_UNAMBIGUOUS_CANDIDATE")
        # Le candidate_id demandé doit être CELUI du dossier (anti-substitution client).
        if candidate_id != result["candidate_id"]:
            _refuse("CANDIDATE_PROVENANCE_MISMATCH")
        # Consentement du candidat vérifié (§3.d).
        if not result["candidate_consent"]:
            _refuse("CANDIDATE_CONSENT_MISSING")

        ttl = self._settings.summary_grant_ttl_seconds if ttl is None else ttl
        grant_id = "GRANT_" + uuid.uuid4().hex
        self._conn.execute(
            "INSERT INTO summary_access_grants "
            "(grant_id, case_id, candidate_id, doctor_id, reason, granted_at, expires_at, authorization_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (grant_id, case_id, result["candidate_id"], doctor.staff_id, reason, now, now + ttl, result["authorization_id"]),
        )
        self._conn.commit()
        self._audit.record(
            AuditAction.SUMMARY_ACCESS_GRANTED, actor=doctor.staff_id, role=doctor.role,
            outcome="success", case_id=case_id, object_ref=result["candidate_id"],
        )
        return grant_id

    def can_read_summary(
        self, actor: Actor, case_id: str, candidate_id: str, grant_id: str, *, now: float | None = None,
    ) -> bool:
        """Vérifie le grant (anti-IDOR : lié à case_id + candidate_id + médecin)."""
        require_permission(actor.role, Permission.ACCESS_MEDICAL_SUMMARY)
        _require_mfa(actor)
        now = time.time() if now is None else now
        row = self._conn.execute(
            "SELECT g.* FROM summary_access_grants g JOIN authorized_search_results r "
            "ON g.case_id = r.case_id AND g.authorization_id = r.authorization_id "
            "AND g.candidate_id = r.candidate_id WHERE g.grant_id = ? AND r.decision = 'candidate' "
            "AND r.candidate_consent = 1 AND r.recorded_at > ?", (grant_id, now - RESULT_TTL_SECONDS)
        ).fetchone()
        if (
            row is None
            or row["case_id"] != case_id
            or row["candidate_id"] != candidate_id
            or row["doctor_id"] != actor.staff_id
            or row["expires_at"] <= now
        ):
            raise SummaryAccessError("Accès résumé non autorisé")
        return True
