# Prüfen in chatterdome

- **Schranken:** `ruff check src tests`, `mypy src tests`, `pytest`, dazu `node --test` in
  `skills/claude-bus` und `skills/operator`. pytest braucht in einem Prozess rund 8 Minuten. Je
  Testdatei ein Prozess, 8 parallel, sind es knapp 2.
- **`~/.claude/skills/operator` und `claude-bus` können Links hierher sein.** Dann ist jede
  Änderung sofort in allen laufenden Sitzungen aktiv. Größere Umbauten in einem Worktree.
- **Oberfläche:** `python -m chatterdome --demo` zeigt erfundene Daten. Mit echten Daten über
  `app.run_test()` und eine `LokaleQuelle`, bei der `senden` und `stoppen` gesperrt sind.
- **Bus:** `CLAUDE_BUS_DIR` auf eine Kopie von `~/.claude/bus` setzen. Liegt sie in einem
  Git-Repo, sperrt sich der Bus.
- **Einstellungen:** Die App schreibt `~/.chatterdome/settings.json`. Für Probefahrten umbiegen.
- **Sitzung starten und beenden:** `debatte_ablauf.erfassen` und `aufraeumen` mit einer frischen
  Kennung, ohne Prompt kostet das nichts. Danach zählen, ob alle fremden Sitzungen noch da sind.
- **Nie:** echten Sitzungen Aufträge schicken, sie beenden oder neu starten. Kein Test mit einem
  echten Rechnernamen als Ziel, der ginge per ssh hinaus.
