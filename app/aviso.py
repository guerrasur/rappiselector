"""Notificación de Windows (la que sale abajo a la derecha, con sonido).

Sin dependencias: la arma PowerShell con las clases de Windows. Si algo
falla (otra versión de Windows, notificaciones apagadas) no pasa nada: la
pantalla de la app avisa igual.
"""
import base64
import logging
import subprocess
import sys
from xml.sax.saxutils import escape

log = logging.getLogger("aviso")

# Se presenta como PowerShell, que Windows ya tiene registrado para notificar.
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def notificar_windows(titulo, texto, url=None):
    if sys.platform != "win32":
        return
    boton = (f'<actions><action content="Abrir Rappi Selector" activationType="protocol" '
             f'arguments="{escape(url, {chr(34): "&quot;"})}"/></actions>') if url else ""
    # scenario="reminder": queda en pantalla hasta que la persona la cierra.
    xml = (f'<toast scenario="reminder" launch="{escape(url or "", {chr(34): "&quot;"})}" '
           f'activationType="protocol"><visual><binding template="ToastGeneric">'
           f'<text>{escape(titulo)}</text><text>{escape(texto)}</text></binding></visual>'
           f'{boton}<audio src="ms-winsoundevent:Notification.Reminder"/></toast>')
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null\n"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        f"$x.LoadXml('{xml.replace(chr(39), chr(39) * 2)}')\n"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x)\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($t)\n"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode("ascii")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        log.exception("No pude mostrar la notificación de Windows")
