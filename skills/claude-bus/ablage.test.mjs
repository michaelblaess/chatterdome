// Gemeinsam benutzte JSON-Dateien unter Nebenlaeufigkeit.
//
// Mit echten Prozessen: in einem einzigen laeuft alles nacheinander, und genau
// der Fehler, um den es geht, kaeme nie vor.

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import {
  existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, utimesSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { leseJson, mitSperre, schreibeAtomar } from './ablage.mjs';

const MODUL = new URL('./ablage.mjs', import.meta.url).href;

function tempDatei(t) {
  const dir = mkdtempSync(join(tmpdir(), 'bus-ablage-'));
  t.after(() => rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  return join(dir, 'tabelle.json');
}

/** Startet ein Skript als eigenen Prozess und wartet auf sein Ende. */
function prozess(skript, ...args) {
  return new Promise((fertig) => {
    spawn(process.execPath, ['--input-type=module', '-e', skript, ...args], { stdio: 'inherit' }).once('exit', fertig);
  });
}

describe('mitSperre', () => {
  test('gleichzeitige Aenderungen gehen nicht verloren', async (t) => {
    const datei = tempDatei(t);
    const skript = `
      import { leseJson, mitSperre, schreibeAtomar } from '${MODUL}';
      const [datei, wer] = process.argv.slice(1);
      for (let i = 0; i < 25; i++) mitSperre(datei, () => {
        const t = leseJson(datei); t[wer + i] = 1; schreibeAtomar(datei, JSON.stringify(t));
      }, { frist: 20000 });`;
    const codes = await Promise.all(['a', 'b', 'c', 'd'].map((w) => prozess(skript, datei, w)));
    assert.deepEqual(codes, [0, 0, 0, 0]);
    assert.equal(Object.keys(leseJson(datei)).length, 100);
    assert.deepEqual(readdirSync(join(datei, '..')), ['tabelle.json'], 'keine Reste');
  });

  test('eine verwaiste Sperre verfaellt', (t) => {
    const datei = tempDatei(t);
    writeFileSync(`${datei}.lock`, 'tot');
    const alt = Date.now() / 1000 - 60;
    utimesSync(`${datei}.lock`, alt, alt);
    assert.equal(mitSperre(datei, () => 'da'), 'da');
    assert.equal(existsSync(`${datei}.lock`), false);
  });

  test('eine frische Sperre haelt, und mit notfalls geht es trotzdem weiter', (t) => {
    const datei = tempDatei(t);
    writeFileSync(`${datei}.lock`, 'lebt');
    assert.throws(() => mitSperre(datei, () => 'nein', { frist: 50 }), /gesperrt/);
    assert.equal(mitSperre(datei, () => 'doch', { frist: 50, notfalls: true }), 'doch');
    assert.equal(readFileSync(`${datei}.lock`, 'utf8'), 'lebt', 'die fremde Sperre bleibt');
  });

  test('eine Ausnahme gibt die Sperre frei', (t) => {
    const datei = tempDatei(t);
    assert.throws(() => mitSperre(datei, () => { throw new Error('x'); }), /x/);
    assert.equal(existsSync(`${datei}.lock`), false);
  });
});

describe('schreibeAtomar', () => {
  test('ein Leser sieht nie eine halbe Datei', async (t) => {
    const datei = tempDatei(t);
    const gross = JSON.stringify(Object.fromEntries(Array.from({ length: 2000 }, (_, i) => [`sid-${i}`, 'Name'])));
    schreibeAtomar(datei, gross);
    const schreiber = prozess(`
      import { schreibeAtomar } from '${MODUL}';
      import { readFileSync } from 'node:fs';
      const datei = process.argv[1]; const inhalt = readFileSync(datei, 'utf8');
      for (let i = 0; i < 150; i++) schreibeAtomar(datei, inhalt);`, datei);
    let fertig = false;
    schreiber.then(() => { fertig = true; });
    let gelesen = 0;
    while (!fertig) {
      try {
        assert.equal(readFileSync(datei, 'utf8').length, gross.length);
        gelesen += 1;
      } catch (fehler) {
        // Windows verweigert waehrend des Ersetzens kurz den Zugriff. Das ist
        // ein sauberer Fehler, kein halber Inhalt - leseJson wiederholt ihn.
        if (!['EPERM', 'EBUSY', 'EACCES', 'ENOENT'].includes(fehler.code)) throw fehler;
      }
      await new Promise((f) => setImmediate(f));
    }
    assert.equal(await schreiber, 0);
    assert.ok(gelesen > 20, `nur ${gelesen} Lesungen`);
  });
});
