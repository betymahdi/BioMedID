"use strict";

// Une session par onglet. Aucun jeton dans le DOM ou le stockage du navigateur.
const el = id => document.getElementById(id);
const value = id => el(id).value.trim();
const checked = id => el(id).checked;
const show = (id, visible) => { el(id).hidden = !visible; };
const write = (id, text) => { el(id).textContent = text; };
const roles = { enrollment_agent:"enroll", emergency_agent:"emergency", doctor:"doctor", admin:"admin", auditor:"auditor" };
// Nom lisible du rôle connecté, affiché dans l'en-tête.
const roleNames = { enrollment_agent:"Enregistrement", emergency_agent:"Urgences", doctor:"Médecin", admin:"Administration", auditor:"Activité" };
const outcomes = { candidat_non_confirme:"Identité candidate non confirmée", non_concluant:"Résultat non concluant",
  desaccord:"Désaccord entre les modalités", ambigu:"Résultat ambigu" };
let TOKEN, PARTIAL, patient, currentCase, reviewCase, expiration, hideTimer;
let authPoll, inboxPoll;
let busy = false;

// Heure locale au format datetime-local (YYYY-MM-DDTHH:MM), pour le défaut « maintenant ».
function nowLocal() {
  const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
  return d.toISOString().slice(0, 16);
}
function arrivedAt() {
  const v = el("em_arrived").value;
  return v ? Math.floor(new Date(v).getTime() / 1000) : null;
}

function out(text, error = false) {
  write("out", text);
  el("out").classList.toggle("error", error);
  show("out", Boolean(text));
  if (text) el("out").scrollIntoView({block:"nearest"});
}

function action(id, handler) {
  const target = el(id);
  target.addEventListener(target.tagName === "FORM" ? "submit" : "click", async event => {
    event.preventDefault();
    if (busy) return;
    busy = true;
    const button = event.submitter || target;
    button.disabled = true;
    out("");
    try { await handler(); }
    catch (e) { out(e.message, true); }
    finally { busy = false; button.disabled = false; }
  });
}

async function call(url, body, method = "POST", token = TOKEN) {
  const headers = { "X-Request-Id":crypto.randomUUID(), "X-Timestamp":String(Date.now()/1000) };
  if (token) headers.Authorization = "Bearer " + token;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  let response, data;
  try {
    response = await fetch(url, {method, headers, body, cache:"no-store"});
    data = await response.json();
  } catch {
    throw Error("Service indisponible. Poursuivez la procédure habituelle de l’hôpital.");
  }
  if (!response.ok) {
    if (response.status === 401 && TOKEN && url !== "/emergencies/authorizations") location.reload();
    throw Error(serverMessage(data) || "Opération refusée. Vérifiez les champs.");
  }
  return data;
}

// Message précis renvoyé par le serveur. On gère le format applicatif
// {error:{message}} ET le 422 de validation FastAPI {detail:[{msg}]} / {detail:"…"}.
// « Opération refusée » n'est qu'un ultime recours (voir call()).
function serverMessage(data) {
  if (!data || typeof data !== "object") return "";
  if (data.error?.message) return data.error.message;
  if (Array.isArray(data.detail)) return data.detail.map(d => d?.msg || d).filter(x => typeof x === "string").join(" ");
  if (typeof data.detail === "string") return data.detail;
  return "";
}

action("login-form", async () => {
  const password = el("password").value;
  el("password").value = "";
  PARTIAL = (await call("/auth/login", {staff_id:value("staff_id"), password})).partial_token;
  show("login-form", false); show("mfa-form", true);
  el("totp").focus();
});
action("back", () => location.reload());
action("mfa-form", async () => {
  const code = value("totp");
  el("totp").value = "";
  const data = await call("/auth/mfa/verify", {code}, "POST", PARTIAL);
  PARTIAL = null;
  TOKEN = data.token;
  write("session", (roleNames[data.role] || "") + " · " + data.staff_id);
  show("login", false); show("logout", true); show(roles[data.role], true);
  if (data.role === "emergency_agent") el("em_arrived").value = nowLocal();
  if (data.role === "doctor") { pollInbox(); inboxPoll = setInterval(pollInbox, 3000); }
});
action("logout", async () => {
  clearInterval(authPoll); clearInterval(inboxPoll);
  try { await call("/auth/logout"); }
  finally { TOKEN = null; location.reload(); }
});

function uploads(id) {
  const data = new FormData(el(id));
  for (const key of ["face","fingerprint"]) {
    const file = data.get(key);
    if (!file?.name) data.delete(key);
    else if (!file.size || file.size > 10*1024*1024) throw Error("Capture vide ou supérieure à 10 Mo.");
  }
  if (!data.has("face") && !data.has("fingerprint")) throw Error("Choisissez au moins une capture.");
  return data;
}

