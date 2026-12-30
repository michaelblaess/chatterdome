// Wer steckt hinter einer PID, und lebt er noch?
//
// Bewusst ein eigenes Modul nach dem Muster von instanzen.mjs und pool.mjs:
// neustart.mjs braucht dieselbe Pruefung wie "operator stop", koennte sie aber
// nicht aus operator.mjs holen, ohne dessen CLI-Teil mitzuladen.

import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { platform } from 'node:os';

/**
 * Ermittelt den Namen des Programms hinter einer PID.
 *
 * Bewusst fail-closed gebaut: laesst sich der Name nicht feststellen, kommt
 * eine leere Zeichenkette zurueck und der Aufrufer bricht ab. Ein
 * verweigerter Stop ist aergerlich, ein Signal an den falschen Prozess ist
 * teuer.
 *
 * @param {number|string} pid  Prozesskennung.
 * @returns {string}  Kleingeschriebener Programmname, leer wenn unbekannt.
 */
export function prozessName(pid) {
  const nummer = Number(pid);
  if (!Number.isInteger(nummer) || nummer <= 0) return '';
  try {
    if (platform() === 'win32') {
      const aus = execFileSync('tasklist', ['/FI', `PID eq ${nummer}`, '/FO', 'CSV', '/NH'],
        { encoding: 'utf8', timeout: 5000, stdio: ['ignore', 'pipe', 'ignore'] });
      // Ohne Treffer meldet tasklist einen Hinweistext statt einer CSV-Zeile.
      const treffer = aus.match(/^"([^"]+)"/m);
      return treffer ? treffer[1].toLowerCase() : '';
    }
    // Die volle Kommandozeile, nicht "comm": Claude Code laeuft auf Linux als
    // Node-Programm, der blosse Prozessname waere dort "node". Im Argument
    // steht dagegen der Pfad zum claude-Skript.
    const aus = execFileSync('ps', ['-p', String(nummer), '-o', 'args='],
      { encoding: 'utf8', timeout: 5000, stdio: ['ignore', 'pipe', 'ignore'] });
    return aus.trim().toLowerCase();
  } catch {
    return '';
  }
}

/**
 * Gehoert diese PID zu einer Claude-Code-Sitzung?
 *
 * Die Frage vor jedem Signal. Die PID stammt aus einer Momentaufnahme; ist die
 * Instanz dazwischen ausgestiegen, kann das Betriebssystem dieselbe Nummer
 * laengst neu vergeben haben - unter Windows geschieht das schnell.
 */
export function istClaude(pid) {
  return prozessName(pid).includes('claude');
}

/**
 * Lebt der Prozess noch?
 *
 * Signal 0 stellt nichts zu, es prueft nur die Existenz. EPERM bedeutet
 * "lebt, gehoert aber jemand anderem" und zaehlt deshalb als lebend.
 */
export function laeuft(pid) {
  const nummer = Number(pid);
  if (!Number.isInteger(nummer) || nummer <= 0) return false;
  try {
    process.kill(nummer, 0);
    return true;
  } catch (fehler) {
    return fehler.code === 'EPERM';
  }
}

/** Zwischen Prozessstart und startedAt liegen Sekunden, nie eine Minute. */
const START_TOLERANZ_MS = 60_000;

/**
 * Ist diese PID unter Linux nachweislich an ein anderes Programm vergeben?
 *
 * Reine Dateizugriffe auf /proc, deshalb billig genug fuer jede Abfrage. Beide
 * Bedingungen muessen zutreffen: ein anderer Name allein koennte ein Wrapper
 * sein, ein spaeterer Start allein eine nachgestellte Uhr.
 */
function linuxFremd(eintrag) {
  try {
    const befehl = readFileSync(`/proc/${eintrag.pid}/cmdline`, 'utf8').toLowerCase();
    if (!befehl || befehl.includes('claude')) return false;
    // Feld 22 ist die Startzeit in Ticks seit dem Hochfahren. Der Name in
    // Feld 2 darf Leerzeichen und Klammern enthalten, gezaehlt wird dahinter.
    const stat = readFileSync(`/proc/${eintrag.pid}/stat`, 'utf8');
    const ticks = Number(stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19]);
    const hoch = Number(readFileSync('/proc/stat', 'utf8').match(/^btime (\d+)/m)?.[1]);
    const start = (hoch + ticks / 100) * 1000;
    return Number.isFinite(start) && Number(eintrag.startedAt) > 0
      && start > Number(eintrag.startedAt) + START_TOLERANZ_MS;
  } catch {
    return false;
  }
}

/**
 * Gehoert die PID eines Sitzungseintrags nachweislich NICHT mehr zu dieser Sitzung?
 *
 * "false" heisst nur: kein Gegenbeweis. Wer den braucht, bekommt ihn nicht von
 * einer PID allein - Windows vergibt Nummern schnell neu, und die Datei unter
 * ~/.claude/sessions ueberlebt einen Absturz.
 *
 * @param {{pid: number, procStart?: string, startedAt?: number}} eintrag
 * Inhalt von ~/.claude/sessions/<pid>.json.
 * @param {{gruendlich?: boolean}} [optionen]
 * gruendlich startet notfalls einen Hilfsprozess (Windows gemessen 240 ms) und
 * ist deshalb den Stellen vorbehalten, an denen eine Verwechslung schadet:
 * senden, beenden, neu starten. Ohne den Schalter wird nur unter Linux geprueft.
 * @returns {boolean}
 */
export function istFremd(eintrag, { gruendlich = false } = {}) {
  if (platform() === 'linux') return linuxFremd(eintrag);
  if (!gruendlich) return false;
  const pid = Number(eintrag.pid);
  if (!Number.isInteger(pid) || pid <= 0) return false;
  if (platform() !== 'win32') {
    const name = prozessName(pid);
    return Boolean(name) && !name.includes('claude');
  }
  // procStart ist unter Windows die Startzeit als FILETIME, zeichengleich mit
  // ToFileTimeUtc() (am 30.12.2026 an einer laufenden Sitzung verglichen).
  if (!/^\d{17,19}$/.test(String(eintrag.procStart || ''))) return false;
  try {
    const start = execFileSync(
      'powershell',
      ['-NoProfile', '-NonInteractive', '-Command', `(Get-Process -Id ${pid}).StartTime.ToFileTimeUtc()`],
      { encoding: 'utf8', timeout: 5000, stdio: ['ignore', 'pipe', 'ignore'] },
    ).trim();
    return /^\d+$/.test(start) && start !== String(eintrag.procStart);
  } catch {
    return false;
  }
}
