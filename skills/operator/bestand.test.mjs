// Die Statusabfrage und alles, was sie nicht mehr veraendern darf.
//
// Ueber die echte Kommandozeile, mit eigenem HOME. Als "laufend" gilt der
// Prozess dieses Testlaufs - er lebt nachweislich.

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HIER = dirname(fileURLToPath(import.meta.url));
const RECHNER = 'PROBE';
const A = 'aaaaaaaa-0000-0000-0000-000000000001';
const B = 'bbbbbbbb-0000-0000-0000-000000000002';
const C = 'cccccccc-0000-0000-0000-000000000003';

function umgebung(t, { namen = {}, sitzungen = [] } = {}) {
  const heim = mkdtempSync(join(tmpdir(), 'op-bestand-'));
  t.after(() => rmSync(heim, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  const host = join(heim, '.claude', 'bus', RECHNER);
  const dir = join(heim, '.claude', 'sessions');
  mkdirSync(host, { recursive: true });
  mkdirSync(dir, { recursive: true });
  const namensdatei = join(host, 'namen.json');
  writeFileSync(namensdatei, JSON.stringify(namen));
  sitzungen.forEach((s, i) => writeFileSync(
    join(dir, `${i}.json`),
    JSON.stringify({ pid: process.pid, startedAt: Date.now(), cwd: heim, status: 'idle', ...s }),
  ));
  const env = { ...process.env, HOME: heim, USERPROFILE: heim, COMPUTERNAME: RECHNER, CLAUDE_CODE_SESSION_ID: '' };
  delete env.CLAUDE_BUS_DIR;
  delete env.OPERATOR_INSTANZEN_VIA_CLI;
  return {
    heim, host, dir, namensdatei,
    lauf(skript, args, { sitzung = '', eingabe = '' } = {}) {
      const e = spawnSync(process.execPath, [join(HIER, skript), ...args], {
        env: { ...env, CLAUDE_CODE_SESSION_ID: sitzung }, input: eingabe, encoding: 'utf8',
      });
      return { code: e.status, aus: e.stdout, fehler: e.stderr };
    },
    status() { return JSON.parse(this.lauf('operator.mjs', ['status', '--json']).aus); },
    transkript(sessionId, zeilen) {
      const projekt = join(heim, '.claude', 'projects', 'probe');
      mkdirSync(projekt, { recursive: true });
      writeFileSync(join(projekt, `${sessionId}.jsonl`), zeilen.map((z) => `${JSON.stringify(z)}\n`).join(''));
    },
  };
}

describe('status', () => {
  test('schreibt die Namenstabelle nicht', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, sitzungen: [{ sessionId: A }, { sessionId: B }] });
    const vorher = readFileSync(u.namensdatei, 'utf8');
    const zeit = statSync(u.namensdatei).mtimeMs;
    const { instanzen } = u.status();
    assert.deepEqual(instanzen.map((i) => i.name).sort(), ['Marga', B.slice(0, 8)].sort());
    assert.equal(readFileSync(u.namensdatei, 'utf8'), vorher);
    assert.equal(statSync(u.namensdatei).mtimeMs, zeit);
  });

  test('wartende Sitzungen stehen oben, mit Grund', (t) => {
    const u = umgebung(t, {
      namen: { [A]: 'Aaron', [B]: 'Berta', [C]: 'Carl' },
      sitzungen: [
        { sessionId: A, status: 'idle' },
        { sessionId: B, status: 'busy' },
        { sessionId: C, status: 'waiting', waitingFor: 'permission prompt' },
      ],
    });
    const { instanzen } = u.status();
    assert.deepEqual(instanzen.map((i) => i.name), ['Carl', 'Berta', 'Aaron']);
    assert.deepEqual(instanzen.map((i) => i.wartetAuf), ['permission prompt', null, null]);
    assert.match(u.lauf('operator.mjs', ['status']).aus, /Carl wartet auf eine Freigabe/);
  });

  test('eine leere Liste ist vollstaendig, eine unlesbare Sitzung nicht', (t) => {
    const u = umgebung(t);
    assert.equal(u.status().unvollstaendig, undefined);
    writeFileSync(join(u.dir, `${process.pid}.json`), '{halb');
    const d = u.status();
    assert.equal(d.unvollstaendig, true);
    assert.ok(d.fehler);
  });

  test('<synthetic> verdeckt weder Modell noch Kontext', (t) => {
    const u = umgebung(t, { sitzungen: [{ sessionId: A }] });
    u.transkript(A, [
      { type: 'assistant', message: { id: '1', model: 'claude-opus-5-6', usage: { cache_read_input_tokens: 5000 }, content: [] } },
      { type: 'assistant', message: { id: '2', model: '<synthetic>', usage: { cache_read_input_tokens: 0 }, content: [] } },
    ]);
    const [i] = u.status().instanzen;
    assert.equal(i.modell, 'claude-opus-5-6');
    assert.equal(i.kontext, 5000);
  });
});

