"""Welcher Tab des Windows Terminals gerade vorn ist.

``wt nt`` holt den neuen Tab immer nach vorn, einen Schalter dagegen gibt es nicht.
``focus-tab -t N`` hinter demselben Aufruf holt den alten zurueck, nur muss man N
kennen. Das verraet die Bedienungshilfe von Windows (UI Automation). Belegt am
30.12.2026: der neue Tab startet auch im Hintergrund, in voller Groesse.
"""

from __future__ import annotations

import os
import subprocess
import sys

from chatterdome.kern.umgebung import EIGENE_KONSOLE

_FENSTERKLASSE = "CASCADIA_HOSTING_WINDOW_CLASS"

_SKRIPT = """
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A = [Windows.Automation.AutomationElement]
$tab = New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, [Windows.Automation.ControlType]::TabItem)
$i = 0
foreach ($t in $A::FromHandle([IntPtr]FENSTER).FindAll('Descendants', $tab)) {
  if ($t.GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected) { $i; break }
  $i++
}
"""  # noqa: E501


def aktiver_tab() -> int | None:
    """Index des Tabs, der im obersten Windows Terminal zu sehen ist.

    :returns: None, wenn Chatterdome woanders laeuft oder sich nichts feststellen
        laesst. Dann kommt der neue Tab nach vorn, wie ohne diese Abfrage.
    """
    fenster = _vorderes_terminal() if os.environ.get("WT_SESSION") else 0
    if not fenster:
        return None
    try:
        lauf = subprocess.run(  # fester Befehl, keine Shell
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             _SKRIPT.replace("FENSTER", str(fenster))],
            capture_output=True, stdin=subprocess.DEVNULL, text=True,
            timeout=10, check=False, creationflags=EIGENE_KONSOLE,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    zahl = lauf.stdout.strip()
    return int(zahl) if zahl.isdecimal() else None


def _vorderes_terminal() -> int:
    """Kennung des obersten Windows Terminals, 0 wenn keins offen ist.

    Nicht das Vordergrundfenster: wer nach dem Klick zum Browser wechselt, hat sonst
    beim Zurueckkommen den neuen Tab vor sich. ``wt -w 0`` nimmt das zuletzt benutzte
    Terminal, und das liegt in der Fensterreihenfolge oben.
    """
    if sys.platform == "win32":
        import ctypes

        suche = ctypes.WinDLL("user32").FindWindowExW
        suche.restype = ctypes.c_void_p
        suche.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
        return int(suche(None, None, _FENSTERKLASSE, None) or 0)
    return 0
