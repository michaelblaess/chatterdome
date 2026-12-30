// Werte fuer die Befehlszeile auf einem anderen Rechner.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { neustartHier, neustartVonFerne } from './neustart.mjs';
import { gueltigerRechner, gueltigeSitzung, schlichterOrdner } from './pruefung.mjs';
import { holeVonFerne } from './shot.mjs';
import { aktualisiereFern } from './update.mjs';
import { zustellenAn } from '../claude-bus/bus.mjs';

const OPTION = '-oProxyCommand=boese';

test('ein Rechnername ist nie eine ssh-Option', () => {
  for (const gut of ['senza', 'RAINBOW', 'host.tail.net', 'a_b-1']) assert.ok(gueltigerRechner(gut), gut);
  for (const schlecht of [OPTION, '', 'a b', 'a;b', 'a\nb']) assert.ok(!gueltigerRechner(schlecht), schlecht);
  assert.match(zustellenAn(OPTION, {}), /Ungueltiger Rechnername/);
  assert.match(neustartVonFerne(OPTION, 'abc-123'), /Ungueltiger Rechnername/);
  assert.match(aktualisiereFern(OPTION, 'npm').ausgabe, /Ungueltiger Rechnername/);
  assert.throws(() => holeVonFerne(OPTION), /Ungueltiger Rechnername/);
});

test('eine Sitzungskennung ist nie ein Befehl', async () => {
  assert.ok(gueltigeSitzung('0f3c1c5e-8f0e-4b55-9d59-0f6d3a0e7c11'));
  for (const schlecht of ['a;b', 'a b', '$(x)', '-p', '../x']) {
    assert.match(await neustartHier(schlecht), /Ungueltige Sitzungskennung/);
    assert.match(neustartVonFerne('senza', schlecht), /Ungueltige Sitzungskennung/);
  }
});

test('nur schlichte Ordner gehen ohne Anfuehrungszeichen ueber ssh', () => {
  for (const gut of ['C:\\Users\\M\\Repos', '/home/m/müller-1.2', '~/x']) assert.ok(schlichterOrdner(gut), gut);
  for (const schlecht of ['/a b', '/a;b', '/$(x)', '/`x`', '-x', '/a&b', '/a|b', "/a'b", '/a\nb', '%X%']) {
    assert.ok(!schlichterOrdner(schlecht), schlecht);
  }
});

test('ein unbekanntes Verfahren geht nicht ueber ssh', () => {
  assert.match(aktualisiereFern('senza', 'npm; boese').ausgabe, /Unbekanntes Verfahren/);
});
