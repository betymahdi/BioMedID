"""Modèle de données applicatif (E4) — SQLAlchemy + SQLite (§5.2, §5.4).

Base **séparée** de la couche sécurité (qui garde sa propre base SQLite). On n'y
stocke **jamais** d'image brute ni de gabarit en clair : seules des références
**BioHash chiffrées** (AES-256-GCM) et des métadonnées pseudonymisées, plus des
données médicales **fictives**.

Cycle de vie d'une identité / référence (usecase §3.f) : ``active`` →
``suspended`` (réversible) → ``revoked`` (définitif ; **supprime le BioHash**).
"""
from __future__ import annotations

import time

from sqlalchemy import Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

ACTIVE = "active"
SUSPENDED = "suspended"
REVOKED = "revoked"


class Base(DeclarativeBase):
    pass


class Patient(Base):
    """Patient enrôlé, sous **pseudonyme** (``patient_id``). Jamais de nom en clair."""

    __tablename__ = "patients"

    patient_id: Mapped[str] = mapped_column(String, primary_key=True)
    hospital_id: Mapped[str] = mapped_column(String, nullable=False, default="HOP_DEMO")
    status: Mapped[str] = mapped_column(String, nullable=False, default=ACTIVE)  # active|suspended|revoked
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)

    enrolled_by: Mapped[str | None] = mapped_column(String)
    references: Mapped[list[BiometricReference]] = relationship(back_populates="patient")
    consents: Mapped[list[Consent]] = relationship(back_populates="patient")


class BiometricReference(Base):
    """Référence biométrique = **BioHash chiffré au repos** (jamais de gabarit brut)."""

    __tablename__ = "biometric_references"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.patient_id"), nullable=False)
    hospital_id: Mapped[str] = mapped_column(String, nullable=False, default="HOP_DEMO")
    modality: Mapped[str] = mapped_column(String, nullable=False)  # face | fingerprint
    template_format: Mapped[str] = mapped_column(String, nullable=False)
    engine_version: Mapped[str] = mapped_column(String, nullable=False)
    # BioHash chiffré (AES-256-GCM). NULL après révocation (BioHash supprimé, §3.f).
    encrypted_blob: Mapped[str | None] = mapped_column(Text, nullable=True)
    crypto_nonce: Mapped[str | None] = mapped_column(String, nullable=True)
    key_version: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default=ACTIVE)
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)

    patient: Mapped[Patient] = relationship(back_populates="references")


class Consent(Base):
    """Consentement **explicite et révocable** (opt-out) — version de notice tracée."""

    __tablename__ = "consents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.patient_id"), nullable=False)
    purpose: Mapped[str] = mapped_column(String, nullable=False, default="emergency_identification")
    notice_version: Mapped[str] = mapped_column(String, nullable=False)
    granted: Mapped[bool] = mapped_column(Integer, nullable=False, default=1)
    consent_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
    revoked_at: Mapped[float | None] = mapped_column(Float, nullable=True)

    patient: Mapped[Patient] = relationship(back_populates="consents")


class MedicalSummary(Base):
    """Résumé médical **fictif** et minimal : alertes vitales uniquement (§3.d)."""

    __tablename__ = "medical_summaries"

    patient_id: Mapped[str] = mapped_column(ForeignKey("patients.patient_id"), primary_key=True)
    allergies: Mapped[str] = mapped_column(Text, nullable=False, default="")
    treatments: Mapped[str] = mapped_column(Text, nullable=False, default="")
    blood_group: Mapped[str | None] = mapped_column(String)
    vital_alerts: Mapped[str] = mapped_column(Text, nullable=False, default="")


class EmergencyCase(Base):
    """Dossier d'urgence : résultat non confirmé ou identité temporaire."""

    __tablename__ = "emergency_cases"

    case_id: Mapped[str] = mapped_column(String, primary_key=True)
    hospital_id: Mapped[str] = mapped_column(String, nullable=False, default="HOP_DEMO")
    # Date et heure d'arrivée du patient aux urgences (saisie à l'ouverture,
    # défaut = maintenant, jamais dans le futur).
    arrived_at: Mapped[float | None] = mapped_column(Float)
    # Motif d'ouverture saisi par l'agent (texte court). Jamais écrasé par le
    # médecin : ses précisions éventuelles sont stockées à part (autorisation).
    opening_reason: Mapped[str | None] = mapped_column(Text)
    informed_at: Mapped[float | None] = mapped_column(Float)
    opposed_at: Mapped[float | None] = mapped_column(Float)
    degraded_reason: Mapped[str | None] = mapped_column(String)
    opened_by: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="open")
    # Résultat 1:N : candidat non confirmé | non concluant | désaccord | ambigu.
    candidate_id: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    temporary_identity_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)


class TemporaryIdentity(Base):
    """Identité temporaire (aucune correspondance fiable) : soins sans attendre."""

    __tablename__ = "temporary_identities"

    temp_id: Mapped[str] = mapped_column(String, primary_key=True)
    case_id: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False, default="")
    manual_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[float] = mapped_column(Float, nullable=False, default=time.time)
