// Sofortzustellung in eine laufende Claude-Sitzung ueber ihren Inbox-Socket.
//
// ANLASS: Bis hierher war die Zustellung eine Bringschuld des Empfaengers - der
// Stop-Hook sah nach, ob etwas anliegt. Eine wartende Instanz erfuhr von einem
// Auftrag also erst, wenn sie das naechste Mal von sich aus zum Halten kam.
//
// Seit Claude Code 2.1.224 (macOS, Linux) und 2.1.234 (natives Windows) bindet
// jede Sitzung einen Eingang, in den von aussen geschrieben werden darf: einen
// Unix-Socket, unter Windows eine Named Pipe. Damit wird aus der Bringschuld
// ein echter Push: der Auftrag landet sofort in der Sitzung, auch wenn sie
// gerade nur wartet. Node verbindet sich mit connect() auf beide gleich.
//
// DIE AUTH-ZEILE {"type":"auth","token":"..."} steht als erste auf der Leitung.
// Auf macOS und Linux ist sie freiwillig, unter Windows PFLICHT: ohne sie
// schliesst Claude Code die Verbindung und verwirft alles. Das Schreiben
// gelingt trotzdem, von hier aus saehe es wie eine Zustellung aus - deshalb
// wird es dort ohne Token gar nicht erst versucht.
// https://code.claude.com/docs/en/cross-session-messaging.md
//
// PROTOKOLL (am 09.08.2026 auf senza ermittelt): zeilenweises JSON auf den
// Socket, eine Nachricht je Zeile. Die Form steht nicht in der Doku, wohl aber
// in der Info-Zeile, die Claude Code beim Binden selbst ausgibt:
//
//   {"type":"user","message":{"role":"user","content":"hallo"}}
//
// WICHTIG - die Empfaengersitzung muss "crossSessionInbound": "accept" haben.
// Eine Einspeisung von aussen teilt keinen Berechtigungsmodus mit, und eine
// Sitzung im Bypass-Modus haelt so eine Nachricht dann zur Freigabe zurueck.
// Sie kommt also an, aber der Anwender muss sie erst bestaetigen. Siehe
// starte.mjs, das den Wert beim Start mitgibt.

import { join } from 'node:path';
import { connect } from 'node:net';
import { leseJson, mitSperre, schreibeAtomar } from './ablage.mjs';

/** Wie lange ein Zustellversuch hoechstens dauern darf, in Millisekunden. */
const FRIST = 3000;

const pfadTabelle = (datenDir) => join(datenDir, 'sockets.json');

/** Schreibt die Tabelle. Nur fuer den Benutzer lesbar, sie enthaelt die Token. */
function speichere(datenDir, tabelle) {
  schreibeAtomar(pfadTabelle(datenDir), `${JSON.stringify(tabelle, null, 1)}\n`, { modus: 0o600 });
}

/**
 * Liest die Zuordnung Session-ID zu Socket-Pfad.
 *
 * Bewusst eine eigene Datei neben namen.json und nicht ein weiteres Feld darin:
 * der Socket ist fluechtiger Zustand, der mit der Sitzung stirbt, waehrend
 * namen.json die Pacht fuehrt. Ausserdem lesen Operator, Statuszeile und Hooks
 * namen.json - ein Formatwechsel dort traefe alle drei.
 *
 * @param {string} datenDir
 * Datenverzeichnis des Rechners.
 * @returns {Record<string,string>}
 * Zuordnung Session-ID zu Socket-Pfad. Leer, wenn die Datei fehlt oder kaputt
 * ist - ein unlesbarer Socketstand darf den Bus nie anhalten, er faellt dann
 * auf den Stop-Hook zurueck.
 */
export function ladeSockets(datenDir) {
  return leseJson(pfadTabelle(datenDir));
}

/** So lange bleibt ein neuer Eintrag vom Aufraeumen verschont. */
export const SCHONFRIST_MS = 10 * 60 * 1000;

/**
 * Haelt den Socket einer Sitzung fest.
 *
 * Wird vom SessionStart-Hook aufgerufen. Claude Code exportiert den Pfad als
 * CLAUDE_CODE_MESSAGING_SOCKET, und zwar bevor irgendein Hook laeuft.
 *
 * @param {string} datenDir
 * Datenverzeichnis des Rechners.
 * @param {string} sessionId
 * Sitzung, zu der der Socket gehoert.
 * @param {string} pfad
 * Socket-Pfad aus der Umgebung.
 * @returns {boolean}
 * true, wenn geschrieben wurde.
 */
