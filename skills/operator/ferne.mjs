// Ein Aufruf auf einem anderen Rechner, mit einer Frist fuer alle Anlaeufe ZUSAMMEN.
//
// ConnectTimeout von ssh deckt nur den Verbindungsaufbau ab: reisst das Netz danach
// ab, steht die Sitzung ohne Antwort. Mit 20 s je Anlauf waren das 40 s, die
// Oberflaeche brach vorher ab und zeigte auch die eigenen Agenten nicht (30.12.2026).
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);

/** Eine Antwort kommt sonst nach unter einer Sekunde. */
export const FERN_GRENZE_MS = 8000;

/**
 * Probiert die Argumentlisten der Reihe nach, bis eine etwas liefert.
 *
 * @returns {{ stdout: string, fehler: string }} fehler ist leer, wenn es geklappt hat
 */
export async function ersteAntwort(programm, versuche, grenze = FERN_GRENZE_MS) {
  const ende = Date.now() + grenze;
  let fehler = '';
  for (const args of versuche) {
    try {
      const { stdout } = await execFileAsync(programm, args, {
        timeout: Math.max(1, ende - Date.now()), maxBuffer: 8 * 1024 * 1024,
      });
      return { stdout, fehler: '' };
    } catch (e) {
      if (e.killed && Date.now() >= ende - 50) {
        return { stdout: '', fehler: `keine Antwort nach ${Math.round(grenze / 1000)} s` };
      }
      // ssh meldet "Connection refused"/"timed out" auf stderr, execFile packt
      // das in e.stderr - die erste Zeile davon ist die brauchbare Auskunft.
      fehler = (e.stderr || e.message || '').split('\n')[0].trim();
      // Ist der Rechner gar nicht da, bringt der zweite Anlauf nichts.
      if (/connect|timed out|refused|resolve/i.test(fehler)) break;
    }
  }
  return { stdout: '', fehler };
}
