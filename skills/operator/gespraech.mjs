#!/usr/bin/env node
// Das Gespraech einer Sitzung, stueckweise aus ihrem Transkript gelesen.
//
//   node gespraech.mjs --session <id>                 der juengste Abschnitt
//   node gespraech.mjs --session <id> --from <byte>   was seitdem dazukam
//   node gespraech.mjs --session <id> --before <byte> der Abschnitt davor
//   ... --host SENZA                                  dasselbe ueber ssh
//
// WARUM ABSCHNITTE: Transkripte werden gross, das groesste auf RAINBOW hatte am
// 30.12.2026 189 MB. Gelesen wird deshalb vom Ende her, und danach nur das Neue.
// Die Marken sind Byte-Versaetze, weil die Datei nur angehaengt wird.

import { execFile } from 'node:child_process';
import { closeSync, fstatSync, openSync, readSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { gueltigerRechner, gueltigeSitzung } from './pruefung.mjs';
import { findeTranskript } from './transkript.mjs';

const execFileAsync = promisify(execFile);

/** So viele Eintraege soll ein Abschnitt mindestens haben. */
export const ABSCHNITT = 80;

/** Hoechstens so viel wird fuer einen Abschnitt gelesen, danach geht es mit --before weiter. */
export const LESEGRENZE = 32 * 1024 * 1024;

const SCHRITT = 1024 * 1024;

/** Laengere Texte werden gekuerzt - eine eingefuegte Logdatei gehoert nicht in die Ansicht. */
export const TEXTGRENZE = 20_000;

const ZEILENENDE = 0x0a;

const kurz = (text, grenze = TEXTGRENZE) => (
  text.length > grenze ? `${text.slice(0, grenze)}\n[...]` : text
);

const einzeilig = (text, grenze = 200) => {
  const zeile = String(text ?? '').replace(/\s+/g, ' ').trim();
  return zeile.length > grenze ? `${zeile.slice(0, grenze - 3)}...` : zeile;
};

/** Was der Anwender getippt hat, ohne die Beigaben von Claude Code. */
export function nutzertext(roh) {
  const befehl = roh.match(/<command-name>\s*([\s\S]*?)\s*<\/command-name>/);
  if (befehl) {
    const werte = roh.match(/<command-args>\s*([\s\S]*?)\s*<\/command-args>/);
    return `${befehl[1]} ${werte ? werte[1] : ''}`.trim();
  }
  return roh
    .replace(/<system-reminder>[\s\S]*?<\/system-reminder>/g, '')
    .replace(/<\/?pasted_content\b[^>]*>/g, '')
    .replace(/\[Image[^\]]*\]/g, '[Bild]')
    .trim();
}

function textAus(inhalt) {
  if (typeof inhalt === 'string') return inhalt;
  if (!Array.isArray(inhalt)) return '';
  return inhalt
    .filter((b) => b?.type === 'text' && typeof b.text === 'string')
    .map((b) => b.text)
    .join('\n');
}

/** Eine Zeile zu einem Werkzeugaufruf: lieber die Beschreibung als der rohe Befehl. */
export function werkzeugzeile(eingabe) {
  const e = eingabe && typeof eingabe === 'object' ? eingabe : {};
  const frage = Array.isArray(e.questions) ? e.questions[0]?.question : '';
  const wert = e.description || e.file_path || e.notebook_path || e.pattern || e.query
    || e.url || e.skill || frage || e.summary || e.command
    || Object.values(e).find((w) => typeof w === 'string') || '';
  return einzeilig(wert);
}

function vonAussen(herkunft, text) {
  if (herkunft?.kind === 'task-notification' || text.startsWith('<task-notification>')) {
    const kern = text.match(/<summary>([\s\S]*?)<\/summary>/);
    return kern ? [{ art: 'hinweis', text: einzeilig(kern[1]) }] : [];
  }
  if (herkunft?.kind === 'peer') {
    const huelle = text.match(/<cross-session-message\b[^>]*>([\s\S]*?)<\/cross-session-message>/);
    const name = herkunft.name || text.match(/from-name="([^"]*)"/)?.[1] || '';
    const rumpf = String(herkunft.body || (huelle ? huelle[1] : text)).trim();
    return rumpf ? [{ art: 'post', von: String(name), text: kurz(rumpf) }] : [];
  }
  return null;
}

/**
 * Macht aus einer Transkriptzeile, was davon im Gespraech zu sehen ist.
 *
 * Die Arten: nutzer, agent, werkzeug, fehler, post (andere Sitzung), hinweis,
 * rueckblick (schreibt Claude Code selbst) und schnitt (Kontext verdichtet).
 * Gedanken, Anhaenge und Werkzeugausgaben fehlen - dort steht der Dateiinhalt.
 */
