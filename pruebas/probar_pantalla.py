"""La pantalla de punta a punta: servidor real en modo réplica + navegador.

Levanta run.py con RAPPI_SELECTOR_REPLICA=1 en otro puerto, abre la pantalla,
apaga un producto con su botón y espera verlo apagado en las dos tiendas.
Guarda capturas en la carpeta temporal. Uso:  py pruebas\\probar_pantalla.py
"""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PUERTO = 8019


def main():
    datos = tempfile.mkdtemp()
    env = {**os.environ, "RAPPI_SELECTOR_REPLICA": "1", "RAPPI_SELECTOR_DATOS": datos}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.web:app", "--port", str(PUERTO),
                             "--log-level", "warning"], cwd=RAIZ, env=env)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/api/estado", timeout=1)
                break
            except Exception:
                time.sleep(0.2)
        return asyncio.run(navegar(Path(datos)))
    finally:
        proc.terminate()


async def navegar(carpeta):
    from playwright.async_api import async_playwright
    fallas = []

    def chequear(cond, texto):
        print(("  OK    " if cond else "  FALLA ") + texto)
        if not cond:
            fallas.append(texto)

    async with async_playwright() as p:
        nav = await p.chromium.launch(channel="chrome")
        page = await nav.new_page(viewport={"width": 1100, "height": 800})
        errores = []
        page.on("pageerror", lambda e: errores.append(str(e)))
        await page.goto(f"http://127.0.0.1:{PUERTO}/")
        fila = page.locator('.fila[data-p="agua con gas"]')
        await fila.wait_for(timeout=60000)
        await page.wait_for_function("() => document.getElementById('estado').textContent === 'Al día'",
                                     timeout=60000)
        await page.screenshot(path=str(carpeta / "1_inicio.png"), full_page=True)
        chequear(await page.locator(".fila").count() == 4, "4 productos en pantalla")
        chequear("no está en Turbo" in await page.locator('.fila[data-p="tarta de verdura chica"]').inner_text(),
                 "marca lo que falta en una tienda")

        await fila.get_by_role("button", name="Apagar hoy").click()
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(carpeta / "2_trabajando.png"), full_page=True)
        await page.wait_for_function(
            """() => { const t = document.querySelector('.fila[data-p="agua con gas"]').innerText;
                       return t.includes('Turbo · apagado') && t.includes('Común · apagado'); }""",
            timeout=90000)
        chequear(True, "el botón la apagó en las dos tiendas")
        chequear(await fila.get_by_role("button", name="Prender").count() == 1, "ahora ofrece Prender")

        await page.locator('#filtros [data-f="apagados"]').click()
        chequear(await page.locator(".fila").count() == 1, "filtro Apagados")
        await page.locator('#filtros [data-f="todos"]').click()
        await page.fill("#buscar", "tarta")
        chequear(await page.locator(".fila").count() == 2, "buscador")
        await page.fill("#buscar", "")
        await page.screenshot(path=str(carpeta / "3_apagada.png"), full_page=True)
        chequear(not errores, "sin errores de JS " + str(errores))
        await nav.close()
    print("Capturas en", carpeta)
    print("\nTODO OK" if not fallas else f"\n{len(fallas)} FALLAS")
    return 0 if not fallas else 1


if __name__ == "__main__":
    sys.exit(main())
