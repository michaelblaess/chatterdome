// Eine Sitzung beenden und mit --resume in einem neuen Fenster fortsetzen -
// auch dann, wenn der Auftrag per ssh von einem anderen Rechner kommt.
//
// WOZU: Eine laufende Sitzung haelt ihre Claude-Version fest. Nach einem
// Update holt erst ein Neustart die installierte. Mit --resume bleibt das
// Gespraech erhalten, und weil die Sitzungskennung dieselbe bleibt, auch der
// Name - die Namenstabelle haengt an der Kennung, nicht am Fenster.
//
// DIE HUERDE IST DAS FENSTER, NICHT DAS BEENDEN. Beenden geht per ssh
// problemlos - es muss nur auch WIRKLICH GESCHEHEN, siehe beendeSitzung(). Ein
// Fenster dagegen braucht einen Desktop, und den hat eine ssh-Sitzung nicht:
//
//   Windows: der Aufruf laeuft im sshd-Dienstkontext (Session 0) und kommt an
//     keinen Desktop. Derselbe Ausweg wie bei shot.mjs - eine geplante
//     Aufgabe mit /IT, die im angemeldeten Benutzerkontext laeuft. Weil
//     schtasks keine wechselnden Argumente kennt, liegen sie in einer Datei,
//     die das Skript beim Lauf liest.
//   Linux/macOS: DISPLAY und XAUTHORITY sind in einer ssh-Sitzung nicht
//     gesetzt und werden aus der Prozessliste ermittelt (xUmgebung aus
//     shot.mjs, eine Quelle fuer beide Nutzer).
//
// Ausdruecklich KEIN tmux: das gibt es unter Windows nicht, und eine Sitzung
// darin waere auf dem Bildschirm auch nicht mehr zu sehen.

