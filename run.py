"""Arranca Rappi Selector y abre la pantalla en el navegador."""
import os
import socket
import sys
import threading
import time
import webbrowser

PUERTO = int(os.environ.get("RAPPI_SELECTOR_PUERTO") or 8010)
URL = f"http://127.0.0.1:{PUERTO}"


def ya_corriendo():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PUERTO)) == 0


def abrir_cuando_este():
    for _ in range(100):
        if ya_corriendo():
            webbrowser.open(URL)
            return
        time.sleep(0.2)


if __name__ == "__main__":
    if ya_corriendo():
        print("Rappi Selector ya está abierto: abro la pantalla.")
        webbrowser.open(URL)
        sys.exit(0)
    import uvicorn
    threading.Thread(target=abrir_cuando_este, daemon=True).start()
    uvicorn.run("app.web:app", host="127.0.0.1", port=PUERTO, log_level="warning")