export function eintraegeAus(zeile) {
  if (zeile.isSidechain) return [];
  const inhalt = zeile.message?.content;

  if (zeile.type === 'assistant' && Array.isArray(inhalt)) {
    const aus = [];
    for (const b of inhalt) {
      if (b?.type === 'text' && String(b.text ?? '').trim()) {
        aus.push({ art: 'agent', text: kurz(b.text.trim()) });
      } else if (b?.type === 'tool_use') {
        const datei = ['Edit', 'Write', 'NotebookEdit'].includes(b.name)
          ? String(b.input?.file_path || b.input?.notebook_path || '') : '';
        aus.push({
          art: 'werkzeug', werkzeug: String(b.name), text: werkzeugzeile(b.input),
          ...(datei ? { datei } : {}),
        });
      }
    }
    return aus;
  }

  if (zeile.type === 'user') {
    if (zeile.isCompactSummary) return [];
    if (Array.isArray(inhalt) && inhalt.some((b) => b?.type === 'tool_result')) {
      return inhalt
        .filter((b) => b?.type === 'tool_result' && b.is_error)
        .map((b) => ({ art: 'fehler', text: einzeilig(textAus(b.content)) }))
        .filter((e) => e.text);
    }
    const roh = textAus(inhalt);
    const fremd = vonAussen(zeile.origin, roh);
    if (fremd) return fremd;
    if (zeile.isMeta || roh.startsWith('<local-command-')) return [];
    const text = nutzertext(roh);
    return text ? [{ art: 'nutzer', text: kurz(text) }] : [];
  }

  if (zeile.type === 'attachment' && zeile.attachment?.type === 'queued_command') {
    // Waehrend der Arbeit getippt: steht nur als Anhang im Transkript.
    const roh = textAus(zeile.attachment.prompt);
    const fremd = vonAussen(zeile.attachment.origin, roh);
    if (fremd) return fremd;
    const text = zeile.attachment.isMeta ? '' : nutzertext(roh);
    return text ? [{ art: 'nutzer', text: kurz(text) }] : [];
  }

  if (zeile.type === 'system') {
    if (zeile.subtype === 'away_summary') {
      const text = String(zeile.content ?? '').replace(/\s*\(turn off recaps in \/config\)\s*$/, '');
      return text.trim() ? [{ art: 'rueckblick', text: text.trim() }] : [];
    }
    if (zeile.subtype === 'compact_boundary') return [{ art: 'schnitt', text: '' }];
  }
  return [];
}

/** Zerlegt einen Puffer aus ganzen Zeilen, der bei Byte `basis` der Datei beginnt. */
function zerlege(puffer, basis) {
  const aus = [];
  let start = 0;
  while (start < puffer.length) {
    let ende = puffer.indexOf(ZEILENENDE, start);
    if (ende < 0) ende = puffer.length;
    let zeile = null;
    try {
      zeile = JSON.parse(puffer.toString('utf8', start, ende));
    } catch { /* leere oder beschaedigte Zeile */ }
    if (zeile && typeof zeile === 'object') {
      const zeit = String(zeile.timestamp || zeile.attachment?.timestamp || '');
      eintraegeAus(zeile).forEach((e, teil) => {
        aus.push({ ort: basis + start, teil, zeit, ...e });
      });
    }
    start = ende + 1;
  }
  return aus;
}

function lies(fd, von, bis) {
  const puffer = Buffer.alloc(bis - von);
  let voll = 0;
  while (voll < puffer.length) {
    const n = readSync(fd, puffer, voll, puffer.length - voll, von + voll);
    if (!n) break;
    voll += n;
  }
  return puffer.subarray(0, voll);
}

/** Der Abschnitt vor Byte `bis`. Liest rueckwaerts, bis genug beisammen ist. */
function rueckwaerts(fd, bis, { anzahl, grenze }) {
  let von = bis;
  let rest = Buffer.alloc(0);
  let eintraege = [];
  let anfang = bis;
  while (von > 0) {
    const neu = Math.max(0, von - SCHRITT);
    const block = Buffer.concat([lies(fd, neu, von), rest]);
    von = neu;
    // Die erste Zeile ist angeschnitten, solange der Dateianfang nicht erreicht ist.
    const schnitt = von === 0 ? 0 : block.indexOf(ZEILENENDE) + 1;
    if (von > 0 && schnitt === 0) {
      rest = block;
      continue;
    }
    rest = block.subarray(0, schnitt);
    eintraege = [...zerlege(block.subarray(schnitt), von + schnitt), ...eintraege];
    anfang = von + schnitt;
    // Ohne den letzten Auftrag fehlte dem Recap sein Anlass.
    const genug = eintraege.length >= anzahl && eintraege.some((e) => e.art === 'nutzer');
    if (genug || bis - anfang >= grenze) break;
  }
  return { anfang, eintraege };
}