// §E : retour immédiat succès/échec par image (visage, empreinte), avec un
// indicateur de chargement et la raison courte du contrôle qualité. On ne montre
// jamais l'image traitée, ni le BioHash, ni un score.
function captureState(input) {
  if (!input._state) {
    input._state = document.createElement("p");
    input._state.className = "capture-state";
    input.closest("label").after(input._state);
  }
  return input._state;
}
function setState(input, cls, text) {
  const s = captureState(input);
  s.className = "capture-state" + (cls ? " state " + cls : "");
  s.textContent = text || "";
}
async function checkCapture(input, modality) {
  // Génération : annule toute vérification précédente encore en vol (image changée,
  // même nom de fichier rechoisi, OU formulaire réinitialisé après un enrôlement
  // réussi). Évite toute « Échec » résiduelle sous les images.
  const gen = input._gen = (input._gen || 0) + 1;
  const file = input.files[0];
  if (!file) return setState(input, "", "");
  if (!file.size || file.size > 10 * 1024 * 1024) {
    input.value = ""; return setState(input, "err", "Fichier vide ou supérieur à 10 Mo");
  }
  setState(input, "busy", "Vérification…");
  const body = new FormData();
  body.set("modality", modality); body.set("file", file);
  try {
    const data = await call("/captures/check", body);
    if (input._gen !== gen) return;
    setState(input, data.status === "ok" ? "ok" : "err", data.reason);
  } catch (e) {
    if (input._gen === gen) setState(input, "err", e.message);
  }
}
function wireCapture(id, modality) {
  el(id).addEventListener("change", () => checkCapture(el(id), modality));
}
wireCapture("enr_face", "face"); wireCapture("enr_finger", "fingerprint");
wireCapture("em_face", "face"); wireCapture("em_finger", "fingerprint");
function clearCaptureStates(...ids) {
  for (const id of ids) { const i = el(id); i._gen = (i._gen || 0) + 1; setState(i, "", ""); }
}

action("choices", async () => {
  const summary = checked("summary_consent");
  const result = await call("/patients/consent", {granted:checked("consent"), informed:checked("informed"),
    identity_checked:checked("identity_checked"), notice_version:"v2",
    emergency:checked("emergency_consent"), summary});
  patient = result.patient_id;
  show("enroll-alerts", summary);
  el("enroll-alerts").disabled = !summary;
  show("choices", false); show("enroll-form", true);
  write("pending", "Choix enregistrés · " + patient);
});
function resetEnrollment() {
  el("choices").reset(); el("enroll-form").reset(); patient = null;
  clearCaptureStates("enr_face", "enr_finger");
  show("choices", true); show("enroll-form", false);
}
action("enroll-form", async () => {
  const data = uploads("enroll-form");
  data.set("patient_id", patient);
  try {
    const record = await call("/enrollments", data);
    el("patient").value = record.patient_id;
    resetEnrollment();
    out("Enrôlement terminé · " + record.patient_id);
  } finally {
    el("enr_face").value = el("enr_finger").value = "";
  }
});
async function withdraw(id) {
  if (!id || !confirm("Retirer définitivement le consentement et supprimer les références de " + id + " ?")) return;
  await call("/patients/" + encodeURIComponent(id) + "/consent/revoke");
  if (patient === id) resetEnrollment();
  out("Consentement retiré et références supprimées · " + id);
}
action("cancel-enroll", () => withdraw(patient));
action("withdraw", () => withdraw(value("patient")));
action("rights", async () => {
  const data = await call("/patients/" + encodeURIComponent(value("patient")) + "/consent", null, "GET");
  const answer = active => active ? "accord" : "aucun accord actif";
  out([data.patient_id, "Enrôlement · "+answer(data.biometric_enrollment),
    "Identification · "+answer(data.emergency_identification), "Résumé · "+answer(data.medical_summary)].join("\n"));
});

const path = id => "/emergencies/" + encodeURIComponent(id);
function describe(record) {
  const fallback = record.status === "searched" ? "Résultat expiré ou indisponible" :
    record.status === "opposed" ? "Dossier bloqué" :
    record.status === "closed" ? "Recherche fermée · soins sans biométrie" : "En attente de recherche";
  return [outcomes[record.outcome] || fallback,
    record.candidate_id, record.temporary_identity_id && "Identité temporaire · " + record.temporary_identity_id,
    record.degraded && "Mode dégradé · résultat limité à une modalité",
    record.informed && "Information au réveil consignée", record.status === "opposed" && "Opposition enregistrée"
  ].filter(Boolean).join("\n");
}
function reason() {
  show("why", checked("degraded"));
  el("degraded_reason").disabled = !checked("degraded");
  el("degraded_reason").required = checked("degraded");
}
el("degraded").onchange = reason;
function lockCapture() {
  clearTimeout(expiration);
  el("search").reset(); reason();
  clearCaptureStates("em_face", "em_finger");
  el("capture").disabled = true;
}
function resetCase() {
  currentCase = null; clearInterval(authPoll);
  lockCapture(); write("case-info", "");
  write("auth-status", "Ouvrez un dossier. La demande part au médecin.");
  el("auth-status").className = "muted"; out("");
}

