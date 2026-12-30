// Wege, auf denen ein Auftrag als gesendet galt und nie ankam.
//
// Alle Faelle stammen aus dem Review vom 30.12.2026 und laufen ueber die echte
// Kommandozeile, mit eigenem HOME und eigenem Rechnernamen.

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, utimesSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const BUS = join(dirname(fileURLToPath(import.meta.url)), 'bus.mjs');
const RECHNER = 'PROBE';
const A = 'aaaaaaaa-0000-0000-0000-000000000001';
const B = 'bbbbbbbb-0000-0000-0000-000000000002';
const C = 'cccccccc-0000-0000-0000-000000000003';

/** Ein Wegwerf-HOME. laufend: Session-IDs mit lebendem Prozess. */
function umgebung(t, { namen = {}, laufend = [] } = {}) {
  const heim = mkdtempSync(join(tmpdir(), 'bus-weg-'));
  t.after(() => {
    // Der Test zum Lesezeiger haelt die Datenbank im eigenen Prozess offen.
    try { rmSync(heim, { recursive: true, force: true, maxRetries: 3, retryDelay: 50 }); } catch { /* Temp */ }
  });
  const host = join(heim, '.claude', 'bus', RECHNER);
  const sitzungen = join(heim, '.claude', 'sessions');
  mkdirSync(host, { recursive: true });
  mkdirSync(sitzungen, { recursive: true });
  writeFileSync(join(host, 'namen.json'), JSON.stringify(namen));
  laufend.forEach((sessionId, i) => writeFileSync(
    join(sitzungen, `${i}.json`), JSON.stringify({ pid: process.pid, sessionId }),
  ));
  const env = { ...process.env, HOME: heim, USERPROFILE: heim, COMPUTERNAME: RECHNER };
  delete env.CLAUDE_BUS_DIR;
  delete env.OPERATOR_INSTANZEN_VIA_CLI;
  return {
    host,
    sitzungen,
    lauf(args, sitzung = '', eingabe = '') {
      const e = spawnSync(process.execPath, [BUS, ...args], {
        env: { ...env, CLAUDE_CODE_SESSION_ID: sitzung }, input: eingabe, encoding: 'utf8',
      });
      return { code: e.status, aus: e.stdout, fehler: e.stderr };
    },
    meine(sitzung) { return JSON.parse(this.lauf(['tasks', '--json'], sitzung).aus).meine; },
  };
}

const auftragVonFern = (mehr = {}) => JSON.stringify({
  auftrag_id: 'fern1', art: 'auftrag', ts: new Date().toISOString(),
  host: 'SSH-ALIAS', von_host: 'ANDERSWO', von: 'Snorre', an: 'Marga',
  bindung: 'offen', zustand: 'submitted', text: 'hallo', ...mehr,
});

describe('Auftrag von einem anderen Rechner', () => {
  test('kommt an, auch wenn der Absender diesen Rechner anders nennt', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    const { code, aus } = u.lauf(['receive'], '', auftragVonFern());
    assert.equal(code, 0, aus);
    const [auftrag] = u.meine(A);
    assert.equal(auftrag?.auftrag_id, 'fern1');
    assert.equal(auftrag.von_host, 'ANDERSWO', 'der Rueckweg der Quittung bleibt');
  });

  test('eine beendete Zielsitzung wird abgesagt', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [B] });
    const { code, aus } = u.lauf(['receive'], '', auftragVonFern());
    assert.equal(code, 1);
    assert.equal(JSON.parse(aus).ok, false);
  });
});

describe('Senden an eine beendete Sitzung', () => {
  test('wird abgesagt, wenn feststeht, dass sie nicht laeuft', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [B] });
    const { code, fehler } = u.lauf(['send', `Marga@${RECHNER}`, 'hallo'], B);
    assert.equal(code, 1);
    assert.match(fehler, /läuft nicht mehr/);
  });

  test('geht durch, wenn die Liste nicht sicher ist', (t) => {
    // Diese Sitzung selbst fehlt in der Liste, sie ist also nicht vollstaendig.
    const u = umgebung(t, { namen: { [A]: 'Marga' } });
    assert.equal(u.lauf(['send', `Marga@${RECHNER}`, 'hallo'], B).code, 0);
  });

  test('geht durch, wenn sie gerade erst gestartet ist', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [B] });
    writeFileSync(join(u.host, 'sockets.json'), JSON.stringify({ [A]: { pfad: 'x', seit: Date.now() } }));
    assert.equal(u.lauf(['send', `Marga@${RECHNER}`, 'hallo'], B).code, 0);
  });
});

describe('Rundruf', () => {
  test('die erste Quittung nimmt ihn den anderen nicht weg', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga', [B]: 'Petra', [C]: 'Snorre' }, laufend: [A, B, C] });
    assert.equal(u.lauf(['send', 'alle', 'Achtung'], C).code, 0);
    const [erster] = u.meine(A);
    assert.equal(u.lauf(['ack', erster.auftrag_id, '200'], A).code, 0);
    assert.equal(u.meine(B).length, 1);
    assert.equal(u.meine(C).length, 0, 'nicht an den Absender');
  });

  test('eine beendete Sitzung bekommt keinen', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga', [B]: 'Petra' }, laufend: [A] });
    u.lauf(['send', 'alle', 'Achtung']);
    assert.equal(u.meine(B).length, 0);
  });

  test('laeuft sonst niemand, wird das gesagt', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    const { code, fehler } = u.lauf(['send', 'alle', 'Achtung'], A);
    assert.equal(code, 1);
    assert.match(fehler, /keine andere Instanz/);
  });
});