/** Byte hinter dem letzten Zeilenende. Dahinter schreibt Claude Code gerade noch. */
function letztesZeilenende(fd, groesse) {
  let bis = groesse;
  while (bis > 0) {
    const von = Math.max(0, bis - SCHRITT);
    const stelle = lies(fd, von, bis).lastIndexOf(ZEILENENDE);
    if (stelle >= 0) return von + stelle + 1;
    bis = von;
  }
  return 0;
}

/**
 * Liest einen Abschnitt des Gespraechs.
 *
 * @param {string} pfad Transkriptdatei.
 * @param {{ab?: number, vor?: number, anzahl?: number, grenze?: number}} lage
 * ab: nur was hinter diesem Byte steht. vor: der Abschnitt davor. Ohne beides der juengste.
 * @returns {{anfang: number, ende: number, neu: boolean, eintraege: object[]}}
 * neu heisst: der Abschnitt schliesst nicht an `ab` an und ersetzt das Bisherige.
 */
export function leseGespraech(pfad, { ab, vor, anzahl = ABSCHNITT, grenze = LESEGRENZE } = {}) {
  const fd = openSync(pfad, 'r');
  try {
    const ende = letztesZeilenende(fd, fstatSync(fd).size);
    if (vor !== undefined) {
      const bis = Math.min(vor, ende);
      return { ...rueckwaerts(fd, bis, { anzahl, grenze }), ende: bis, neu: false };
    }
    if (ab !== undefined && ab <= ende && ende - ab <= grenze) {
      return { anfang: ab, ende, neu: false, eintraege: zerlege(lies(fd, ab, ende), ab) };
    }
    return { ...rueckwaerts(fd, ende, { anzahl, grenze }), ende, neu: true };
  } finally {
    closeSync(fd);
  }
}

/** Fragt denselben Befehl auf einem anderen Rechner ab. */
async function vonFerne(host, werte) {
  // "sanctuary" wie bei allen Aufrufen ueber ssh: der Name gilt auf jedem Rechner.
  // Alle Werte sind geprueft: ssh reicht sie als EINEN String an die dortige Shell.
  const kern = `sanctuary transcript ${werte.join(' ')}`;
  let letzter = '';
  for (const befehl of [kern, `bash -lc "${kern}"`]) {
    try {
      const { stdout } = await execFileAsync(
        'ssh',
        ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', host.toLowerCase(), befehl],
        { timeout: 20_000, maxBuffer: 64 * 1024 * 1024 },
      );
      return JSON.parse(stdout);
    } catch (fehler) {
      if (/Unbekannter Befehl/.test(`${fehler.stderr}${fehler.stdout}`)) {
        return { fehler: `Chatterdome auf ${host} ist zu alt und kennt den Befehl noch nicht.` };
      }
      letzter = String(fehler.stderr || fehler.message || '').split('\n').find((z) => z.trim()) || '';
      if (/connect|timed out|refused|resolve/i.test(letzter)) break;
    }
  }
  return { fehler: letzter.trim() || `${host} ist nicht erreichbar.` };
}

async function main(argv) {
  const wert = (name) => {
    const i = argv.indexOf(name);
    return i < 0 ? undefined : argv[i + 1];
  };
  const sitzung = wert('--session');
  const host = wert('--host');
  const marken = {};
  for (const [flag, feld] of [['--from', 'ab'], ['--before', 'vor']]) {
    const roh = wert(flag);
    if (roh === undefined) {
      if (argv.includes(flag)) return { fehler: `${flag} braucht eine Zahl.` };
      continue;
    }
    if (!/^\d{1,15}$/.test(roh)) return { fehler: `${flag} braucht eine Zahl.` };
    marken[feld] = Number(roh);
  }
  if (!sitzung || !gueltigeSitzung(sitzung)) return { fehler: 'Es fehlt eine gültige --session.' };
  if (host !== undefined) {
    if (!gueltigerRechner(host)) return { fehler: `Ungültiger Rechnername: ${host}` };
    const werte = ['--session', sitzung];
    if (marken.ab !== undefined) werte.push('--from', marken.ab);
    if (marken.vor !== undefined) werte.push('--before', marken.vor);
    return vonFerne(host, werte);
  }
  const pfad = findeTranskript(sitzung);
  if (!pfad) return { fehler: 'Zu dieser Sitzung gibt es noch kein Transkript.' };
  try {
    return leseGespraech(pfad, marken);
  } catch (fehler) {
    return { fehler: `Transkript nicht lesbar: ${fehler.message}` };
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  // Ein Fehler steht im JSON, der Exit-Code bleibt 0: so kommt sein Wortlaut
  // auch ueber ssh unveraendert an.
  process.stdout.write(`${JSON.stringify(await main(process.argv.slice(2)))}\n`);
}
