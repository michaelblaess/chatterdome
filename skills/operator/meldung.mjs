// Meldung aufs Handy, wenn eine Sitzung nicht allein weiterkommt.
//
//   chatterdome notify "<Titel>" "<Text>"   eine Meldung schicken
//   node meldung.mjs --hook               Hook fuer Notification und StopFailure
//
// AUS, solange nichts eingestellt ist. Die Adresse steht in
// ~/.chatterdome/meldung.json: {"url": "https://<server>/<thema>"}. Sie ist
// Zugang und Empfaenger zugleich (Bauart ntfy) und taucht deshalb in keiner
// Ausgabe auf, auch nicht in Fehlermeldungen.
//
// WAS HINAUSGEHT: Agentenname, Rechner und eine feste Kategorie. Nie Prompt,
// Befehl, Pfad oder Antworttext - der Dienst liegt womoeglich bei Dritten.
// Darum wird aus der Hook-Eingabe nur die Art gelesen und in einen Satz von
// hier uebersetzt, nichts durchgereicht.

import { mkdirSync, readFileSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { leseJson, mitSperre, schreibeAtomar } from '../claude-bus/ablage.mjs';
import { ladeNamen, namenDatei, rechnername } from './pool.mjs';

const FRIST_MS = 5000;

/** Dieselbe Sitzung meldet sich hoechstens einmal in dieser Zeit. */
export const ABSTAND_MS = 60_000;

const WARTET = {
  permission_prompt: 'wartet auf eine Freigabe',
  elicitation_dialog: 'wartet auf eine Eingabe',
  elicitation_url_dialog: 'wartet auf eine Eingabe',
};

const ABBRUCH = {
  rate_limit: 'Nutzungsgrenze erreicht',
  authentication_failed: 'Anmeldung fehlgeschlagen',
  billing_error: 'Abrechnungsproblem',
  server_error: 'Serverfehler',
};

/**
 * Uebersetzt die Eingabe eines Hooks in eine Meldung.
 *
 * @param {object} eingabe  Hook-JSON von Claude Code.
 * @param {string} name  Agentenname.
 * @param {string} rechner
 * @returns {{titel: string, text: string}|null} null, wenn nichts zu melden ist.
 */
export function ausHook(eingabe, name, rechner) {
  let was = '';
  if (eingabe?.hook_event_name === 'Notification') was = WARTET[eingabe.notification_type] || '';
  else if (eingabe?.hook_event_name === 'StopFailure') {
    was = `abgebrochen: ${ABBRUCH[eingabe.error] || 'Fehler bei der Anfrage'}`;
  }
  return was ? { titel: `${name}@${rechner}`, text: was } : null;
}

/** Die eingestellte Adresse. Leer, wenn keine oder keine brauchbare dasteht. */
function adresse() {
  const { url } = leseJson(join(homedir(), '.chatterdome', 'meldung.json'));
  try {
    return ['http:', 'https:'].includes(new URL(url).protocol) ? url : '';
  } catch {
    return '';
  }
}

const einzeilig = (s, max) => String(s).replace(/\p{Cc}+/gu, ' ').trim().slice(0, max);

/** Kopfzeilen vertragen nur ASCII, alles andere geht nach RFC 2047 hinein. */
function kopfzeile(s) {
  return /^[\x20-\x7e]*$/.test(s) ? s : `=?UTF-8?B?${Buffer.from(s, 'utf8').toString('base64')}?=`;
}

/**
 * Schickt eine Meldung.
 *
 * @param {string} titel
 * @param {string} text
 * @returns {Promise<string>} Leer bei Erfolg, sonst der Grund - ohne die Adresse.
 */
export async function melde(titel, text) {
  const ziel = adresse();
  if (!ziel) return 'Keine Meldung eingerichtet (~/.chatterdome/meldung.json).';
  try {
    const antwort = await fetch(ziel, {
      method: 'POST',
      headers: { Title: kopfzeile(einzeilig(titel, 100)), 'Content-Type': 'text/plain; charset=utf-8' },
      body: einzeilig(text, 300),
      redirect: 'error',
      signal: AbortSignal.timeout(FRIST_MS),
    });
    await antwort.body?.cancel();
    return antwort.ok ? '' : `Der Meldedienst antwortete mit ${antwort.status}.`;
  } catch (fehler) {
    // Nur die Art: die Meldung von fetch nennt den Rechner aus der Adresse.
    return 'TimeoutError' === fehler.name
      ? 'Der Meldedienst hat nicht rechtzeitig geantwortet.'
      : 'Der Meldedienst ist nicht erreichbar.';
  }
}

/** Darf diese Sitzung jetzt melden? Vermerkt es zugleich. */
function anDerReihe(sessionId, jetzt = Date.now()) {
  const ordner = dirname(namenDatei());
  mkdirSync(ordner, { recursive: true });
  const datei = join(ordner, 'meldungen.json');
  return mitSperre(datei, () => {
    const frisch = Object.entries(leseJson(datei)).filter(([, ts]) => jetzt - ts < ABSTAND_MS);
    if (frisch.some(([sid]) => sid === sessionId)) return false;
    schreibeAtomar(datei, JSON.stringify(Object.fromEntries([...frisch, [sessionId, jetzt]])));
    return true;
  });
}

/** Der Hook-Lauf. Ohne Ausgabe und ohne Fehlercode - die Sitzung geht vor. */
async function hook() {
  try {
    if (!adresse()) return;
    const eingabe = JSON.parse(readFileSync(0, 'utf8'));
    const sid = String(eingabe.session_id || '');
    const meldung = ausHook(eingabe, ladeNamen()[sid] || sid.slice(0, 8) || 'Claude', rechnername());
    if (meldung && anDerReihe(sid)) await melde(meldung.titel, meldung.text);
  } catch { /* siehe oben */ }
}

function direktAufgerufen() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (direktAufgerufen()) {
  const argv = process.argv.slice(2);
  if (argv.includes('--hook')) await hook();
  else if (argv.length < 2 || !argv[0].trim()) {
    console.error('Nutzung: chatterdome notify "<Titel>" "<Text>"');
    process.exitCode = 1;
  } else if (!adresse()) {
    // Aus ist kein Fehler.
    console.log('Keine Meldung eingerichtet (~/.chatterdome/meldung.json).');
  } else {
    const fehler = await melde(argv[0], argv.slice(1).join(' '));
    if (fehler) {
      console.error(fehler);
      process.exitCode = 1;
    }
  }
}