export function merkeSocket(datenDir, sessionId, pfad, token = '') {
  if (!sessionId || !pfad) return false;
  // Seit dem 21.08.2026 ein Objekt statt eines blossen Pfades: der Token
  // gehoert dazu, siehe eintrag(). Gelesen werden weiterhin beide Formen.
  // "seit" schuetzt den frischen Eintrag vor dem Aufraeumen anderer Sitzungen,
  // siehe raeumeSockets.
  const neu = token ? { pfad, token, seit: Date.now() } : { pfad, seit: Date.now() };
  try {
    return mitSperre(pfadTabelle(datenDir), () => {
      const tabelle = ladeSockets(datenDir);
      const vorher = eintrag(tabelle[sessionId]);
      if (vorher.pfad !== pfad || vorher.token !== token) {
        tabelle[sessionId] = neu;
        speichere(datenDir, tabelle);
      }
      return true;
    });
  } catch {
    return false;
  }
}

/**
 * Normalisiert einen Tabelleneintrag auf { pfad, token }.
 *
 * Bis zum 21.08.2026 stand dort nur der Pfad als Zeichenkette. Beide Formen
 * muessen lesbar bleiben, sonst verliert jede laufende Sitzung ihren Eintrag
 * in dem Moment, in dem der Bus aktualisiert wird.
 *
 * DER TOKEN IST EIN GEHEIMNIS. Claude Code exportiert ihn je Sitzung als
 * CLAUDE_CODE_MESSAGING_TOKEN, damit ein eigenes Kind sich beim Einspeisen
 * ausweisen kann - ohne ihn behandelt die Sitzung die Nachricht als
 * unbeglaubigt und haelt sie im Bypass-Modus zur Freigabe zurueck (Anthropics
 * Doku, Abschnitt "own-child messages"). Er gehoert deshalb weder in eine
 * Ausgabe noch in ein Protokoll, und die Tabelle liegt bewusst unter
 * ~/.claude/bus, also ausserhalb jedes Repos.
 */
export function eintrag(wert) {
  if (typeof wert === 'string') return { pfad: wert, token: '' };
  if (wert && typeof wert === 'object') {
    return { pfad: String(wert.pfad || ''), token: String(wert.token || '') };
  }
  return { pfad: '', token: '' };
}

/**
 * Entfernt Sitzungen, die es nicht mehr gibt.
 *
 * Ohne das waechst die Tabelle unbegrenzt, und schlimmer: ein Socket-Pfad wird
 * nach der PID benannt, und PIDs werden wiederverwendet. Ein alter Eintrag
 * koennte also irgendwann auf einen fremden Prozess zeigen.
 *
 * @param {string} datenDir
 * Datenverzeichnis des Rechners.
 * @param {Set<string>|string[]} lebende
 * Session-IDs, die noch laufen.
 * @returns {number}
 * Anzahl der entfernten Eintraege.
 */
export function raeumeSockets(datenDir, lebende, { jetzt = Date.now(), schonfrist = SCHONFRIST_MS } = {}) {
  const aktiv = lebende instanceof Set ? lebende : new Set(lebende);
  // Eine leere Liste bedeutet NICHT "nichts laeuft" - sie kann auch aus einem
  // Fehler stammen. Wer daraus loescht, nimmt allen Sitzungen ihren Socket.
  // Dieselbe Vorsicht wie beim Namensaufraeumen in whoami.mjs.
  if (aktiv.size === 0) return 0;

  try {
    return mitSperre(pfadTabelle(datenDir), () => raeumeUnterSperre(datenDir, aktiv, jetzt, schonfrist));
  } catch {
    return 0;
  }
}

/** Der Teil von raeumeSockets, der nicht unterbrochen werden darf. */
function raeumeUnterSperre(datenDir, aktiv, jetzt, schonfrist) {
  const tabelle = ladeSockets(datenDir);
  const vorher = Object.keys(tabelle).length;
  for (const [sid, wert] of Object.entries(tabelle)) {
    if (aktiv.has(sid)) continue;
    // Eine frisch gestartete Sitzung steht noch nicht in der Instanzliste -
    // Claude Code legt sessions/<pid>.json erst einige Sekunden nach dem
    // SessionStart-Hook an. Ohne die Schonfrist kann der Hook einer
    // gleichzeitig gestarteten Sitzung genau diesen Eintrag loeschen. Am
    // 28.09.2026 blieb so einer von drei Diskussions-Agenten ohne Socket und
    // bekam keinen Auftrag zugestellt (Ursache wahrscheinlich, nicht belegt).
    const seit = wert && typeof wert === 'object' ? Number(wert.seit) || 0 : 0;
    if (seit && jetzt - seit < schonfrist) continue;
    delete tabelle[sid];
  }
  const entfernt = vorher - Object.keys(tabelle).length;
  if (entfernt > 0) speichere(datenDir, tabelle);
  return entfernt;
}