// §4 : l'agent ne saisit AUCUN code. Il sonde le statut toutes les 3 s ; la
// capture se débloque seule quand l'autorisation est ACTIVE.
const ALT = " Poursuivez la procédure non biométrique habituelle de l’hôpital.";
function applyStatus(data) {
  if (data.status === "active") {
    el("capture").disabled = false;
    const r = Math.max(0, data.remaining_seconds | 0);
    const mm = String(Math.floor(r / 60)).padStart(2, "0"), ss = String(r % 60).padStart(2, "0");
    write("auth-status", "Autorisation active · capture débloquée · temps restant " + mm + ":" + ss);
    el("auth-status").className = "";
    return;
  }
  lockCapture();
  const refused = data.status === "revoked" || data.status === "expired";
  write("auth-status", {
    none: "Aucune demande pour ce cas.",
    pending: "En attente de l’autorisation du médecin…",
    consumed: "Autorisation déjà utilisée (usage unique).",
    revoked: "Autorisation refusée par le médecin." + ALT,
    expired: "Autorisation expirée (10 minutes)." + ALT,
  }[data.status] || "En attente de l’autorisation du médecin…");
  el("auth-status").className = refused ? "error" : "muted";
}
async function pollStatus() {
  if (!currentCase) return;
  try {
    const data = await call(path(currentCase) + "/authorization-status", null, "GET");
    if (currentCase) applyStatus(data);
  } catch { /* réseau : nouvelle tentative au cycle suivant */ }
}
async function openCase() {
  resetCase();
  // §A.1 : l'identifiant est généré par le serveur ; l'agent ne le saisit jamais.
  const result = await call("/emergencies", {opening_reason:value("em_reason"), arrived_at:arrivedAt()});
  currentCase = result.case_id;
  el("case-form").reset(); el("em_arrived").value = nowLocal();
  const arrival = result.arrived_at ? " · arrivée " + new Date(result.arrived_at*1000).toLocaleString("fr-FR") : "";
  write("case-info", "Dossier " + currentCase + " · agent " + result.opened_by + arrival);
  await pollStatus();
  authPoll = setInterval(pollStatus, 3000);
}
action("case-form", openCase);
action("search", async () => {
  const data = uploads("search");
  if ((data.has("face") && data.has("fingerprint")) === checked("degraded"))
    throw Error("Avec une seule capture, sélectionnez le mode dégradé. Avec deux, désactivez-le.");
  data.set("case_id", currentCase);
  const result = await call("/emergencies/search", data);
  if (result.case_id !== currentCase) return;
  lockCapture();
  write("case-info", describe({...result, degraded:result.mode === "degraded"}));
  out("Recherche effectuée. " + (result.candidate_id ? "Le médecin peut examiner le résultat." :
    "Poursuivez la procédure habituelle de l’hôpital."));
  await pollStatus();
});

function hideSummary() {
  clearTimeout(hideTimer); write("alerts",""); show("medical", false);
}
function resetReview() {
  reviewCase = null; hideSummary(); show("decisions",false);
  for (const id of ["authorize","summary","followup"]) el(id).reset();
  // doc_agent et doc_opening sont des affichages en lecture seule (pas des champs) :
  // reset() ne les vide pas, on le fait explicitement.
  for (const id of ["review-info","decision","authorization","doc_agent","doc_opening"]) write(id,"");
  out("");
}
el("doc_case").oninput = resetReview;
async function review() {
  const id = value("doc_case");
  resetReview();
  const data = await call(path(id),null,"GET");
  if (value("doc_case") !== id) return;
  reviewCase = data;
  const motif = data.opening_reason ? "\nMotif de l’agent · " + data.opening_reason : "";
  write("review-info",id+" · "+describe(data)+motif);
  show("decisions", ["open","searched"].includes(data.status));
  write("doc_agent", data.opened_by);
  write("doc_opening", data.opening_reason || "");
  write("decision",describe(data));
  show("summary", Boolean(data.candidate_id));
  show("followup", data.status === "searched");
}
action("review",review);
action("refresh",review);

