"""Parcours d'urgence complet (UC-02) — orchestration BioHash + fusion (§4.5).

Chaîne, dans l'ordre imposé par la sécurité (§3.a–d) :

    ouverture dossier → (autorisation médecin : motif + nécessité vitale + MFA,
    gérée par ``security.authorizations``) → anti-rejeu → contrôle de l’autorisation
    → contrôle qualité → nouvelle vérification et consommation atomique
    → recherche **1:N en espace BioHash** → **fusion** (E3 réutilisée) → résultat
    → enregistrement de la provenance → mise à jour du dossier.

Résultat **toujours** non confirmé et parmi : « candidat non confirmé »,
« non concluant », « désaccord », « ambigu » (``identity_status='unconfirmed'``).
Sans correspondance : **identité temporaire** ; les soins ne dépendent jamais du
système. Mode **dégradé** si une modalité manque (seuil plus strict, motif noté).

Le service reçoit des **vecteurs** de requête déjà extraits (visage/empreinte) :
l'extraction (et son contrôle qualité) est faite par les moteurs dans la couche
API, ce qui garde ce module indépendant de ``torch`` et testable.
"""
from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.biohash.config import BioHashSettings
from backend.app.biohash.core import BIOHASH_VERSION, BioHashError, template_format
from backend.app.biohash.search import search_gallery_biohash
from backend.app.biometrics.face_decision import decide_face
from backend.app.db.models import EmergencyCase as EmergencyCaseRow
from backend.app.db.models import MedicalSummary, TemporaryIdentity
from backend.app.enrollment.service import EnrollmentService
from backend.app.fusion.calibration import CalibrationProfile, normalize_scores
from backend.app.fusion.contracts import ModalityScores
from backend.app.fusion.decision import fuse_scores
from backend.app.security.access import SecurityServices, decrypt_active_references
from backend.app.security.audit import AuditAction
from backend.app.security.authorizations import DEFAULT_PURPOSE, SummaryAccessError
from backend.app.security.errors import (
    InputValidationError,
    LifecycleError,
    NotFoundError,
    SearchNotAuthorizedError,
)
from backend.app.security.models import Actor
from backend.app.security.rbac import Permission, Role, require_permission

# Seuils PROVISOIRES du prototype (à valider sur données réelles — « à mesurer »).
DEFAULT_THRESHOLD = 0.68          # similarité BioHash (Hamming) minimale
DEGRADED_THRESHOLD = 0.72         # mode dégradé (une seule modalité) : plus strict
AMBIGUITY_MARGIN = 0.03           # écart minimal 1er/2e candidat
FACE_WEIGHT = 0.5

# Libellés de résultat imposés par le cas d'usage (jamais une identité certaine).
OUTCOME_CANDIDATE = "candidat_non_confirme"
OUTCOME_INCONCLUSIVE = "non_concluant"
OUTCOME_DISAGREEMENT = "desaccord"
OUTCOME_AMBIGUOUS = "ambigu"

_REASON_TO_OUTCOME = {
    "AMBIGUOUS_MATCH": OUTCOME_AMBIGUOUS,
    "MODALITY_DISAGREEMENT": OUTCOME_DISAGREEMENT,
}


@dataclass(frozen=True)
class EmergencyResult:
    case_id: str
    decision: str                 # candidate | inconclusive
    outcome: str                  # libellé métier (voir OUTCOME_*)
    identity_status: str          # toujours "unconfirmed"
    candidate_id: str | None
    mode: str                     # multimodal | degraded
    used_modalities: list[str]
    reason_code: str | None
    score: float | None
    temporary_identity_id: str | None = None
    quality_notes: list[str] = field(default_factory=list)