/**
 * Baut die Nutzlast fuer den Socket.
 *
 * Ausgelagert, damit der Test die Form pruefen kann, ohne einen Socket zu
 * brauchen. Der abschliessende Zeilenumbruch ist Teil des Protokolls - der
 * Empfaenger trennt an \n.
 *
 * @param {string} text
 * Was die Sitzung lesen soll.
 * @returns {string}
 * Eine Zeile JSON samt Umbruch.
 */
export function nutzlast(text) {
  return `${JSON.stringify({ type: 'user', message: { role: 'user', content: text } })}\n`;
}

/**
 * Schreibt einen Text in den Socket einer laufenden Sitzung.
 *
 * Schlaegt bewusst LEISE fehl und meldet den Grund als Rueckgabewert, statt zu
 * werfen: der Aufrufer hat den Auftrag zu diesem Zeitpunkt schon in der
 * Datenbank, die Sofortzustellung ist nur die Abkuerzung. Misslingt sie, holt
 * der Stop-Hook den Auftrag wie bisher ab - es geht nichts verloren.
 *
 * @param {string} pfad
 * Socket-Pfad der Zielsitzung.
 * @param {string} text
 * Nachrichtentext.
 * @returns {Promise<string>}
 * Leerer String bei Erfolg, sonst der Grund.
 */
export function schreibeInSocket(pfad, text, token = '', system = process.platform) {
  return new Promise((fertig) => {
    if (!pfad) return fertig('kein Socket bekannt');
    if ('win32' === system && !token) return fertig('ohne Token nimmt die Sitzung unter Windows nichts an');

    let erledigt = false;
    const ende = (grund) => {
      if (erledigt) return;
      erledigt = true;
      try { verbindung.destroy(); } catch { /* schon zu */ }
      fertig(grund);
    };

    const verbindung = connect(pfad, () => {
      // Der Auth-Frame MUSS die erste Zeile der Verbindung sein, siehe oben.
      const auth = token ? JSON.stringify({ type: 'auth', token }) + '\n' : '';
      verbindung.write(auth + nutzlast(text), (fehler) => {
        // Erst nach dem Schreiben schliessen. Ein sofortiges destroy() nach
        // write() kann die Nutzlast abschneiden, bevor sie den Empfaenger
        // erreicht - write() ist gepuffert.
        if (fehler) return ende(`Schreiben fehlgeschlagen: ${fehler.message}`);
        verbindung.end();
        ende('');
      });
    });

    // ENOENT heisst: die Sitzung ist weg und hat ihren Socket abgeraeumt. Das
    // ist kein Fehler, sondern der Normalfall fuer einen veralteten Eintrag.
    verbindung.on('error', (fehler) => ende(
      fehler.code === 'ENOENT' ? 'Sitzung läuft nicht mehr' : fehler.message,
    ));
    verbindung.setTimeout(FRIST, () => ende('Zeitüberschreitung'));
  });
}

/**
 * Stellt einem Empfaenger sofort zu, sofern das hier geht.
 *
 * Die eine Stelle, an der alle Bedingungen zusammenkommen - Einstellung,
 * bekannte Sitzung, erreichbarer Socket. Der Aufrufer bekommt ein
 * Ergebnis, das er dem Anwender direkt zeigen kann.
 *
 * @param {object} lage
 * @param {string} lage.datenDir   Datenverzeichnis des Rechners.
 * @param {string} lage.sessionId  Zielsitzung, oder leer wenn unbekannt.
 * @param {string} lage.text       Nachrichtentext.
 * @param {string} lage.modus      'auto', 'socket' oder 'stop-hook'.
 * @returns {Promise<{zugestellt: boolean, grund: string}>}
 * grund ist leer, wenn zugestellt wurde, sonst die Erklaerung.
 */
export async function sofortZustellen({ datenDir, sessionId, text, modus }) {
  if (modus === 'stop-hook') return { zugestellt: false, grund: 'per Einstellung abgeschaltet' };
  if (!sessionId) return { zugestellt: false, grund: 'Empfänger ist keiner Sitzung zugeordnet' };

  const { pfad, token } = eintrag(ladeSockets(datenDir)[sessionId]);
  if (!pfad) return { zugestellt: false, grund: 'für diese Sitzung ist kein Socket hinterlegt' };

  const fehler = await schreibeInSocket(pfad, text, token);
  return { zugestellt: !fehler, grund: fehler };
}
