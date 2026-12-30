import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { appendFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after, describe, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { eintraegeAus, leseGespraech, nutzertext, werkzeugzeile } from './gespraech.mjs';

const ordner = mkdtempSync(join(tmpdir(), 'gespraech-'));
after(() => rmSync(ordner, { recursive: true, force: true }));

const nutzer = (text, mehr = {}) => ({
  type: 'user', timestamp: '2026-12-30T01:00:00Z', message: { role: 'user', content: text }, ...mehr,
});
const agent = (...bloecke) => ({
  type: 'assistant', timestamp: '2026-12-30T01:00:01Z', message: { role: 'assistant', content: bloecke },
});
const text = (t) => ({ type: 'text', text: t });
const datei = (name, zeilen) => {
  const pfad = join(ordner, name);
  writeFileSync(pfad, zeilen.map((z) => `${JSON.stringify(z)}\n`).join(''));
  return pfad;
};
const arten = (z) => eintraegeAus(z).map((e) => e.art);

describe('was im Gespraech zu sehen ist', () => {
  test('Eingabe, Antwort und Werkzeug, aber keine Gedanken', () => {
    assert.deepEqual(eintraegeAus(nutzer('hallo')), [{ art: 'nutzer', text: 'hallo' }]);
    assert.deepEqual(
      eintraegeAus(agent({ type: 'thinking', thinking: 'geheim' }, text('Antwort'), {
        type: 'tool_use', name: 'Edit', input: { file_path: '/a/b.py', old_string: 'x' },
      })),
      [
        { art: 'agent', text: 'Antwort' },
        { art: 'werkzeug', werkzeug: 'Edit', text: '/a/b.py', datei: '/a/b.py' },
      ],
    );
  });

  test('Werkzeugausgaben nur, wenn sie gescheitert sind', () => {
    const ergebnis = (is_error) => nutzer([{ type: 'tool_result', content: 'Inhalt', is_error }]);
    assert.deepEqual(arten(ergebnis(false)), []);
    assert.deepEqual(eintraegeAus(ergebnis(true)), [{ art: 'fehler', text: 'Inhalt' }]);
  });

  test('Beigaben von Claude Code sind keine Eingabe', () => {
    assert.deepEqual(arten(nutzer('Base directory', { isMeta: true })), []);
    assert.deepEqual(arten(nutzer('This session is being continued', { isCompactSummary: true })), []);
    assert.deepEqual(arten(nutzer('Teilauftrag', { isSidechain: true })), []);
    assert.deepEqual(arten(nutzer('<system-reminder>x</system-reminder>')), []);
  });

  test('waehrend der Arbeit Getipptes steht als Anhang da', () => {
    const z = { type: 'attachment', attachment: { type: 'queued_command', prompt: 'und noch das', origin: { kind: 'human' } } };
    assert.deepEqual(eintraegeAus(z), [{ art: 'nutzer', text: 'und noch das' }]);
  });

  test('Post einer anderen Sitzung traegt deren Namen', () => {
    const z = nutzer('<cross-session-message from-name="Petra">roh</cross-session-message>', {
      isMeta: true, origin: { kind: 'peer', name: 'Petra', body: 'Fertig.' },
    });
    assert.deepEqual(eintraegeAus(z), [{ art: 'post', von: 'Petra', text: 'Fertig.' }]);
  });

  test('Rueckblick ohne den Hinweis auf /config', () => {
    const z = { type: 'system', subtype: 'away_summary', content: 'Alles gut. (turn off recaps in /config)' };
    assert.deepEqual(eintraegeAus(z), [{ art: 'rueckblick', text: 'Alles gut.' }]);
  });

  test('Befehle, Bilder und Eingefuegtes lesbar', () => {
    assert.equal(nutzertext('<command-message>x</command-message><command-name>/release</command-name><command-args>1.2</command-args>'), '/release 1.2');
    assert.equal(nutzertext('sieh [Image #1] <pasted_content id="a">Log</pasted_content>'), 'sieh [Bild] Log');
    assert.equal(werkzeugzeile({ command: 'ls -la', description: 'Dateien zeigen' }), 'Dateien zeigen');
    assert.equal(werkzeugzeile(null), '');
  });
});

describe('Abschnitte', () => {
  test('vom Ende her, dann lueckenlos rueckwaerts bis zum Anfang', () => {
    const zeilen = Array.from({ length: 50 }, (_, i) => nutzer(`Zeile ${i} äöü ${'x'.repeat(60_000)}`));
    const pfad = datei('lang.jsonl', zeilen);
    let g = leseGespraech(pfad, { anzahl: 5 });
    assert.equal(g.neu, true);
    const alle = [...g.eintraege];
    assert.ok(alle.length < 50, 'es wurde nicht alles gelesen');
    while (g.anfang > 0) {
      const davor = leseGespraech(pfad, { vor: g.anfang, anzahl: 5 });
      assert.equal(davor.ende, g.anfang);
      alle.unshift(...davor.eintraege);
      g = davor;
    }
    assert.deepEqual(alle.map((e) => e.text.split(' ')[1]), zeilen.map((_, i) => String(i)));
  });

  test('eine Zeile, die groesser ist als ein Leseschritt', () => {
    const pfad = datei('riesig.jsonl', [nutzer('vorher'), nutzer('y'.repeat(3_000_000)), agent(text('danach'))]);
    const g = leseGespraech(pfad);
    assert.deepEqual(g.eintraege.map((e) => e.art), ['nutzer', 'nutzer', 'agent']);
    assert.equal(g.anfang, 0);
  });

  test('nur das Neue, und eine halbe Zeile erst, wenn sie fertig ist', () => {
    const pfad = datei('waechst.jsonl', [nutzer('eins')]);
    const erst = leseGespraech(pfad);
    const zeile = JSON.stringify(agent(text('zwei')));
    appendFileSync(pfad, zeile.slice(0, 30));
    const halb = leseGespraech(pfad, { ab: erst.ende });
    assert.deepEqual([halb.eintraege.length, halb.ende, halb.neu], [0, erst.ende, false]);
    appendFileSync(pfad, `${zeile.slice(30)}\n`);
    const ganz = leseGespraech(pfad, { ab: halb.ende });
    assert.deepEqual(ganz.eintraege.map((e) => e.text), ['zwei']);
  });

  test('ist die Datei kuerzer als die Marke, beginnt es neu', () => {
    const pfad = datei('kurz.jsonl', [nutzer('eins')]);
    const g = leseGespraech(pfad, { ab: 999_999 });
    assert.deepEqual([g.neu, g.eintraege.length], [true, 1]);
  });

  test('leere und beschaedigte Dateien', () => {
    assert.deepEqual(leseGespraech(datei('leer.jsonl', [])), { anfang: 0, eintraege: [], ende: 0, neu: true });
    const pfad = datei('kaputt.jsonl', [nutzer('gut')]);
    appendFileSync(pfad, '{kaputt\n\nnull\n');
    assert.deepEqual(leseGespraech(pfad).eintraege.map((e) => e.text), ['gut']);
  });
});

describe('Kommandozeile', () => {
  const skript = join(dirname(fileURLToPath(import.meta.url)), 'gespraech.mjs');
  const heim = join(ordner, 'heim');
  const rufe = (...args) => JSON.parse(execFileSync(process.execPath, [skript, ...args], {
    encoding: 'utf8', env: { ...process.env, HOME: heim, USERPROFILE: heim },
  }));

  test('findet das Transkript und meldet Fehler als JSON', () => {
    const projekt = join(heim, '.claude', 'projects', 'p');
    mkdirSync(projekt, { recursive: true });
    writeFileSync(join(projekt, 'abc-1.jsonl'), `${JSON.stringify(nutzer('hallo'))}\n`);
    assert.equal(rufe('--session', 'abc-1').eintraege[0].text, 'hallo');
    assert.match(rufe('--session', 'fehlt').fehler, /noch kein Transkript/);
  });

  test('nichts Ungeprueftes geht ueber ssh hinaus', () => {
    assert.match(rufe('--session', 'a;b', '--host', 'x').fehler, /gültige --session/);
    assert.match(rufe('--session', 'abc-1', '--host', '-oProxyCommand=x').fehler, /Ungültiger Rechnername/);
    assert.match(rufe('--session', 'abc-1', '--from', '1;x').fehler, /braucht eine Zahl/);
  });
});
