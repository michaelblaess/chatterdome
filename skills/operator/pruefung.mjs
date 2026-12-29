// Prueft Werte, die in eine Befehlszeile auf einem anderen Rechner wandern.
//
// ssh reicht seine Argumente als EINEN String an die entfernte Shell weiter.
// Ein Ordner namens "x;befehl" oder ein Rechner namens "-oProxyCommand=..."
// waere dort kein Wert mehr, sondern eine Anweisung.

/** Rechnername wie in ~/.ssh/config, nie eine Option mit fuehrendem Strich. */
export const gueltigerRechner = (host) => /^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(String(host));

/** Sitzungskennung, wie Claude Code sie vergibt. */
export const gueltigeSitzung = (id) => /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(String(id));

/** Ordner, den cmd, PowerShell und bash ohne Anfuehrungszeichen gleich lesen. */
export const schlichterOrdner = (pfad) => /^[\p{L}\p{N}/~][\p{L}\p{N}_.:\\/~@+-]*$/u.test(String(pfad));
