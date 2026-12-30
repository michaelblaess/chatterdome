// Die Meldung aufs Handy - vor allem, was NICHT hinausgeht.
//
// Gegen einen echten Server auf 127.0.0.1, mit eigenem HOME.

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { ausHook } from './meldung.mjs';

const CLI = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'bin', 'chatterdome.mjs');
const SKRIPT = join(dirname(fileURLToPath(import.meta.url)), 'meldung.mjs');
const A = 'aaaaaaaa-0000-0000-0000-000000000001';

async function umgebung(t, { status = 200, eingerichtet = true } = {}) {
  const heim = mkdtempSync(join(tmpdir(), 'op-meldung-'));
  const post = [];
  const server = createServer((anfrage, antwort) => {
    let text = '';
    anfrage.on('data', (d) => { text += d; });
    anfrage.on('end', () => {
      post.push({ titel: anfrage.headers.title, text, alles: JSON.stringify(anfrage.headers) + text });
      antwort.writeHead(status).end('ok');
    });
  });
  await new Promise((f) => server.listen(0, '127.0.0.1', f));
  t.after(() => {
    server.close();
    rmSync(heim, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 });
  });
  const host = join(heim, '.claude', 'bus', 'PROBE');
  mkdirSync(host, { recursive: true });
  mkdirSync(join(heim, '.chatterdome'), { recursive: true });
  writeFileSync(join(host, 'namen.json'), JSON.stringify({ [A]: 'Jörg' }));
  const url = `http://127.0.0.1:${server.address().port}/geheimes-thema`;
  if (eingerichtet) writeFileSync(join(heim, '.chatterdome', 'meldung.json'), JSON.stringify({ url }));
  const lauf = (datei, args, eingabe = '') => new Promise((fertig) => {
    const kind = spawn(process.execPath, [datei, ...args], {
      env: { ...process.env, HOME: heim, USERPROFILE: heim, COMPUTERNAME: 'PROBE' },
    });
    let aus = '';
    kind.stdout.on('data', (d) => { aus += d; });
    kind.stderr.on('data', (d) => { aus += d; });
    kind.once('close', (code) => fertig({ code, aus }));
    kind.stdin.end(eingabe);
  });
  return { post, lauf, hook: (eingabe) => lauf(SKRIPT, ['--hook'], JSON.stringify(eingabe)) };
}

const FREIGABE = {
  hook_event_name: 'Notification', notification_type: 'permission_prompt', session_id: A,
  cwd: 'C:/geheim/pfad', title: 'geheimer Titel', message: 'Claude needs your permission to run geheimer-befehl',
};

describe('ausHook', () => {
  test('meldet nur, was jemanden braucht', () => {
    const art = (notification_type) => ausHook({ hook_event_name: 'Notification', notification_type }, 'X', 'Y');
    assert.equal(art('permission_prompt').text, 'wartet auf eine Freigabe');
    assert.equal(art('elicitation_dialog').text, 'wartet auf eine Eingabe');
    assert.equal(art('elicitation_url_dialog').text, 'wartet auf eine Eingabe');
    assert.equal(art('idle_prompt'), null);
    assert.equal(ausHook({ hook_event_name: 'Stop' }, 'X', 'Y'), null);
    assert.equal(ausHook(null, 'X', 'Y'), null);
  });

  test('ein unbekannter Abbruchgrund wird nicht durchgereicht', () => {
    const m = ausHook({ hook_event_name: 'StopFailure', error: 'geheim', error_details: 'geheim' }, 'X', 'Y');
    assert.doesNotMatch(JSON.stringify(m), /geheim/);
  });
});

describe('--hook', () => {
  test('nennt Name, Rechner und Kategorie, sonst nichts', async (t) => {
    const u = await umgebung(t);
    assert.deepEqual(await u.hook(FREIGABE), { code: 0, aus: '' });
    assert.equal(u.post.length, 1);
    assert.equal(u.post[0].text, 'wartet auf eine Freigabe');
    const titel = u.post[0].titel.match(/^=\?UTF-8\?B\?(.+)\?=$/)[1];
    assert.equal(Buffer.from(titel, 'base64').toString('utf8'), 'Jörg@PROBE');
    assert.doesNotMatch(u.post[0].alles, /geheimer|pfad|permission/);
  });

  test('dieselbe Sitzung meldet sich hoechstens einmal je Minute', async (t) => {
    const u = await umgebung(t);
    await u.hook(FREIGABE);
    await u.hook(FREIGABE);
    await u.hook({ ...FREIGABE, session_id: 'andere' });
    assert.equal(u.post.length, 2);
  });

  test('ein Fehler erreicht die Sitzung nicht', async (t) => {
    const u = await umgebung(t, { status: 500 });
    assert.deepEqual(await u.hook(FREIGABE), { code: 0, aus: '' });
    assert.deepEqual(await u.lauf(SKRIPT, ['--hook'], '{kaputt'), { code: 0, aus: '' });
  });
});

describe('chatterdome notify', () => {
  test('schickt Titel und Text', async (t) => {
    const u = await umgebung(t);
    assert.deepEqual(await u.lauf(CLI, ['notify', 'Marga', 'ist fertig']), { code: 0, aus: '' });
    assert.equal(u.post[0].titel, 'Marga');
    assert.equal(u.post[0].text, 'ist fertig');
  });

  test('ohne Einstellung geht nichts hinaus, und das ist kein Fehler', async (t) => {
    const u = await umgebung(t, { eingerichtet: false });
    assert.equal((await u.lauf(CLI, ['notify', 'Marga', 'ist fertig'])).code, 0);
    assert.equal(u.post.length, 0);
  });

  test('eine Fehlermeldung verraet die Adresse nicht', async (t) => {
    const u = await umgebung(t, { status: 403 });
    const { code, aus } = await u.lauf(CLI, ['notify', 'Marga', 'ist fertig']);
    assert.equal(code, 1);
    assert.match(aus, /403/);
    assert.doesNotMatch(aus, /127\.0\.0\.1|geheimes-thema/);
  });
});
