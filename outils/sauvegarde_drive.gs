/**
 * Sauvegarde quotidienne de la plateforme de confirmation dans Google Drive.
 *
 * À coller dans un projet https://script.google.com du compte qui garde les copies.
 * Installation : voir DEPLOIEMENT.md, « Sauvegarde automatique ».
 * Le jeton ne s'écrit jamais ici (dépôt public) : Paramètres du projet >
 * Propriétés du script > SAUVEGARDE_TOKEN.
 */
var URL_SAUVEGARDE = "https://atrcrege.pythonanywhere.com/api/sauvegarde";
var DOSSIER = "Sauvegardes plateforme confirmation";
var JOURS_GARDES = 30;   // une copie par jour
var MOIS_GARDES = 12;    // puis la première copie de chaque mois
var MOTIF = /^plateforme-(\d{4}-\d{2}-\d{2})\.db$/;

/** À lancer une fois à la main : programme la copie de nuit et en fait une tout de suite. */
function installer() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === "sauvegarder") ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger("sauvegarder").timeBased().everyDays(1).atHour(3)
    .inTimezone("Europe/Paris").create();
  sauvegarder();
}

/** Lancée chaque nuit. En cas d'échec : mail d'alerte, et l'exécution est marquée en erreur. */
function sauvegarder() {
  try {
    var nom = copier_();
    console.log("Copie enregistrée : " + nom);
  } catch (e) {
    MailApp.sendEmail(Session.getEffectiveUser().getEmail(),
      "Sauvegarde de la plateforme en échec",
      "La copie de cette nuit n'a pas pu être faite.\n\nMotif : " + e.message +
      "\n\nVérifier que le site répond : https://atrcrege.pythonanywhere.com/health");
    throw e;
  }
}

function copier_() {
  var jeton = PropertiesService.getScriptProperties().getProperty("SAUVEGARDE_TOKEN");
  if (!jeton) throw new Error("propriété SAUVEGARDE_TOKEN absente du script");
  var r = UrlFetchApp.fetch(URL_SAUVEGARDE, {
    headers: { "X-Sauvegarde-Token": jeton.trim() }, muteHttpExceptions: true, followRedirects: false
  });
  if (r.getResponseCode() !== 200) throw new Error("le site répond " + r.getResponseCode());
  var octets = r.getContent();
  if (empreinte_(octets) !== entete_(r, "x-sauvegarde-sha256")) throw new Error("copie incomplète ou modifiée");

  var nom = "plateforme-" + Utilities.formatDate(new Date(), "Europe/Paris", "yyyy-MM-dd") + ".db";
  var dossier = dossier_();
  var anciens = dossier.getFilesByName(nom), aRemplacer = [];
  while (anciens.hasNext()) aRemplacer.push(anciens.next());
  dossier.createFile(Utilities.newBlob(octets, "application/octet-stream", nom));
  aRemplacer.forEach(function (f) { f.setTrashed(true); });  // seulement une fois la nouvelle en place
  nettoyer_(dossier);
  return nom;
}

function dossier_() {
  var props = PropertiesService.getScriptProperties(), id = props.getProperty("DOSSIER_ID");
  if (id) return DriveApp.getFolderById(id);
  var d = DriveApp.createFolder(DOSSIER);
  props.setProperty("DOSSIER_ID", d.getId());
  return d;
}

function entete_(r, nom) {
  var h = r.getHeaders();
  for (var k in h) if (k.toLowerCase() === nom) return h[k];
  return null;
}

function empreinte_(octets) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, octets)
    .map(function (b) { return ("0" + (b & 255).toString(16)).slice(-2); }).join("");
}

/** Dates (triées, récentes d'abord) à garder : les N dernières + la 1re de chaque mois. */
function aGarder_(dates) {
  var tri = dates.slice().sort().reverse(), garde = {}, premiers = {};
  tri.slice(0, JOURS_GARDES).forEach(function (d) { garde[d] = true; });
  tri.forEach(function (d) { premiers[d.slice(0, 7)] = d; });  // la plus ancienne du mois gagne
  Object.keys(premiers).sort().reverse().slice(0, MOIS_GARDES)
    .forEach(function (m) { garde[premiers[m]] = true; });
  return garde;
}

/** Met à la corbeille les copies trop anciennes ; ne touche à aucun autre fichier. */
function nettoyer_(dossier) {
  var it = dossier.getFiles(), copies = [];
  while (it.hasNext()) {
    var f = it.next(), m = MOTIF.exec(f.getName());
    if (m) copies.push({ date: m[1], fichier: f });
  }
  var garde = aGarder_(copies.map(function (c) { return c.date; }));
  copies.forEach(function (c) { if (!garde[c.date]) c.fichier.setTrashed(true); });
}

if (typeof module !== "undefined") module.exports = { aGarder_: aGarder_ };
