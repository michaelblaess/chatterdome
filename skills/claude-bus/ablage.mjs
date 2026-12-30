// Kleine JSON-Dateien, die mehrere Prozesse gleichzeitig lesen und schreiben.
//
// ANLASS (Review vom 30.12.2026): namen.json und sockets.json wurden mit
// blossem writeFileSync geschrieben. Das kuerzt die Datei erst auf null und
// fuellt sie dann - wer dazwischen liest, findet kein gueltiges JSON, haelt die
// Tabelle fuer leer und schreibt sie leer zurueck. Dazu kam das verlorene
// Update: zwei Prozesse lesen denselben Stand, der zweite ueberschreibt den
// ersten.
//
// Dagegen stehen hier drei Bausteine: schreibeAtomar (Tempdatei plus rename),
// leseJson (unterscheidet "gibt es nicht" von "gerade nicht lesbar") und
// mitSperre (Lesen, Aendern und Schreiben als ein Vorgang).
//
// Bewusst ohne node:sqlite und ohne weitere Importe aus dem Skill: der
// SessionStart-Hook laedt dieses Modul bei jedem Start.

import {
  closeSync, linkSync, openSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync,
} from 'node:fs';
import { randomBytes } from 'node:crypto';

/** Fehler, die unter Windows nur heissen: gerade hat sie ein anderer offen. */
const VORUEBERGEHEND = new Set(['EPERM', 'EBUSY', 'EACCES']);

/** Kurze Pause ohne async - alle Aufrufer sind synchron. */
export function schlafe(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

/**
 * Schreibt eine Datei so, dass ein Leser immer den alten oder den neuen Stand
 * sieht, nie einen halben.
 *
 * @param {string} pfad
 * @param {string} inhalt
 * @param {{modus?: number}} [optionen]
 * modus: Dateirechte, etwa 0o600 fuer Dateien mit Geheimnissen.
 * @throws wenn das Umbenennen auch nach der Wiederholung scheitert.
 */
export function schreibeAtomar(pfad, inhalt, { modus = 0o644 } = {}) {
  const temp = `${pfad}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`;
  try {
    writeFileSync(temp, inhalt, { encoding: 'utf8', mode: modus });
    for (let versuch = 0; ; versuch++) {
      try {
        renameSync(temp, pfad);
        return;
      } catch (fehler) {
        // Windows verweigert das Ersetzen, solange ein Leser die Datei offen
        // hat. Das ist in Millisekunden vorbei.
        if (!VORUEBERGEHEND.has(fehler.code) || versuch >= 40) throw fehler;
        schlafe(5 + Math.floor(Math.random() * 20));
      }
    }
  } catch (fehler) {
    try { unlinkSync(temp); } catch { /* gab es nicht */ }
    throw fehler;
  }
}

/**
 * Liest ein JSON-Objekt.
 *
 * Eine fehlende Datei ist leer. Eine unlesbare wird kurz wiederholt, denn ein
 * Schreiber mit aelterem Stand kuerzt sie noch. Bleibt sie kaputt, ist das
 * Ergebnis ebenfalls leer - eine Sitzung soll daran nicht scheitern.
 *
 * @param {string} pfad
 * @returns {object}
 */
export function leseJson(pfad) {
  for (let versuch = 0; versuch < 6; versuch++) {
    try {
      const d = JSON.parse(readFileSync(pfad, 'utf8'));
      return d && typeof d === 'object' && !Array.isArray(d) ? d : {};
    } catch (fehler) {
      if (fehler.code === 'ENOENT') return {};
      if (versuch < 5) schlafe(10);
    }
  }
  return {};
}

/** So alt darf eine Sperre werden, bevor sie als verwaist gilt. */
const SPERRE_VERFALL_MS = 10_000;

/** Raeumt eine verwaiste Sperre weg, ohne eine frische zu treffen. */
function loeseVerwaiste(sperre, verfall) {
  let kennung;
  try {
    if (Date.now() - statSync(sperre).mtimeMs < verfall) return;
    kennung = readFileSync(sperre, 'utf8');
  } catch {
    return; // inzwischen freigegeben
  }
  // Umbenennen statt loeschen: zwischen Pruefung und Zugriff kann ein anderer
  // die alte Sperre schon ersetzt haben. Was wir dann in der Hand halten, ist
  // seine frische - und die geht zurueck.
  const beiseite = `${sperre}.${process.pid}.${randomBytes(4).toString('hex')}.alt`;
  try {
    renameSync(sperre, beiseite);
    if (readFileSync(beiseite, 'utf8') !== kennung) linkSync(beiseite, sperre);
  } catch { /* der naechste Versuch entscheidet */ }
  try { unlinkSync(beiseite); } catch { /* gab es nicht */ }
}

/**
 * Fuehrt eine Funktion aus, waehrend kein anderer Prozess dieselbe Datei aendert.
 *
 * Die Sperre ist eine Datei daneben. Stirbt ihr Besitzer, verfaellt sie.
 *
 * @template T
 * @param {string} pfad  Die geschuetzte Datei.
 * @param {() => T} aktion  Synchron, soll in Millisekunden fertig sein.
 * @param {{frist?: number, verfall?: number, notfalls?: boolean}} [optionen]
 * notfalls: nach Ablauf der Frist trotzdem ausfuehren. Fuer den Sitzungsstart -
 * dort ist kein Name schlimmer als ein ungesicherter Schreibvorgang.
 * @returns {T}
 */
export function mitSperre(pfad, aktion, { frist = 2000, verfall = SPERRE_VERFALL_MS, notfalls = false } = {}) {
  const sperre = `${pfad}.lock`;
  const kennung = `${process.pid}-${randomBytes(8).toString('hex')}`;
  const bis = Date.now() + frist;
  let gehalten = false;
  for (;;) {
    let fd;
    try {
      fd = openSync(sperre, 'wx');
      writeFileSync(fd, kennung, 'utf8');
      gehalten = true;
      break;
    } catch (fehler) {
      if (fehler.code !== 'EEXIST' && !VORUEBERGEHEND.has(fehler.code)) {
        if (notfalls) break;
        throw fehler;
      }
    } finally {
      if (undefined !== fd) closeSync(fd);
    }
    loeseVerwaiste(sperre, verfall);
    if (Date.now() >= bis) {
      if (notfalls) break;
      throw new Error(`Die Datei ist gerade gesperrt: ${pfad}`);
    }
    schlafe(5 + Math.floor(Math.random() * 20));
  }

  try {
    return aktion();
  } finally {
    if (gehalten) gibFrei(sperre, kennung);
  }
}

/** Loescht die Sperre, aber nur die eigene. */
function gibFrei(sperre, kennung) {
  for (let versuch = 0; versuch < 20; versuch++) {
    try {
      if (readFileSync(sperre, 'utf8') === kennung) unlinkSync(sperre);
      return;
    } catch (fehler) {
      if (!VORUEBERGEHEND.has(fehler.code)) return;
      schlafe(5);
    }
  }
}
