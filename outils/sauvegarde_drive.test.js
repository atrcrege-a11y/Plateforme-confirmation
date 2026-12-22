// node outils/sauvegarde_drive.test.js [url jeton] — services Google simulés.
const fs = require("fs"), vm = require("vm"), path = require("path"), assert = require("assert"),
      crypto = require("crypto"), { execFileSync } = require("child_process");
const code = fs.readFileSync(path.join(__dirname, "sauvegarde_drive.gs"), "utf8");

function monde({ statut = 200, abime = false, jour = "2027-01-05", fichiers = [], octets = Buffer.from("SQLite"), jeton = "j" } = {}) {
  const m = { mails: [], triggers: [], props: { SAUVEGARDE_TOKEN: jeton }, fichiers: fichiers.map(n => fichier(n)) };
  function fichier(nom, contenu) { const f = { nom, contenu, jete: false, getName: () => nom, setTrashed: v => { f.jete = v; } }; return f; }
  const iter = l => { let i = 0; return { hasNext: () => i < l.length, next: () => l[i++] }; };
  const vivants = () => m.fichiers.filter(f => !f.jete);
  const dossier = { getId: () => "D", getFiles: () => iter(vivants()), getFilesByName: n => iter(vivants().filter(f => f.nom === n)),
                    createFile: b => m.fichiers.push(fichier(b.nom, b.octets)) };
  const sha = crypto.createHash("sha256").update(octets).digest("hex");
  const ctx = { console: { log() {} }, module: undefined,
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => m.props[k] || null, setProperty: (k, v) => { m.props[k] = v; } }) },
    UrlFetchApp: { fetch: (u, o) => { m.requete = o; return { getResponseCode: () => statut, getHeaders: () => ({ "X-Sauvegarde-Sha256": abime ? "0" : sha }), getContent: () => [...new Int8Array(octets)] }; } },
    Utilities: { DigestAlgorithm: { SHA_256: 1 }, formatDate: () => jour, newBlob: (o, t, nom) => ({ octets: Buffer.from(Int8Array.from(o).buffer), nom }),
      computeDigest: (a, o) => [...new Int8Array(crypto.createHash("sha256").update(Buffer.from(Int8Array.from(o).buffer)).digest())] },
    DriveApp: { createFolder: () => { m.crees = (m.crees || 0) + 1; return dossier; }, getFolderById: () => dossier },
    MailApp: { sendEmail: (...a) => m.mails.push(a) }, Session: { getEffectiveUser: () => ({ getEmail: () => "moi@x.fr" }) },
    ScriptApp: { getProjectTriggers: () => m.triggers.slice(), deleteTrigger: t => m.triggers.splice(m.triggers.indexOf(t), 1),
      newTrigger: f => { const t = { getHandlerFunction: () => f }, c = { timeBased: () => c, everyDays: () => c, atHour: () => c, inTimezone: () => c, create: () => m.triggers.push(t) }; return c; } } };
  vm.createContext(ctx); vm.runInContext(code, ctx);
  return Object.assign(m, { ctx, vivants });
}

let m = monde(); m.ctx.installer(); m.ctx.installer();
assert.equal(m.triggers.length, 1); assert.equal(m.crees, 1);
assert.deepEqual(m.vivants().map(f => f.nom), ["plateforme-2027-01-05.db"]);  // relance le même jour : remplacée
assert.equal(m.requete.headers["X-Sauvegarde-Token"], "j"); assert.equal(m.mails.length, 0);

for (const cas of [{ statut: 404 }, { statut: 302 }, { abime: true }, { jeton: "" }]) {
  m = monde({ ...cas, fichiers: ["plateforme-2027-01-04.db"] });
  assert.throws(() => m.ctx.sauvegarder());
  assert.equal(m.mails.length, 1); assert.equal(m.vivants().length, 1);  // alerte, anciennes copies intactes
}

const jours = []; for (let d = new Date("2025-06-10"); d <= new Date("2027-01-04"); d.setDate(d.getDate() + 1)) jours.push(d.toISOString().slice(0, 10));
m = monde({ fichiers: ["notes.txt", "autre.db", ...jours.map(j => `plateforme-${j}.db`)] }); m.ctx.sauvegarder();
const reste = m.vivants().map(f => f.nom);
assert(reste.includes("notes.txt") && reste.includes("autre.db"));
const copies = reste.filter(n => n.startsWith("plateforme-")).sort();
assert(copies.includes("plateforme-2026-12-07.db") && !copies.includes("plateforme-2026-12-06.db") && copies.includes("plateforme-2026-02-01.db"));
assert.equal(copies[0], "plateforme-2026-02-01.db"); assert.equal(copies.length, 41);

const [url, jeton] = process.argv.slice(2);  // essai de bout en bout sur un site lancé en local
if (url) {
  const octets = execFileSync("curl", ["-sf", "--noproxy", "*", "-H", "X-Sauvegarde-Token: " + jeton, url]);
  m = monde({ octets }); m.ctx.sauvegarder(); fs.writeFileSync("/tmp/restaure.db", m.vivants()[0].contenu);
}
console.log("ok");
