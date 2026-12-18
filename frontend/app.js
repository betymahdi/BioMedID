"use strict";

// Une session par onglet. Aucun jeton dans le DOM ou le stockage du navigateur.
const el = id => document.getElementById(id);
const value = id => el(id).value.trim();
const checked = id => el(id).checked;
const show = (id, visible) => { el(id).hidden = !visible; };
const write = (id, text) => { el(id).textContent = text; };
const roles = { enrollment_agent:"enroll", emergency_agent:"emergency", doctor:"doctor", admin:"admin", auditor:"auditor" };
const outcomes = { candidat_non_confirme:"Identité candidate non confirmée", non_concluant:"Résultat non concluant",
  desaccord:"Désaccord entre les modalités", ambigu:"Résultat ambigu" };
let TOKEN, PARTIAL, patient, currentCase, reviewCase, expiration, hideTimer;
let busy = false;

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
    throw Error(data.error?.message || "Opération refusée. Vérifiez les champs.");
  }
  return data;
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
  write("session", data.staff_id);
  show("login", false); show("logout", true); show(roles[data.role], true);
});
action("logout", async () => {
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
    record.status === "opposed" ? "Dossier bloqué" : "En attente de recherche";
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
  el("capture").disabled = true;
  write("validity", "Vérifiez l’autorisation du médecin avant toute capture.");
}
function resetCase() {
  currentCase = null;
  lockCapture(); show("check", false);
  el("check").reset(); write("case-info", ""); out("");
}
el("em_case").oninput = resetCase;
el("em_auth").oninput = lockCapture;
async function selectCase(create) {
  resetCase();
  const id = value("em_case");
  if (!create && !id) throw Error("Saisissez l’identifiant du cas.");
  const result = create ? await call("/emergencies", {case_id:id || null}) : await call(path(id), null, "GET");
  currentCase = el("em_case").value = result.case_id;
  write("case-info", "À transmettre au médecin · " + currentCase + " · " + result.opened_by + "\n" + describe(result));
  show("check", ["open", "searched"].includes(result.status));
}
action("case-form", () => selectCase(true));
action("load-case", () => selectCase(false));
action("check", async () => {
  lockCapture();
  const id = currentCase, auth = value("em_auth");
  const data = await call(path(id)+"/check", {authorization_id:auth});
  if (id !== currentCase || auth !== value("em_auth")) return;
  const end = new Date(data.expires_at*1000);
  write("validity", "Autorisation vérifiée · expire à " + end.toLocaleTimeString("fr-FR"));
  el("capture").disabled = false;
  expiration = setTimeout(() => { lockCapture(); write("validity","Autorisation expirée. Demandez un nouveau code."); }, end-Date.now());
});
action("search", async () => {
  const data = uploads("search");
  if ((data.has("face") && data.has("fingerprint")) === checked("degraded"))
    throw Error("Avec une seule capture, sélectionnez le mode dégradé. Avec deux, désactivez-le.");
  data.set("case_id", currentCase); data.set("authorization_id", value("em_auth"));
  let result;
  try { result = await call("/emergencies/search", data); }
  catch (e) { lockCapture(); throw e; }
  if (result.case_id !== currentCase) return;
  lockCapture(); el("check").reset();
  write("case-info", describe({...result, degraded:result.mode === "degraded"}));
  out("Autorisation utilisée. " + (result.candidate_id ? "Le médecin peut examiner le résultat." :
    "Poursuivez la procédure habituelle de l’hôpital."));
});

function hideSummary() {
  clearTimeout(hideTimer); write("alerts",""); show("medical", false);
}
function resetReview() {
  reviewCase = null; hideSummary(); show("decisions",false);
  for (const id of ["authorize","summary","followup","manual"]) el(id).reset();
  for (const id of ["review-info","decision","authorization"]) write(id,"");
  out("");
}
el("doc_case").oninput = resetReview;
async function review() {
  const id = value("doc_case");
  resetReview();
  const data = await call(path(id),null,"GET");
  if (value("doc_case") !== id) return;
  reviewCase = data;
  write("review-info",id+" · "+describe(data));
  show("decisions", ["open","searched"].includes(data.status));
  el("doc_agent").value = data.opened_by;
  write("decision",describe(data));
  show("summary", Boolean(data.candidate_id));
  show("followup", data.status === "searched");
}
action("review",review);
action("refresh",review);
action("authorize",async () => {
  const record = reviewCase, code = value("stepup");
  el("stepup").value = "";
  write("authorization","");
  const data = await call("/emergencies/authorizations",{case_id:record.case_id, agent_id:record.opened_by,
    medical_reason:value("doc_reason"), identity_unknown:checked("unknown"), care_necessary:checked("necessary"), code});
  if (reviewCase !== record) return;
  el("authorize").reset(); el("doc_agent").value = record.opened_by;
  write("authorization","À transmettre à l’agent désigné · usage unique, 10 minutes maximum\n"+data.authorization_id);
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
action("manual",async () => {
  const data = new FormData(); data.set("label",value("doc_label"));
  const result = await call(path(reviewCase.case_id)+"/temporary-identity",data);
  await review(); out("Identité temporaire · "+result.temporary_identity_id);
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
