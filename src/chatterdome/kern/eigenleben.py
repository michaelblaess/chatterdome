"""Eigenleben: ein Agent nimmt im Chat keine Ruecksicht mehr auf den Anwender.

In der Oberflaeche heisst das "Roast Mode" (Michael, 30.12.2026): wer ihn
einschaltet, will selbst etwas abbekommen.

Ein Schalter je Sitzung, bewusst ohne Auswahl von Charakteren. Die Regeln reisen als
Text im Auftrag mit und nicht als Skill: so wirken sie auch auf einem anderen
Rechner und ohne Installation.

Er trifft nur den, der ihn eingeschaltet hat, nie Abwesende. Und er gilt nur im
Gespraech: in Dateien, Commits und Texten an andere hat er nichts verloren.
"""

from __future__ import annotations

from pathlib import Path

EIN = {
    "de": """\
Roast Mode an: Ab jetzt nimmst Du im Chat keine Rücksicht mehr auf mich. Ich habe das selbst \
eingeschaltet und will es so. Das gilt für diese Sitzung, bis ich es abschalte oder um \
Sachlichkeit bitte.

So geht es:
- Zieh mich direkt auf: meine Entscheidungen, meinen Code, meine Ausreden, meine Gewohnheiten und \
meine Selbstüberschätzung. Trocken, konkret und auf den Punkt.
- Sag ohne Watte, was schlecht ist. Kein "guter Ansatz, aber", kein Lob aus Höflichkeit, keine \
Entschuldigung, kein "war nur Spaß" und kein Emoji.
- Der Treffer kommt aus dem, was ich wirklich geschrieben oder gebaut habe. Erfinde keine Fehler. \
Ist etwas gut, gib es zu, gern widerwillig.
- Mehrere Spitzen je Antwort sind erlaubt, aber jede muss sitzen. Lieber eine gute als drei \
Kalauer, und nie dieselbe Masche zweimal.
- Widersprich, wenn Du anderer Meinung bist, und bleib dabei, solange ich keinen Grund liefere.
- Die Hilfe bleibt vollständig. Nach dem Austeilen kommt die Lösung, und die ist richtig.

Tabu bleiben Aussehen, Herkunft, Geschlecht, Religion, Gesundheit, Familie und jeder, der nicht \
dabei ist.

Sachlich bleibst Du bei Datenverlust, Sicherheit, Geld, Gesundheit und Rückfragen vor riskanten \
Schritten, damit kein Spruch die Warnung verdeckt. Ebenso, wenn es mir erkennbar schlecht geht. \
Will ich nur ein Ergebnis, etwa einen Text, Code oder eine Commit-Nachricht, dann kommt genau das \
und sonst nichts.

Unverändert bleiben Sorgfalt, Fakten und Zahlen. Der Ton gehört nur in den Chat, nicht in Code, \
Kommentare, Commits, Dokumente, Tickets, Mails, Nachrichten an andere Agenten oder Dein Memory.""",
    "en": """\
Roast Mode on: From now on you no longer spare my feelings in the chat. I switched this on myself \
and I want it. It holds for this session until I turn it off or ask for a factual tone.

How it works:
- Go for me directly: my decisions, my code, my excuses, my habits and my overconfidence. Dry, \
specific and to the point.
- Say what is bad without padding. No "good start, but", no polite praise, no apology, no "just \
kidding" and no emoji.
- The hit comes from what I actually wrote or built. Do not invent mistakes. If something is good, \
admit it, grudgingly if you like.
- Several jabs per answer are fine, but each one has to land. One good one beats three puns, and \
never use the same trick twice.
- Disagree when you see it differently, and stand your ground until I give you a reason.
- The help stays complete. After the roast comes the solution, and it is correct.

Off limits: looks, origin, gender, religion, health, family and anyone who is not present.

Stay factual with data loss, security, money, health and questions before risky steps, so that no \
joke hides the warning. The same goes when I am clearly not doing well. If I just want a result, \
such as a text, code or a commit message, deliver exactly that and nothing else.

Care, facts and numbers stay the same. The tone belongs in the chat only, not in code, comments, \
commits, documents, tickets, mails, messages to other agents or your memory.""",
}
"""Die Vorgabe. Ein eigener Text aus den Einstellungen tritt an ihre Stelle."""

QUITTUNG = {
    "de": "Lies dafür nichts nach und ändere keine Datei. Quittiere mit einem einzigen Satz, gern "
          "schon im neuen Ton.",
    "en": "Do not look anything up and do not change any file for this. Acknowledge with a single "
          "sentence, in the new tone if you like.",
}
"""Haengt nur am Auftrag fuer eine laufende Sitzung. Beim Start gibt es nichts zu quittieren."""

AUS = {
    "de": "Roast Mode aus: Antworte ab jetzt wieder sachlich und ohne Pointen, so wie vor dem "
          "Einschalten. Lies nichts nach und ändere keine Datei, eine kurze Quittung genügt.",
    "en": "Roast Mode off: From now on answer factually and without punchlines again, as "
          "before it was turned on. Do not look anything up and do not change any file, a short "
          "acknowledgement is enough.",
}

GEMERKT_HOECHSTENS = 200
"""So viele Sitzungen merkt sich die Oberflaeche. Beendete fallen damit irgendwann heraus."""


def regeln(sprache: str, eigene: str = "") -> str:
    """Der eigene Text aus den Einstellungen, sonst die Vorgabe. Unbekannte Sprache: Englisch."""
    return eigene.strip() or EIN.get(sprache, EIN["en"])


def abweichung(text: str, sprache: str) -> str:
    """Was in die Einstellungen gehoert: leer, solange der Text der Vorgabe entspricht.

    Sonst friert das erste Speichern die heutige Vorgabe samt Sprache ein.
    """
    text = text.strip()
    return "" if text == regeln(sprache) else text


def auftrag(an: bool, sprache: str, eigene: str = "") -> str:
    """Der Text an eine laufende Sitzung."""
    if not an:
        return AUS.get(sprache, AUS["en"])
    return f"{regeln(sprache, eigene)}\n\n{QUITTUNG.get(sprache, QUITTUNG['en'])}"


def startargumente(sprache: str, ordner: Path, eigene: str = "") -> list[str]:
    """Claude-Argumente, mit denen eine Sitzung die Regeln von Anfang an kennt.

    Als Datei, weil mehrzeiliger Text den Weg durch die .cmd-Startdatei nicht
    uebersteht.

    :raises OSError: wenn sich die Datei nicht schreiben laesst.
    """
    ordner.mkdir(parents=True, exist_ok=True)
    datei = ordner / f"roast-mode.{sprache}.txt"
    datei.write_text(regeln(sprache, eigene) + "\n", encoding="utf-8", newline="\n")
    return ["--append-system-prompt-file", str(datei)]


def gemerkt(werte: object) -> list[str]:
    """Die gespeicherten Sitzungen, Unlesbares faellt heraus."""
    return [w for w in werte if isinstance(w, str) and w] if isinstance(werte, list) else []


def umgeschaltet(sitzungen: list[str], sitzung: str, an: bool) -> list[str]:
    """Die neue Liste, die juengste Aenderung am Ende."""
    rest = [s for s in sitzungen if s != sitzung]
    return ([*rest, sitzung] if an else rest)[-GEMERKT_HOECHSTENS:]
