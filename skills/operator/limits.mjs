// Die Nutzungsgrenzen des Kontos: 5-Stunden- und 7-Tage-Fenster.
//
// Claude Code gibt sie nur an die Statuszeile, deshalb legt statusline.mjs sie
// ab und "status" liest sie. Die Werte gelten fuer das KONTO, nicht fuer eine
// Sitzung - jede Sitzung dieses Rechners schreibt dieselbe Datei.

import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { schreibeAtomar } from '../claude-bus/ablage.mjs';

const DATEINAME = 'limits.json';

const zahl = (w) => (typeof w === 'number' && Number.isFinite(w) ? w : null);

/** Liest die Datei. null bei fehlendem oder unbrauchbarem Inhalt. */
function lies(verzeichnis) {
  try {
    const d = JSON.parse(readFileSync(join(verzeichnis, DATEINAME), 'utf8'));
    return d && typeof d === 'object' ? d : null;
  } catch {
    return null;
  }
}

/**
 * Legt die Grenzen ab, wenn sie sich geaendert haben.
 *
 * Eine laenger untaetige Sitzung zeichnet ihre Statuszeile mit dem Stand ihrer
 * letzten Antwort neu. Innerhalb eines Fensters steigt der Verbrauch aber nur,
 * ein kleinerer Wert zum selben Fensterende ist also der aeltere und verliert.
 *
 * @param {string} verzeichnis  Datenverzeichnis des Rechners.
 * @param {object} rateLimits  Feld rate_limits aus der Eingabe der Statuszeile.
 * @returns {boolean} true, wenn geschrieben wurde.
 */
export function merkeLimits(verzeichnis, rateLimits) {
  if (!rateLimits || !existsSync(verzeichnis)) return false;
  const alt = lies(verzeichnis) || {};
  const neu = {
    ...fenster('fuenfStunden', rateLimits.five_hour, alt),
    ...fenster('siebenTage', rateLimits.seven_day, alt),
  };
  if (Object.keys(neu).every((k) => neu[k] === (alt[k] ?? null))) return false;
  schreibeAtomar(join(verzeichnis, DATEINAME), JSON.stringify({ ...neu, stand: new Date().toISOString() }));
  return true;
}

/** Ein Fenster: der neue Stand, oder der alte, wenn er der juengere ist. */
function fenster(feld, roh, alt) {
  const vorher = { [feld]: zahl(alt[feld]), [`${feld}Bis`]: zahl(alt[`${feld}Bis`]) };
  const prozent = zahl(roh?.used_percentage);
  const bis = zahl(roh?.resets_at);
  if (null === prozent) return vorher;
  const altBis = vorher[`${feld}Bis`];
  if (null !== bis && null !== altBis) {
    if (bis < altBis) return vorher;
    if (bis === altBis && null !== vorher[feld] && prozent < vorher[feld]) return vorher;
  }
  return { [feld]: prozent, [`${feld}Bis`]: bis };
}

/**
 * Der zuletzt gemeldete Stand.
 *
 * Ein Fenster, das inzwischen zurueckgesetzt wurde, wird weggelassen: der alte
 * Prozentwert waere falsch, und der neue ist nicht bekannt.
 *
 * @param {string} verzeichnis
 * @param {number} [jetzt]  Millisekunden.
 * @returns {{fuenfStunden: number|null, fuenfStundenBis: number|null,
 *   siebenTage: number|null, siebenTageBis: number|null, stand: string}|null}
 */
export function ladeLimits(verzeichnis, jetzt = Date.now()) {
  const d = lies(verzeichnis);
  if (!d) return null;
  const raus = {};
  for (const feld of ['fuenfStunden', 'siebenTage']) {
    const bis = zahl(d[`${feld}Bis`]);
    const gilt = null !== zahl(d[feld]) && (null === bis || bis * 1000 > jetzt);
    raus[feld] = gilt ? d[feld] : null;
    raus[`${feld}Bis`] = gilt ? bis : null;
  }
  if (null === raus.fuenfStunden && null === raus.siebenTage) return null;
  return { ...raus, stand: typeof d.stand === 'string' ? d.stand : null };
}