class EmergencyService:
    def __init__(self, services: SecurityServices, biohash: BioHashSettings,
                 enrollment: EnrollmentService, session_factory: sessionmaker[Session], *,
                 profiles: dict[str, CalibrationProfile] | None = None):
        self._sec = services
        self._biohash = biohash
        self._enroll = enrollment
        self._sf = session_factory
        # Hamming est déjà dans [0, 1]. Aucune borne empirique sans validation.
        self._profiles = profiles if profiles is not None else {
            m: CalibrationProfile(m, "BioHash", BIOHASH_VERSION, "hamming_similarity",
                                  True, 0.0, 1.0, f"{m}-identity-v1")
            for m in ("face", "fingerprint")
        }
        for modality in ("face", "fingerprint"):
            self._normalize("validation", modality, {})

    def _normalize(self, case_id, modality, scores):
        batch = ModalityScores(case_id, self._biohash.hospital_id, modality,
                               "BioHash", BIOHASH_VERSION, "hamming_similarity", True, scores)
        return normalize_scores(batch, self._profiles[modality])

    # ------------------------------------------------------------------
    # Ouverture de dossier d'urgence
    # ------------------------------------------------------------------
    def open_case(self, actor: Actor, case_id: str, *, opening_reason: str = "",
                  arrived_at: float | None = None, now: float | None = None) -> None:
        require_permission(actor.role, Permission.SEARCH_1N)
        if actor.hospital_id != self._biohash.hospital_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", case_id):
            raise InputValidationError("Identifiant ou établissement invalide")
        # §A.2 : motif d'ouverture — texte court. L'obligation de saisie est imposée
        # côté API (l'agent doit le renseigner) ; borne haute vérifiée ici.
        opening_reason = (opening_reason or "").strip()
        if len(opening_reason) > 200:
            raise InputValidationError("Motif d'ouverture trop long (200 caractères maximum)")
        now = time.time() if now is None else now
        # Heure d'arrivée : défaut = maintenant, jamais dans le futur (tolérance
        # d'horloge d'une minute pour un client légèrement en avance).
        arrived_at = now if arrived_at is None else float(arrived_at)
        if arrived_at > now + 60:
            raise InputValidationError("L'heure d'arrivée ne peut pas être dans le futur")
        with self._sf() as session:
            session.add(EmergencyCaseRow(case_id=case_id, hospital_id=actor.hospital_id,
                                         opened_by=actor.staff_id, status="open",
                                         arrived_at=arrived_at, opening_reason=opening_reason))
            try:
                session.commit()
            except IntegrityError as exc:
                raise LifecycleError("Identifiant de cas indisponible") from exc
        self._sec.audit.record(AuditAction.CASE_OPENED, actor=actor.staff_id, role=actor.role,
                               outcome="open", case_id=case_id)
        # §2 : une DEMANDE d'autorisation (pending) est créée automatiquement,
        # liée au dossier + agent + hôpital. Son identifiant n'est jamais exposé.
        self._sec.authz.create_authorization_request(
            actor, case_id, hospital_id=actor.hospital_id, now=now)

    def _case(self, session, actor: Actor, case_id: str, *, writable=True):
        case = session.get(EmergencyCaseRow, case_id)
        if (not case or actor.hospital_id != self._biohash.hospital_id or case.hospital_id != actor.hospital_id
                or actor.role not in (Role.DOCTOR, Role.EMERGENCY_AGENT)
                or (actor.role == Role.EMERGENCY_AGENT and actor.staff_id != case.opened_by)):
            raise NotFoundError("Cas indisponible")
        if writable and case.status not in ("open", "searched"):
            raise LifecycleError("Cas fermé ou opposition enregistrée")
        return case

    def get_case(self, actor: Actor, case_id: str) -> EmergencyCaseRow:
        with self._sf() as session:
            case = self._case(session, actor, case_id, writable=False)
            if case.status != "searched" or not self._sec.authz.result_available(case_id):
                session.expunge(case)
                case.candidate_id = case.outcome = case.degraded_reason = None
            return case

    def check_assignment(self, doctor: Actor, case_id: str, agent_id: str) -> None:
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        with self._sf() as session:
            case = self._case(session, doctor, case_id)
            if case.opened_by != agent_id or doctor.staff_id == agent_id:
                raise SearchNotAuthorizedError("Désignez l’agent qui a ouvert ce cas")

    def check_capture(self, agent, case_id, authorization_id, *, now=None):
        row = self._sec.authz.verify_search_authorization(case_id, authorization_id, agent, now=now)
        if (row["agent_id"] != agent.staff_id or row["hospital_id"] != agent.hospital_id
                or row["purpose"] != DEFAULT_PURPOSE or row["attested_at"] is None):
            raise SearchNotAuthorizedError("Autorisation incomplète")
        with self._sf() as session:
            self._case(session, agent, case_id)
        return row["expires_at"]

    def authorization_inbox(self, doctor: Actor) -> list[dict]:
        """§3 : boîte « À autoriser » du médecin — demandes ``pending`` de SON
        hôpital, enrichies de l'heure d'arrivée du dossier. Jamais d'``authorization_id``."""
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        pending = self._sec.authz.list_pending_requests(doctor)
        inbox: list[dict] = []
        with self._sf() as session:
            for req in pending:
                case = session.get(EmergencyCaseRow, req["case_id"])
                if case is None or case.hospital_id != doctor.hospital_id:
                    continue
                inbox.append({
                    "case_id": req["case_id"], "agent_id": req["agent_id"],
                    "requested_at": req["requested_at"], "arrived_at": case.arrived_at,
                    "opening_reason": case.opening_reason or "",
                })
        return inbox

    def approve_authorization(self, doctor: Actor, case_id: str, *,
                              doctor_notes: str = "", now: float | None = None) -> str:
        """§A.3 : le médecin confirme la demande. Ses **précisions** (facultatives)
        sont conservées à part et n'écrasent **jamais** le motif de l'agent : la
        justification de l'autorisation prend les précisions si elles existent,
        sinon le motif d'ouverture de l'agent."""
        require_permission(doctor.role, Permission.AUTHORIZE_SEARCH)
        with self._sf() as session:
            case = self._case(session, doctor, case_id, writable=False)
            opening_reason = (case.opening_reason or "").strip()
        notes = (doctor_notes or "").strip()
        medical_reason = notes or opening_reason or "Confirmé sans précision"
        return self._sec.authz.approve_authorization_request(
            doctor, case_id, medical_reason=medical_reason, attested=True, now=now)

    def authorization_status(self, agent: Actor, case_id: str, *, now: float | None = None) -> dict:
        """§4 : statut de l'autorisation du dossier pour l'agent (sondage 3 s)."""
        with self._sf() as session:
            self._case(session, agent, case_id, writable=False)  # anti-IDOR : agent = ouvreur du cas
        return self._sec.authz.case_authorization_status(agent, case_id, now=now)

    def run_search_for_agent(
        self, agent: Actor, *, case_id: str,
        query_captures, nonce: str, timestamp: float, degraded_reason: str = "",
        now: float | None = None,
    ) -> EmergencyResult:
        """§4 : recherche sans que l'agent ne saisisse d'identifiant. Le serveur
        **résout** l'autorisation active (dossier + agent + hôpital + finalité) ;
        tous les contrôles de ``run_emergency_search`` restent appliqués."""
        authorization_id = self._sec.authz.active_authorization_for(case_id, agent, now=now)
        if not authorization_id:
            raise SearchNotAuthorizedError("Aucune autorisation active pour ce dossier")
        return self.run_emergency_search(
            agent, case_id=case_id, authorization_id=authorization_id,
            query_captures=query_captures, nonce=nonce, timestamp=timestamp,
            degraded_reason=degraded_reason, now=now,
        )

    def record_followup(self, doctor: Actor, case_id: str, *, opposed: bool) -> None:
        require_permission(doctor.role, Permission.ACCESS_MEDICAL_SUMMARY)
        with self._sf() as session:
            case = self._case(session, doctor, case_id)
            if case.status != "searched":
                raise LifecycleError("Aucune recherche à notifier")
            now = time.time()
            case.informed_at = case.informed_at or now
            if opposed:
                case.opposed_at = now
                case.status = "opposed"
            session.commit()
        self._sec.audit.record(AuditAction.CASE_OPPOSED if opposed else AuditAction.CASE_INFORMED,
                               actor=doctor.staff_id, role=doctor.role, outcome="recorded", case_id=case_id)

    def require_summary(self, doctor: Actor, case_id: str, candidate_id: str) -> None:
        require_permission(doctor.role, Permission.ACCESS_MEDICAL_SUMMARY)
        with self._sf() as session:
            case = self._case(session, doctor, case_id, writable=False)
            if (case.status != "searched" or case.candidate_id != candidate_id
                    or not self._enroll.eligible(session, doctor.hospital_id, candidate_id, summary=True)):
                self._sec.audit.record(AuditAction.SUMMARY_ACCESS_REFUSED, actor=doctor.staff_id,
                                       role=doctor.role, case_id=case_id, outcome="refused",
                                       reason_code="CASE_OR_CONSENT")
                raise SummaryAccessError("Accès refusé pour ce cas ou ce consentement")

    # ------------------------------------------------------------------
    # Recherche 1:N d'urgence (cœur du parcours)
    # ------------------------------------------------------------------
    def run_emergency_search(
        self, agent: Actor, *, case_id: str, authorization_id: str,
        query_captures: dict[str, np.ndarray] | Callable[[], dict[str, np.ndarray]],
        nonce: str, timestamp: float, degraded_reason: str = "",
        now: float | None = None,
    ) -> EmergencyResult:
        require_permission(agent.role, Permission.SEARCH_1N)
        fixed_now = now
        now = time.time() if now is None else now
        hospital_id = agent.hospital_id
        quality_notes: list[str] = []

        self._sec.replay.check(nonce, timestamp, actor=agent.staff_id, now=now)
        self.check_capture(agent, case_id, authorization_id, now=now)
        if callable(query_captures):
            query_captures = query_captures()
        # 1. Capture + qualité : projeter les vecteurs de requête en BioHash.
        #    Un vecteur manquant/illisible = modalité indisponible (mode dégradé),
        #    PAS une consommation d'autorisation.
        query_codes: dict[str, bytes] = {}
        for modality in ("face", "fingerprint"):
            vector = query_captures.get(modality)
            if vector is None:
                continue
            try:
                query_codes[modality] = self._biohash.projector(modality).project(np.asarray(vector))
            except BioHashError as exc:
                raise InputValidationError("Capture inutilisable, reprenez la capture") from exc
        if not query_codes:
            raise InputValidationError("Aucune capture biométrique exploitable")
        degraded_reason = degraded_reason.strip()
        if len(query_codes) == 1:
            if not degraded_reason or len(degraded_reason) > 200:
                raise InputValidationError("Précisez le motif du mode dégradé (1 à 200 caractères)")
            quality_notes.append("Mode dégradé : une seule modalité exploitable, seuil plus strict")
        elif degraded_reason:
            raise InputValidationError("Deux captures : désactivez le mode dégradé")

        # Préparer les références avant de dépenser l’autorisation. Une erreur de
        # déchiffrement, comme un rejet qualité, ne constitue pas une comparaison.
        galleries = {m: self._decrypt_biohash_gallery(hospital_id, m) for m in query_codes}
        now = time.time() if fixed_now is None else fixed_now
        self.check_capture(agent, case_id, authorization_id, now=now)
        self._sec.authz.consume_search_authorization(case_id, authorization_id, agent, now=now)

        # 5. Recherche 1:N en espace BioHash, par modalité (références ACTIVES).
        per_modality: dict[str, dict[str, float]] = {}
        for modality, query_code in query_codes.items():
            refs = galleries[modality]
            fmt = template_format(modality, self._biohash.n_bits)
            scores = search_gallery_biohash(query_code, refs, expected_format=fmt, n_bits=self._biohash.n_bits)
            per_modality[modality] = self._normalize(
                case_id, modality, {s.patient_id: s.raw_score for s in scores})

        # 6. Fusion / décision (E3 réutilisée, non modifiée).
        decision, candidate_id, reason_code, score, mode = self._decide(per_modality)

        # 6bis. Revérifier l'éligibilité du candidat AVANT d'écrire la provenance
        #       (protection réappliquée depuis la Phase 11 / commit 4d7278f) : un
        #       candidat dont le patient n'est pas ACTIF/éligible est rétrogradé en
        #       « non concluant », de sorte que provenance, audit et dossier restent
        #       cohérents. La logique du coéquipier via `eligible()` couvre déjà
        #       status ACTIF + hôpital + consentement + référence active.
        with self._sf() as session:
            case = self._case(session, agent, case_id)
            if candidate_id and not self._enroll.eligible(session, hospital_id, candidate_id):
                decision, candidate_id, reason_code, score = "inconclusive", None, "NO_MATCH", None
            consent = bool(candidate_id and self._enroll.eligible(session, hospital_id, candidate_id, summary=True))
            outcome = self._outcome(decision, reason_code)
            case.candidate_id = candidate_id
            case.outcome = outcome
            case.status = "searched"
            case.degraded_reason = degraded_reason or None
            case.informed_at = None
            temp_id = None
            if candidate_id is None:
                temp_id = case.temporary_identity_id or "TMP_" + uuid.uuid4().hex[:12]
                if not case.temporary_identity_id:
                    session.add(TemporaryIdentity(temp_id=temp_id, case_id=case_id,
                                                  label="Identité temporaire", created_at=now))
            case.temporary_identity_id = temp_id
            session.commit()
        # 7. Provenance (§3.d) : résultat enregistré côté serveur (sécurité).
        self._sec.authz.record_search_result(
            agent, case_id, authorization_id=authorization_id, candidate_id=candidate_id,
            decision=decision, candidate_consent=consent, now=now,
        )
        self._sec.audit.record(
            AuditAction.SEARCH_PERFORMED, actor=agent.staff_id, role=agent.role,
            outcome=outcome, reason_code=reason_code, case_id=case_id,
            authorization_id=authorization_id, object_ref=candidate_id,
        )

        return EmergencyResult(
            case_id=case_id, decision=decision, outcome=outcome, identity_status="unconfirmed",
            candidate_id=candidate_id, mode=mode, used_modalities=list(query_codes),
            reason_code=reason_code, score=score, temporary_identity_id=temp_id,
            quality_notes=quality_notes,
        )

    # ------------------------------------------------------------------
    # Seconde décision : lecture du résumé médical minimal (médecin)
    # ------------------------------------------------------------------
    def read_summary(self, doctor: Actor, case_id: str, candidate_id: str, grant_id: str,
                     *, now: float | None = None) -> dict:
        """Lecture du résumé médical **fictif** (alertes vitales) après la 2e décision.

        Le grant est vérifié par la couche sécurité (anti-IDOR) ; on ne renvoie
        que des **alertes vitales**, jamais un dossier complet.
        """
        self.require_summary(doctor, case_id, candidate_id)
        self._sec.authz.can_read_summary(doctor, case_id, candidate_id, grant_id, now=now)
        with self._sf() as session:
            summary = session.get(MedicalSummary, candidate_id)
            self._sec.audit.record(
                AuditAction.SUMMARY_ACCESS_GRANTED, actor=doctor.staff_id, role=doctor.role,
                outcome="read", case_id=case_id, object_ref=candidate_id,
            )
            if summary is None:
                return {"patient_id": candidate_id, "blood_group": "", "vital_alerts": "", "allergies": "", "treatments": "",
                        "identity_status": "unconfirmed"}
            return {
                "patient_id": candidate_id, "vital_alerts": summary.vital_alerts,
                "blood_group": summary.blood_group or "",
                "allergies": summary.allergies, "treatments": summary.treatments,
                "identity_status": "unconfirmed",
            }

    # ------------------------------------------------------------------
    # Alternative non biométrique : identité temporaire + saisie manuelle médecin
    # ------------------------------------------------------------------
    def set_manual_identity(self, doctor: Actor, case_id: str, *, label: str, notes: str = "",
                            now: float | None = None) -> str:
        """Le médecin saisit manuellement une identité temporaire (sans biométrie)."""
        require_permission(doctor.role, Permission.ACCESS_MEDICAL_SUMMARY)
        if not isinstance(label, str) or not label.strip():
            raise InputValidationError("Libellé d'identité temporaire obligatoire")
        now = time.time() if now is None else now
        temp_id = "TMP_" + uuid.uuid4().hex[:12]
        with self._sf() as session:
            case = self._case(session, doctor, case_id)
            session.add(TemporaryIdentity(temp_id=temp_id, case_id=case_id, label=label,
                                          manual_notes=notes, created_at=now))
            case.temporary_identity_id = temp_id
            session.commit()
        self._sec.audit.record(
            AuditAction.TEMPORARY_IDENTITY, actor=doctor.staff_id, role=doctor.role,
            outcome="manual_temp_identity", case_id=case_id, object_ref=temp_id,
        )
        return temp_id

    # ------------------------------------------------------------------
    # Helpers internes
    # ------------------------------------------------------------------
    def _decrypt_biohash_gallery(self, hospital_id: str, modality: str) -> list[dict]:
        encrypted = self._enroll.active_references(hospital_id, modality)
        active = decrypt_active_references(self._sec.crypto, encrypted)
        return [
            {"patient_id": r["patient_id"], "status": "active",
             "biohash_code": r["template_bytes"], "template_format": r["template_format"]}
            for r in active
        ]

    def _decide(self, per_modality: dict[str, dict[str, float]]):
        """Décision à partir des similarités BioHash par modalité. Renvoie
        (decision, candidate_id, reason_code, score, mode)."""
        face = per_modality.get("face")
        finger = per_modality.get("fingerprint")

        if face is not None and finger is not None:
            common = set(face) & set(finger)
            if not common:
                return "inconclusive", None, "NO_MATCH", None, "multimodal"
            # Le « désaccord » n'a de sens que si au moins une modalité atteint le
            # seuil de correspondance : sinon (personne non enrôlée, bruit des deux
            # côtés), le résultat est « non concluant », pas un désaccord.
            if max(face.values()) < DEFAULT_THRESHOLD and max(finger.values()) < DEFAULT_THRESHOLD:
                return "inconclusive", None, "NO_MATCH", None, "multimodal"
            # L’intersection ne doit pas masquer un meilleur candidat unimodal.
            for scores in (face, finger):
                best = max(scores.values())
                if any(pid not in common and score >= best
                       for pid, score in scores.items()):
                    return "inconclusive", None, "MODALITY_DISAGREEMENT", None, "multimodal"
            face_c = {pid: face[pid] for pid in common}
            finger_c = {pid: finger[pid] for pid in common}
            result = fuse_scores(
                face_scores=face_c, fingerprint_scores=finger_c,
                face_weight=FACE_WEIGHT, similarity_threshold=DEFAULT_THRESHOLD,
                ambiguity_margin=AMBIGUITY_MARGIN,
            )
            return (result.decision, result.candidate_id, result.reason_code,
                    result.fused_score, "multimodal")

        # Mode dégradé : une seule modalité, seuil plus strict.
        single = face if face is not None else finger
        from backend.app.biohash.search import BioHashScore
        ranking = [BioHashScore(patient_id=pid, raw_score=sc) for pid, sc in single.items()]
        result = decide_face(ranking, similarity_threshold=DEGRADED_THRESHOLD, ambiguity_margin=AMBIGUITY_MARGIN)
        return result.decision, result.candidate_id, result.reason_code, result.face_score, "degraded"

    @staticmethod
    def _outcome(decision: str, reason_code: str | None) -> str:
        if decision == "candidate":
            return OUTCOME_CANDIDATE
        return _REASON_TO_OUTCOME.get(reason_code or "", OUTCOME_INCONCLUSIVE)