import { execFileSync, spawn } from 'node:child_process';
import {
  accessSync, constants, existsSync, mkdirSync, readFileSync, realpathSync, unlinkSync, writeFileSync,
} from 'node:fs';
import { homedir, hostname, platform } from 'node:os';
import { delimiter, dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { ladeInstanzen } from './instanzen.mjs';
import { ladeNamen } from './pool.mjs';
import { istClaude, istFremd, laeuft } from './prozess.mjs';
import { gueltigerRechner, gueltigeSitzung, schlichterOrdner } from './pruefung.mjs';
import { xUmgebung } from './shot.mjs';
import { fortsetzbar } from './transkript.mjs';

const HIER = dirname(fileURLToPath(import.meta.url));
const AUFGABE = 'ClaudeChatterdomeNeustart';
const R = '\x1b[0m', GRAU = '\x1b[38;5;244m', GRUEN = '\x1b[38;5;77m', ROT = '\x1b[38;5;203m';

/** Wie lange auf das Ergebnis der geplanten Aufgabe gewartet wird. */
const FRIST_MS = 20000;

function rechner() {
  return (process.env.COMPUTERNAME || hostname().split('.')[0]).toUpperCase();
}

function datenDir() {
  const dir = join(homedir(), '.claude', 'bus', rechner());
  mkdirSync(dir, { recursive: true });
  return dir;
}

/** Auftrag und Ergebnis der geplanten Aufgabe - der Umweg um schtasks herum. */
export function auftragsDatei() {
  return join(datenDir(), 'neustart-auftrag.json');
}

export function ergebnisDatei() {
  return join(datenDir(), 'neustart-ergebnis.json');
}

/**
 * Terminal-Kandidaten unter Linux, in der Reihenfolge des Vorzugs.
 *
 * Dieselben wie in kern/terminals.py, nur ohne die Auswahl durch den Anwender:
 * hier zaehlt allein, dass ueberhaupt eines aufgeht.
 *
 * @param {string} befehlszeile Was im Fenster laufen soll.
 * @param {string} wd Arbeitsverzeichnis.
 */
function terminalKandidaten(befehlszeile, wd) {
  return [
    ['gnome-terminal', [`--working-directory=${wd}`, '--', 'bash', '-lc', befehlszeile]],
    ['konsole', ['--workdir', wd, '-e', 'bash', '-lc', befehlszeile]],
    ['xfce4-terminal', [`--working-directory=${wd}`, '-e', `bash -lc '${befehlszeile}'`]],
    ['wezterm', ['start', '--cwd', wd, '--', 'bash', '-lc', befehlszeile]],
    ['alacritty', ['--working-directory', wd, '-e', 'bash', '-lc', befehlszeile]],
    ['kitty', ['--directory', wd, 'bash', '-lc', befehlszeile]],
    ['xterm', ['-e', `bash -lc '${befehlszeile}'`]],
  ];
}

/**
 * Baut die Befehlszeile, die im neuen Fenster laufen soll.
 *
 * exec ersetzt die Shell durch claude, damit kein zusaetzlicher bash-Prozess
 * zwischen Fenster und Sitzung haengt.
 */
export function resumeBefehl(sessionId) {
  const claude = process.env.CLAUDE_CODE_EXECPATH || 'claude';
  return `exec ${claude} --resume ${sessionId}`;
}

/** Wie lange nach dem SIGTERM auf das Verschwinden des Prozesses gewartet wird. */
const STERBEFRIST_MS = 8000;

/**
 * Beendet alle laufenden Prozesse dieser Sitzung.
 *
 * DAS IST DAS "NEU" IM NEUSTART, und es fehlte bis zum 16.08.2026. Der ferne
 * Weg oeffnete nur ein zweites Fenster mit --resume, ohne das erste zu
 * beenden. Ergebnis auf senza: zwei lebende Prozesse (PID 1319787 und
 * 3585570) auf DERSELBEN Sitzungskennung, beide im selben Transkript. Weil
 * die Namenstabelle an der Kennung haengt, trugen beide denselben Namen -
 * und die Tabelle der Oberflaeche stuerzte an der doppelten Zeilenkennung ab.
 *
 * Bewusst ueber ALLE Treffer statt ueber den ersten: genau dieser Zustand ist
 * ja der, den es aufzuraeumen gilt.
 *
 * Die Werkzeuge sind einspritzbar, damit der Test nicht auf echte Prozesse
 * angewiesen ist. Im Betrieb ruft niemand sie mit Argumenten auf.
 *
 * @param {string} sessionId Kennung der zu beendenden Sitzung.
 * @returns {string} Leer bei Erfolg, sonst der Grund.
 */
export function beendeSitzung(sessionId, werkzeuge = {}) {
  const {
    // jeProzess: hier zaehlt jeder einzelne Prozess. Die Vorgabe faltet zwei
    // Eintraege derselben Sitzung zusammen - dann bliebe genau der Prozess
    // stehen, dessentwegen aufgeraeumt wird.
    instanzen = () => ladeInstanzen({ jeProzess: true }),
    lebt = laeuft,
    fremd = (i) => istFremd(i, { gruendlich: true }),
    claude = istClaude,
    toete = (pid) => process.kill(pid, 'SIGTERM'),
    warte = schlafe,
    frist = STERBEFRIST_MS,
    selbst = process.env.CLAUDE_CODE_SESSION_ID,
  } = werkzeuge;

  const treffer = instanzen().filter((i) => i.sessionId === sessionId);
  if (!treffer.length) return '';

  // Selbstmord wird nicht angeboten - dieselbe Regel wie in "operator stop".
  // Ein --resume auf die eigene Sitzung waere ohnehin sinnlos.
  if (selbst && sessionId === selbst) {
    return 'Das ist diese Sitzung - sie kann sich nicht selbst neu starten.';
  }

  const pids = [];
  for (const i of treffer) {
    if (!lebt(i.pid)) continue;
    // Die Nummer ist nachweislich neu vergeben: diese Sitzung laeuft nicht mehr.
    if (fremd(i)) continue;
    // Fail-closed: wer nicht beweisen kann, dass die PID zu Claude gehoert,
    // schickt kein Signal. Nach einem Ausstieg vergibt das Betriebssystem
    // dieselbe Nummer schnell neu, unter Windows besonders.
    if (!claude(i.pid)) {
      return `PID ${i.pid} gehoert nicht mehr zu Claude - nichts beendet.`;
    }
    pids.push(Number(i.pid));
  }
  if (!pids.length) return '';

  for (const pid of pids) {
    try {
      toete(pid);
    } catch (fehler) {
      // ESRCH heisst "gibt es nicht mehr" - genau das Ziel der Uebung.
      if (fehler.code !== 'ESRCH') return `PID ${pid} liess sich nicht beenden: ${fehler.message}`;
    }
  }

  // Warten statt raten: erst wenn der alte Prozess wirklich weg ist, gibt er
  // das Transkript frei. Ein sofortiger Resume traefe auf eine belegte Sitzung.
  const bis = Date.now() + frist;
  for (;;) {
    const zaeh = pids.filter((pid) => lebt(pid));
    if (!zaeh.length) return '';
    if (Date.now() >= bis) {
      return `Beendet nicht: PID ${zaeh.join(', ')}. Kein zweites Fenster geoeffnet.`;
    }
    warte(200);
  }
}

/** Liegt dieses Programm ausfuehrbar im PATH? */
function imPfad(befehl, umgebung = process.env) {
  return String(umgebung.PATH || '').split(delimiter).filter(Boolean).some((ordner) => {
    try {
      accessSync(join(ordner, befehl), constants.X_OK);
      return true;
    } catch {
      return false;
    }
  });
}

/**
 * Beendet die Sitzung auf DIESEM Rechner und setzt sie in einem neuen Fenster fort.
 *
 * Alles, was das neue Fenster verhindern kann, wird VOR dem Beenden geprueft.
 * Bis zum 30.12.2026 fiel eine fehlende Windows-Aufgabe oder ein fehlender
 * Desktop erst danach auf - die Sitzung war dann beendet und kein Fenster da.
 *
 * @param {string} sessionId Kennung der fortzusetzenden Sitzung.
 * @param {string} verzeichnis Arbeitsverzeichnis, darf leer sein.
 * @param {object} [werkzeuge] Nur fuer Tests.
 * @returns {Promise<string>} Leer bei Erfolg, sonst der Grund.
 */
export async function neustartHier(sessionId, verzeichnis = '', werkzeuge = {}) {
  const {
    system = platform(),
    gespraech = fortsetzbar,
    aufgabe = aufgabeVorhanden,
    umgebung = () => ({ ...process.env, ...xUmgebung() }),
    vorhanden = imPfad,
    beende = beendeSitzung,
    oeffne = { win32: ueberAufgabe, darwin: mitMacTerminal, linux: mitTerminal },
  } = werkzeuge;
  if (!sessionId) return 'Keine Sitzungskennung - ohne sie gibt es nichts fortzusetzen.';
  // Die Kennung landet unveraendert in einer Shell-Zeile, siehe resumeBefehl.
  if (!gueltigeSitzung(sessionId)) return 'Ungueltige Sitzungskennung.';
  // Eine Sitzung ohne Transkript hat noch kein Wort gewechselt, und
  // "claude --resume" bricht dann mit "No conversation found with session ID"
  // ab - aber erst, NACHDEM das Fenster aufgegangen ist. Am 16.08.2026 auf
  // senza so erlebt: ein Fenster im Heimatverzeichnis, davor der
  // Vertrauensdialog, und dahinter wartete nur eine Fehlermeldung. Lieber
  // vorher absagen als ein Fenster oeffnen, das nichts fortsetzen kann.
  if (!gespraech(sessionId)) {
    return 'Zu dieser Sitzung gibt es kein Gespraech - eine leere Sitzung laesst sich nicht '
      + 'fortsetzen. Statt eines Neustarts hilft hier ein frisches Fenster.';
  }
  const wd = verzeichnis && existsSync(verzeichnis) ? verzeichnis : homedir();
  let kandidaten = [];
  let env = null;
  if (system === 'win32') {
    if (!aufgabe()) {
      return 'Keine Aufgabe eingerichtet, nichts beendet. Auf dem Zielrechner einmalig ausfuehren: '
        + 'chatterdome restart --setup';
    }
  } else if (system !== 'darwin') {
    // xUmgebung liefert DISPLAY und XAUTHORITY des laufenden Xorg. Ohne sie
    // scheitert jeder Terminalstart aus einer ssh-Sitzung mit "cannot open
    // display".
    env = umgebung();
    if (!env.DISPLAY) {
      return 'Kein Desktop gefunden (DISPLAY leer), nichts beendet - auf diesem Rechner ist gerade niemand angemeldet.';
    }
    kandidaten = terminalKandidaten(resumeBefehl(sessionId), wd).filter(([befehl]) => vorhanden(befehl, env));
    if (!kandidaten.length) return 'Kein Terminal gefunden (gnome-terminal, konsole, xterm), nichts beendet.';
  }

  // Reihenfolge ist Pflicht: erst beenden, dann oeffnen. Andersherum laufen
  // zwei Prozesse auf einem Transkript, und das merkt niemand sofort.
  const fehler = beende(sessionId);
  if (fehler) return fehler;

  const start = oeffne[system] || oeffne.linux;
  let grund;
  try {
    grund = await start(sessionId, wd, { kandidaten, env });
  } catch (ausnahme) {
    grund = String(ausnahme.message || ausnahme).split('\n')[0];
  }
  return grund && `${grund} Die Sitzung ist beendet, fortsetzen mit: claude --resume ${sessionId}`;
}

/** So lange darf ein Terminal brauchen, um an einem Fehler zu scheitern. */
const FRUEHER_ABBRUCH_MS = 1000;

/**
 * Startet ein Programm und wartet ab, ob es wirklich laeuft.
 *
 * spawn() wirft bei einem fehlenden Programm NICHT, der Fehler kommt als
 * Ereignis hinterher. Wer nicht wartet, meldet Erfolg ohne Fenster.
 *
 * @returns {Promise<string>} Leer, wenn es laeuft oder sauber geendet hat.
 */
export function starteFenster(befehl, args, optionen = {}) {
  return new Promise((fertig) => {
    // detached und unref: sonst stirbt das Fenster mit der ssh-Sitzung, aus
    // der es gestartet wurde.
    const kind = spawn(befehl, args, { ...optionen, detached: true, stdio: 'ignore' });
    let uhr;
    kind.once('error', (fehler) => { clearTimeout(uhr); fertig(`${befehl}: ${fehler.code || fehler.message}.`); });
    kind.once('exit', (code) => {
      clearTimeout(uhr);
      // gnome-terminal reicht nur an seinen Dienst weiter und endet sofort mit 0.
      fertig(code ? `${befehl} endete mit Code ${code}.` : '');
    });
    kind.once('spawn', () => {
      uhr = setTimeout(() => { kind.unref(); fertig(''); }, FRUEHER_ABBRUCH_MS);
    });
  });
}

async function mitTerminal(sessionId, wd, { kandidaten, env }) {
  let letzter = '';
  for (const [befehl, args] of kandidaten) {
    letzter = await starteFenster(befehl, args, { env, cwd: wd });
    if (!letzter) return '';
  }
  return letzter;
}

/**
 * Oeffnet unter macOS ein Terminal mit der fortgesetzten Sitzung.
 *
 * "open -a Terminal <Ordner>" oeffnet nur ein leeres Fenster. Eine
 * .command-Datei fuehrt Terminal dagegen aus, und anders als osascript braucht
 * sie keine Freigabe zur Automation. Auf einem Mac ungeprueft.
 */
function mitMacTerminal(sessionId, wd) {
  const datei = join(datenDir(), 'neustart.command');
  const ordner = `'${wd.replaceAll("'", "'\\''")}'`;
  writeFileSync(datei, `#!/bin/bash -l\ncd ${ordner} || exit 1\n${resumeBefehl(sessionId)}\n`, { mode: 0o700 });
  return starteFenster('open', ['-a', 'Terminal', datei]);
}

function aufgabeVorhanden() {
  try {
    execFileSync('schtasks', ['/Query', '/TN', AUFGABE], { stdio: 'ignore', timeout: 10000 });
    return true;
  } catch { return false; }
}

/**
 * Legt die geplante Aufgabe an, die im Benutzerkontext laeuft.
 *
 * /IT sorgt dafuer, dass sie nur bei angemeldetem Benutzer und in dessen
 * interaktiver Sitzung laeuft - genau das, was der Dienstkontext nicht kann.
 */
export function richteAufgabeEin() {
  if (platform() !== 'win32') return 'Nur unter Windows noetig.';
  const skript = join(HIER, 'neustart.ps1');
  const befehl = `powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "${skript}"`;
  execFileSync(
    'schtasks',
    ['/Create', '/TN', AUFGABE, '/TR', befehl, '/SC', 'ONCE', '/ST', '00:00', '/F', '/IT'],
    { encoding: 'utf8', timeout: 15000 },
  );
  return '';
}

function schlafe(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function ueberAufgabe(sessionId, verzeichnis) {
  const ergebnis = ergebnisDatei();
  if (existsSync(ergebnis)) unlinkSync(ergebnis);
  writeFileSync(
    auftragsDatei(),
    `${JSON.stringify({ session: sessionId, cwd: verzeichnis || '' }, null, 1)}\n`,
    'utf8',
  );

  try {
    execFileSync('schtasks', ['/Run', '/TN', AUFGABE], { encoding: 'utf8', timeout: 15000 });
  } catch (fehler) {
    return `Die geplante Aufgabe liess sich nicht ausloesen: ${fehler.message}`;
  }

  const bis = Date.now() + FRIST_MS;
  while (Date.now() < bis) {
    if (existsSync(ergebnis)) {
      try {
        // Die Stueckliste abschneiden: schreibt das Skript sie doch einmal,
        // scheitert JSON.parse sonst mit "Unexpected token".
        const d = JSON.parse(readFileSync(ergebnis, 'utf8').replace(/^﻿/, ''));
        return d && d.ok ? '' : String((d && d.fehler) || 'Der Start meldete einen Fehler.');
      } catch {
        return 'Das Ergebnis der Aufgabe war nicht lesbar.';
      }
    }
    schlafe(200);
  }
  return 'Die geplante Aufgabe hat kein Fenster geoeffnet (niemand angemeldet?).';
}

/**
 * Stoesst den Neustart auf einem anderen Rechner an.
 *
 * Wie bei shot.mjs zwei Versuche: ein nacktes ssh findet "chatterdome" nur,
 * wenn ~/.local/bin schon im PATH ist - in einer nicht-interaktiven Sitzung
 * ist es das oft nicht, deshalb der zweite Weg ueber die Login-Shell.
 *
 * @returns {string} Leer bei Erfolg, sonst der Grund.
 */
export function neustartVonFerne(host, sessionId, verzeichnis = '') {
  const ziel = String(host).toLowerCase();
  if (!gueltigerRechner(ziel)) return `Ungueltiger Rechnername: ${ziel}`;
  if (!gueltigeSitzung(sessionId)) return 'Ungueltige Sitzungskennung.';
  const args = ['restart', '--session', sessionId];
  // Alles mit Leer- oder Sonderzeichen bleibt weg, der Zielrechner kennt den
  // Ordner seiner Sitzung selbst (siehe main).
  if (verzeichnis && schlichterOrdner(verzeichnis)) args.push('--cwd', verzeichnis);
  const zeile = ['sanctuary', ...args].join(' ');
  const versuche = [zeile, `bash -lc "${zeile}"`];

  let letzter = '';
  for (const befehl of versuche) {
    try {
      execFileSync('ssh', ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', ziel, befehl], {
        encoding: 'utf8',
        timeout: FRIST_MS + 15000,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      return '';
    } catch (fehler) {
      letzter = String(fehler.stderr || fehler.message || '').trim().split('\n').pop() || '';
    }
  }
  return letzter || `Neustart auf ${ziel} fehlgeschlagen.`;
}

// ---------------------------------------------------------------------------
// Kommandozeile
// ---------------------------------------------------------------------------

async function main(argv) {
  if (argv.includes('--setup') || argv.includes('--einrichten')) {
    const fehler = richteAufgabeEin();
    if (fehler) {
      console.log(`${GRAU}${fehler}${R}`);
      return 0;
    }
    console.log(`${GRUEN}Aufgabe eingerichtet.${R} ${GRAU}Neustart per ssh ist jetzt moeglich.${R}`);
    return 0;
  }

  const wert = (flagge) => {
    const i = argv.indexOf(flagge);
    return i !== -1 && argv[i + 1] ? argv[i + 1] : '';
  };
  const session = wert('--session');
  const verzeichnis = wert('--cwd');
  const host = wert('--host');
  const name = argv.find((a) => !a.startsWith('--') && argv[argv.indexOf(a) - 1] !== '--session'
    && argv[argv.indexOf(a) - 1] !== '--cwd' && argv[argv.indexOf(a) - 1] !== '--host') || '';

  if (host && session) {
    const fehler = neustartVonFerne(host, session, verzeichnis);
    if (fehler) {
      console.error(`${ROT}${fehler}${R}`);
      return 1;
    }
    console.log(`${GRUEN}Neustart auf ${host.toUpperCase()} angestossen.${R}`);
    return 0;
  }

  let kennung = session;
  let ordner = verzeichnis;
  if (!kennung && name) {
    // Komfort fuer die Hand: ueber den Namen die Sitzung dieses Rechners
    // suchen. Die Oberflaeche kennt die Kennung schon und uebergibt sie direkt.
    // Gefragt ist der Name aus der Namenstabelle. i.name ist der Titel, den
    // Claude Code der Sitzung gibt - danach zu suchen fand nie etwas.
    const namen = ladeNamen();
    const treffer = ladeInstanzen().find(
      (i) => (namen[i.sessionId] || i.sessionId.slice(0, 8)).toLowerCase() === name.toLowerCase(),
    );
    if (!treffer) {
      console.error(`${ROT}Kein Agent namens ${name} auf ${rechner()}.${R}`);
      return 1;
    }
    kennung = treffer.sessionId;
    ordner = ordner || treffer.cwd || '';
  }
  if (session && !ordner) {
    ordner = ladeInstanzen().find((i) => i.sessionId === session)?.cwd || '';
  }
  if (!kennung) {
    console.error(`${ROT}Ohne Sitzungskennung gibt es nichts fortzusetzen.${R}`
      + `\n${GRAU}chatterdome restart <Name>  |  --session <id> [--host RECHNER]${R}`);
    return 1;
  }

  const fehler = await neustartHier(kennung, ordner);
  if (fehler) {
    console.error(`${ROT}${fehler}${R}`);
    return 1;
  }
  console.log(`${GRUEN}Fenster geoeffnet.${R} ${GRAU}Die Sitzung laeuft unter derselben Kennung weiter.${R}`);
  return 0;
}

/**
 * Wurde diese Datei direkt aufgerufen, oder nur importiert?
 *
 * realpathSync: ~/.claude/skills ist ein Symlink ins Repo. Ohne das Aufloesen
 * ist der Vergleich bei jedem Aufruf ueber den Symlink falsch, und die
 * Kommandozeile liefe gar nicht - still, mit Exit 0.
 *
 * Der Guard drumherum ist kein Zierrat: bei "node -e" ist process.argv[1]
 * undefined, und realpathSync wirft dann. Ein Import wuerde den Aufrufer
 * mitreissen, statt nur keine CLI zu starten.
 */
function direktAufgerufen() {
  try {
    if (!process.argv[1]) return false;
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (direktAufgerufen()) {
  process.exit(await main(process.argv.slice(2)));
}