describe('Nutzungsgrenzen', () => {
  const bald = Math.floor(Date.now() / 1000) + 3600;
  const zeile = (u, five, sieben) => u.lauf('statusline.mjs', [], {
    eingabe: JSON.stringify({ session_id: A, session_name: 'x', rate_limits: { five_hour: five, seven_day: sieben } }),
  });

  test('die Statuszeile legt sie ab, status liefert sie', (t) => {
    const u = umgebung(t);
    assert.equal(u.status().limits, null);
    zeile(u, { used_percentage: 42.5, resets_at: bald }, { used_percentage: 7, resets_at: bald });
    const { limits } = u.status();
    assert.equal(limits.fuenfStunden, 42.5);
    assert.equal(limits.fuenfStundenBis, bald);
    assert.equal(limits.siebenTage, 7);
    assert.ok(Date.parse(limits.stand));
  });

  test('geschrieben wird nur bei Aenderung, und nie der aeltere Stand', (t) => {
    const u = umgebung(t);
    const datei = join(u.host, 'limits.json');
    zeile(u, { used_percentage: 42, resets_at: bald });
    const inhalt = readFileSync(datei, 'utf8');
    zeile(u, { used_percentage: 42, resets_at: bald });
    zeile(u, { used_percentage: 30, resets_at: bald });
    zeile(u, undefined);
    assert.equal(readFileSync(datei, 'utf8'), inhalt);
    zeile(u, { used_percentage: 1, resets_at: bald + 18000 });
    assert.equal(u.status().limits.fuenfStunden, 1);
  });

  test('ein abgelaufenes Fenster wird nicht mehr gezeigt', (t) => {
    const u = umgebung(t);
    zeile(u, { used_percentage: 90, resets_at: 1000 }, { used_percentage: 7, resets_at: bald });
    const { limits } = u.status();
    assert.equal(limits.fuenfStunden, null);
    assert.equal(limits.siebenTage, 7);
  });
});

describe('reset-names', () => {
  const namen = { [A]: 'Marga', [B]: 'Petra' };
  const tabelle = (u) => JSON.parse(readFileSync(u.namensdatei, 'utf8'));

  test('laeuft nichts, wird nur mit --force geloescht', (t) => {
    const u = umgebung(t, { namen });
    const { code, aus } = u.lauf('operator.mjs', ['reset-names']);
    assert.equal(code, 1);
    assert.match(aus, /--force/);
    assert.deepEqual(tabelle(u), namen);
    assert.equal(u.lauf('operator.mjs', ['reset-names', '--force']).code, 0);
    assert.deepEqual(tabelle(u), {});
  });

  test('eine unsichere Liste loescht auch mit --force nichts', (t) => {
    const u = umgebung(t, { namen });
    assert.equal(u.lauf('operator.mjs', ['reset-names', '--force'], { sitzung: A }).code, 1);
    assert.deepEqual(tabelle(u), namen);
  });

  test('der Normalfall raeumt nur Beendetes weg', (t) => {
    const u = umgebung(t, { namen, sitzungen: [{ sessionId: A }] });
    assert.equal(u.lauf('operator.mjs', ['reset-names']).code, 0);
    assert.deepEqual(tabelle(u), { [A]: 'Marga' });
  });
});

describe('restart <Name>', () => {
  test('findet den Namen aus der Tabelle, nicht den Sitzungstitel', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Therese' }, sitzungen: [{ sessionId: A, name: 'irgendein Titel' }] });
    // Ohne Transkript endet der Weg an der naechsten Pruefung - vor dem Beenden.
    const { fehler } = u.lauf('neustart.mjs', ['Therese']);
    assert.match(fehler, /kein Gespraech/);
  });
});

describe('Aufruf ueber einen Link', () => {
  test('shot.mjs laeuft auch ueber ~/.claude/skills', (t) => {
    const u = umgebung(t);
    const link = join(u.heim, 'skill');
    symlinkSync(HIER, link, 'junction');
    // Ein ungueltiger Rechnername: es wird nichts aufgenommen und nichts verbunden.
    const e = spawnSync(process.execPath, [join(link, 'shot.mjs'), '-x@y', 'a b!'], { encoding: 'utf8' });
    const direkt = spawnSync(process.execPath, [join(HIER, 'shot.mjs'), '-x@y', 'a b!'], { encoding: 'utf8' });
    assert.ok(direkt.stdout + direkt.stderr, 'der Direktaufruf muss etwas sagen');
    assert.equal(e.stdout + e.stderr, direkt.stdout + direkt.stderr);
  });
});

describe('kosten.mjs', () => {
  test('Streaming-Zwischenstaende zaehlen einmal', (t) => {
    const u = umgebung(t);
    const spaeter = new Date(Date.now() + 60_000).toISOString();
    const antwort = { type: 'assistant', timestamp: spaeter, message: { id: 'm1', model: 'claude-opus-5-6', usage: { cache_creation_input_tokens: 1000 } } };
    u.transkript(A, [antwort, antwort, antwort]);
    writeFileSync(join(u.host, 'zustellungen.jsonl'), `${JSON.stringify({
      ts: new Date().toISOString(), session: A, name: 'Marga', anzahl: 1, zeichen: 4000,
    })}\n`);
    const einmal = u.lauf('../claude-bus/kosten.mjs', []).aus;
    u.transkript(A, [antwort]);
    assert.match(einmal, /1 gemessen/);
    assert.equal(einmal, u.lauf('../claude-bus/kosten.mjs', []).aus);
  });
});

test('der Bestand unter dem echten HOME bleibt unberuehrt', (t) => {
  // Gegenprobe auf die Isolation: alles oben haengt daran, dass HOME greift.
  const u = umgebung(t, { sitzungen: [{ sessionId: A }] });
  assert.equal(u.status().anzahl, 1);
  assert.ok(existsSync(u.host));
});
