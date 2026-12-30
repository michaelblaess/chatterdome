import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ersteAntwort } from './ferne.mjs';

const js = (code) => ['-e', code];
const HAENGT = js('setTimeout(() => {}, 30000)');
const SAGT_JA = js('process.stdout.write("ja")');

test('ein Rechner, der nach dem Verbinden schweigt, haelt nur bis zur Frist auf', async () => {
  const start = Date.now();
  const { stdout, fehler } = await ersteAntwort(process.execPath, [HAENGT, HAENGT], 1000);
  assert.equal(stdout, '');
  assert.match(fehler, /keine Antwort nach 1 s/);
  assert.ok(Date.now() - start < 1900, 'die Frist gilt fuer beide Anlaeufe zusammen');
});

test('der zweite Anlauf greift, wenn der Befehl fehlt', async () => {
  const fehlt = js('console.error("Befehl nicht gefunden"); process.exit(127)');
  assert.deepEqual(await ersteAntwort(process.execPath, [fehlt, SAGT_JA], 8000), { stdout: 'ja', fehler: '' });
});

test('ohne Verbindung gibt es keinen zweiten Anlauf', async () => {
  const weg = js('console.error("connect to host x: Connection refused"); process.exit(255)');
  const { stdout, fehler } = await ersteAntwort(process.execPath, [weg, SAGT_JA], 8000);
  assert.equal(stdout, '');
  assert.match(fehler, /refused/);
});