describe('Hinweis des Stop-Hooks', () => {
  test('--hook ueberlebt Anfuehrungszeichen im Thema', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    u.lauf(['send', `Marga@${RECHNER}`, 'hallo', '--topic', 'das "neue" C:\\Thema']);
    const { hookSpecificOutput: h } = JSON.parse(u.lauf(['pending', '--hook'], A).aus);
    assert.equal(h.hookEventName, 'Stop');
    assert.match(h.additionalContext, /das "neue" C:\\Thema/);
    assert.match(u.lauf(['pending'], A).aus, /^Eine Nachricht von/, 'ohne Schalter bleibt es Text');
  });

  test('ohne Nachrichten bleibt er still', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    assert.equal(u.lauf(['pending', '--hook'], A).aus, '');
  });
});

describe('Marke fuer den Vorfilter', () => {
  const marke = (u) => join(u.host, `cursor-${A}.txt`);
  const nachrichten = (u) => join(u.host, 'messages.jsonl');
  /** Die Bedingung aus bus-deliver.sh: node wird gar nicht erst gestartet. */
  const uebersprungen = (u) => existsSync(marke(u))
    && statSync(nachrichten(u)).mtimeMs <= statSync(marke(u)).mtimeMs;
  const altern = (u) => {
    const vor = Date.now() / 1000 - 5;
    utimesSync(nachrichten(u), vor, vor);
  };

  test('read und pending setzen sie, eine neue Nachricht hebt sie auf', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    u.lauf(['send', `Marga@${RECHNER}`, 'eins']);
    altern(u);
    u.lauf(['pending'], A);
    assert.equal(uebersprungen(u), false, 'es steht noch etwas an');
    u.lauf(['read'], A);
    assert.equal(uebersprungen(u), true);

    u.lauf(['send', `Marga@${RECHNER}`, 'zwei']);
    assert.equal(uebersprungen(u), false);
    assert.match(u.lauf(['read'], A).aus, /zwei/);
    altern(u);
    utimesSync(marke(u), 1, 1);
    u.lauf(['pending'], A);
    assert.equal(uebersprungen(u), true, 'auch pending ohne Treffer setzt sie');
  });

  test('sie ist nie juenger als der Stand, der gelesen wurde', (t) => {
    // Was nach dem Lesen dazukommt, muss den Hook wieder ausloesen - auch dann,
    // wenn es VOR dem Setzen der Marke geschrieben wurde.
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    u.lauf(['send', `Marga@${RECHNER}`, 'eins']);
    altern(u);
    const gelesen = statSync(nachrichten(u)).mtimeMs;
    u.lauf(['read'], A);
    assert.ok(statSync(marke(u)).mtimeMs - gelesen <= 3);
    appendFileSync(nachrichten(u), '\n');
    assert.equal(uebersprungen(u), false);
  });

  test('ist gerade erst etwas passiert, bleibt sie aus', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    u.lauf(['send', `Marga@${RECHNER}`, 'eins']);
    const jetzt = Date.now() / 1000 + 5;
    utimesSync(nachrichten(u), jetzt, jetzt);
    u.lauf(['read'], A);
    assert.equal(existsSync(marke(u)), false);
  });
});

describe('Lesezeiger', () => {
  test('ein waehrend des Lesens eintreffender Auftrag bleibt ungelesen', async (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    process.env.CLAUDE_BUS_DIR = join(u.host, '..');
    const rechnerVorher = process.env.COMPUTERNAME;
    process.env.COMPUTERNAME = RECHNER;
    const { DatabaseSync } = await import('node:sqlite');
    const { oeffne, schreibe } = await import('./speicher.mjs');
    const { offeneNachrichten } = await import('./bus.mjs');
    const zweite = oeffne(u.host);
    const lege = (id) => schreibe(zweite, {
      auftrag_id: id, art: 'auftrag', host: RECHNER, an: 'Marga', an_session: A, zustand: 'submitted', text: id,
    });
    lege('erster');
    // Genau zwischen zwei Abfragen des Lesers: nach der ersten Abfrage ueber
    // die Ereignisse legt der andere Prozess ab.
    const original = DatabaseSync.prototype.prepare;
    let geschehen = false;
    DatabaseSync.prototype.prepare = function prepare(sql) {
      const s = original.call(this, sql);
      if (this === zweite || geschehen || !/FROM ereignis WHERE id > \?/.test(sql)) return s;
      return {
        all: (...a) => { const r = s.all(...a); geschehen = true; lege('zweiter'); return r; },
      };
    };
    try {
      const { gesamt, neu } = offeneNachrichten(A, 'Marga');
      assert.ok(geschehen, 'der Test hat die Luecke nicht getroffen');
      assert.deepEqual(neu.map((m) => m.id), ['erster']);
      assert.equal(gesamt, neu[0].ereignis);
    } finally {
      DatabaseSync.prototype.prepare = original;
      zweite.close();
      delete process.env.CLAUDE_BUS_DIR;
      if (undefined === rechnerVorher) delete process.env.COMPUTERNAME;
      else process.env.COMPUTERNAME = rechnerVorher;
    }
  });
});

describe('Protokoll', () => {
  test('die JSONL-Zeile eines fernen Auftrags traegt die Bindung', (t) => {
    const u = umgebung(t, { namen: { [A]: 'Marga' }, laufend: [A] });
    u.lauf(['receive'], '', auftragVonFern());
    const zeile = JSON.parse(readFileSync(join(u.host, 'messages.jsonl'), 'utf8'));
    assert.equal(zeile.toSession, A);
    assert.equal(zeile.host, RECHNER);
  });
});