// §3 : boîte « À autoriser » — demandes pending de l'hôpital, sondage 3 s.
async function pollInbox() {
  try {
    const data = await call("/emergencies/authorizations/pending", null, "GET");
    const list = el("inbox-list");
    if (!data.requests.length) {
      list.replaceChildren(Object.assign(document.createElement("p"),
        {className:"muted", textContent:"Aucune demande en attente."}));
      return;
    }
    list.replaceChildren(...data.requests.map(req => {
      const arrival = req.arrived_at ? " · arrivée " + new Date(req.arrived_at*1000).toLocaleString("fr-FR") : "";
      const motif = req.opening_reason ? " · motif : " + req.opening_reason : "";
      const b = document.createElement("button");
      b.type = "button"; b.className = "secondary";
      b.textContent = "Dossier " + req.case_id + " · agent " + req.agent_id + arrival + motif;
      b.onclick = () => { el("doc_case").value = req.case_id; review(); };
      return b;
    }));
  } catch { /* réseau : nouvelle tentative au cycle suivant */ }
}
action("authorize",async () => {
  const record = reviewCase, code = value("stepup");
  el("stepup").value = "";
  write("authorization","");
  // §2 : aucun identifiant d'autorisation ni agent saisi — tout est lié côté serveur.
  // §A.3 : les précisions du médecin sont facultatives et n'écrasent pas le motif de l'agent.
  await call("/emergencies/authorizations",{case_id:record.case_id,
    doctor_notes:value("doc_reason"), identity_unknown:checked("unknown"), care_necessary:checked("necessary"), code});
  if (reviewCase !== record) return;
  // reset() vide les champs du formulaire ; on réaffiche le contexte en lecture seule.
  el("authorize").reset();
  write("doc_agent", record.opened_by); write("doc_opening", record.opening_reason || "");
  write("authorization","Autorisation active · transmise automatiquement à l’agent (usage unique, 10 minutes).");
  await pollInbox();
});
action("refuse",async () => {
  const record = reviewCase;
  if (!confirm("Refuser la demande d’autorisation du cas " + record.case_id + " ?")) return;
  await call("/emergencies/authorizations/refuse",{case_id:record.case_id});
  if (reviewCase !== record) return;
  write("authorization","Demande refusée. L’agent en est informé automatiquement.");
  await pollInbox();
});
action("summary",async () => {
  hideSummary();
  const record = reviewCase, base = path(record.case_id);
  const grant = await call(base+"/summary-access",{candidate_id:record.candidate_id, reason:value("summary_reason")});
  if (record !== reviewCase) return;
  const body = new FormData();
  body.set("candidate_id",record.candidate_id); body.set("grant_id",grant.grant_id);
  const data = await call(base+"/summary",body);
  if (record !== reviewCase) return;
  write("alerts",["Identité non confirmée · Vérification clinique indispensable.",
    "Allergies · "+(data.allergies || "Non renseignées"),"Groupe · "+(data.blood_group || "Inconnu"),
    "Traitements critiques · "+(data.treatments || "Non renseignés"),
    "Alertes · "+(data.vital_alerts || "Non renseignées")].join("\n"));
  el("summary").reset(); show("medical",true); hideTimer = setTimeout(hideSummary,60000);
});
action("hide",hideSummary);
document.addEventListener("visibilitychange", () => { if (document.hidden) hideSummary(); });
action("skip-biometrics",async () => {
  const record = reviewCase;
  if (!confirm("Poursuivre sans biométrie et fermer la recherche du dossier " + record.case_id + " ?")) return;
  await call(path(record.case_id)+"/continue-without-biometrics");
  if (reviewCase !== record) return;
  out("Recherche fermée. Les soins continuent sans identification biométrique.");
  await review();
});
action("followup",async () => {
  if (checked("opposed") && !confirm("Consigner l’opposition et bloquer ce cas ?")) return;
  hideSummary();
  await call(path(reviewCase.case_id)+"/followup",{informed:checked("notified"),opposed:checked("opposed")});
  await review();
});

action("staff",async () => {
  await call("/staff/"+encodeURIComponent(value("adm_staff"))+"/status",{status:value("adm_status")},"PATCH");
  out("Statut du compte mis à jour.");
});
action("references",async () => {
  if (value("adm_action")==="revoke" && !confirm("Supprimer définitivement les références de ce patient ?")) return;
  await call("/patients/"+encodeURIComponent(value("adm_patient"))+"/references/"+value("adm_action"));
  out("Références mises à jour.");
});
action("audit",async () => {
  const data = await call("/audit/events", null, "GET");
  el("events").replaceChildren(...data.events.reverse().map(event => {
    const line = document.createElement("p");
    line.textContent = [new Date(event.timestamp).toLocaleString("fr-FR"),event.actor,event.action,event.outcome,event.case_id].filter(Boolean).join(" · ");
    return line;
  }));
  out(data.integrity ? "Chaîne d’audit vérifiée." : "Intégrité du journal compromise.",!data.integrity);
});
