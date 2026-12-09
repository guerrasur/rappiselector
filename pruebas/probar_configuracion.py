"""Primer arranque sin tiendas: la pantalla pide elegirlas de la lista de Rappi.

Levanta el servidor real en modo réplica SIN tiendas configuradas, abre la
pantalla, espera la lista que lee del panel «Elige una tienda», elige dos,
les pone nombre, guarda y espera la carta unificada. Después reabre
«Tiendas» y saca una. No toca Rappi. Uso:  py pruebas\\probar_configuracion.py
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PUERTO = 8018


def main():
    datos = tempfile.mkdtemp()
    env = {**os.environ, "RAPPI_SELECTOR_REPLICA": "1", "RAPPI_SELECTOR_REPLICA_VACIA": "1",
           "RAPPI_SELECTOR_DATOS": datos}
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

        print("A) sin tiendas: pide elegirlas")
        await page.locator(".opcion").first.wait_for(timeout=60000)
        await page.screenshot(path=str(carpeta / "1_elegir.png"), full_page=True)
        chequear(await page.locator(".opcion").count() == 4, "las 4 tiendas de la cuenta, con las plegadas")
        chequear(await page.locator(".marca-t").all_inner_texts() == ["MARCA DEMO", "MARCA DEMO - TURBO"]
                 or await page.locator(".marca-t").all_inner_texts() == ["Marca Demo", "Marca Demo - Turbo"],
                 "agrupadas por marca")
        chequear(await page.locator("#herramientas").is_hidden(), "no muestra la carta todavía")
        chequear(await page.locator("#cfg-guardar").is_disabled(), "no deja guardar sin elegir")

        print("B) elegir dos y ponerles nombre")
        await page.locator('.opcion[data-id="200"] input[type=checkbox]').check()
        await page.locator('.opcion[data-id="200"] input[type=text]').fill("Turbo")
        await page.locator('.opcion[data-id="100"] input[type=checkbox]').check()
        await page.locator('.opcion[data-id="100"] input[type=text]').fill("")
        chequear(await page.locator("#cfg-guardar").is_disabled(), "no deja guardar sin nombre")
        await page.locator('.opcion[data-id="100"] input[type=text]').fill("Común")
        await page.wait_for_timeout(1500)   # varios refrescos: no se pierde lo escrito
        chequear(await page.locator('.opcion[data-id="100"] input[type=text]').input_value() == "Común",
                 "lo escrito sobrevive al refresco")
        await page.locator("#cfg-guardar").click()

        print("C) guarda y arma el menú")
        await page.locator('.fila[data-p="agua con gas"]').wait_for(timeout=90000)
        await page.wait_for_function("() => document.getElementById('estado').textContent === 'Al día'",
                                     timeout=90000)
        await page.screenshot(path=str(carpeta / "2_menu.png"), full_page=True)
        config = json.loads((carpeta / "config.json").read_text(encoding="utf-8"))
        chequear([(t["nombre"], t["store_id"]) for t in config["tiendas"]] == [("Común", "100"), ("Turbo", "200")],
                 "config.json con las dos tiendas " + str(config))
        chequear(await page.locator(".fila").count() == 4, "4 productos en pantalla")
        chequear("no está en Turbo" in await page.locator('.fila[data-p="tarta de verdura chica"]').inner_text(),
                 "usa los nombres elegidos")

        print("D) un botón apaga en las dos")
        fila = page.locator('.fila[data-p="agua con gas"]')
        await fila.get_by_role("button", name="Apagar hoy").click()
        await page.wait_for_function(
            """() => { const t = document.querySelector('.fila[data-p="agua con gas"]').innerText;
                       return t.includes('Turbo · apagado') && t.includes('Común · apagado'); }""",
            timeout=90000)
        chequear(True, "apagada en Turbo y Común")

        print("E) Tiendas: sacar una")
        await page.locator("#tiendas").click()
        await page.locator(".opcion").first.wait_for(timeout=60000)
        chequear(await page.locator('.opcion[data-id="200"] input[type=checkbox]').is_checked(),
                 "muestra tildadas las guardadas")
        await page.locator('.opcion[data-id="100"] input[type=checkbox]').uncheck()
        await page.locator("#cfg-guardar").click()
        await page.wait_for_function(
            """() => document.querySelectorAll('.fila').length === 3
                     && document.getElementById('estado').textContent === 'Al día'""", timeout=90000)
        config = json.loads((carpeta / "config.json").read_text(encoding="utf-8"))
        chequear([t["nombre"] for t in config["tiendas"]] == ["Turbo"], "quedó solo Turbo")
        chequear("Común" not in await page.locator("#lista").inner_text(), "Común ya no aparece")
        await page.screenshot(path=str(carpeta / "3_una.png"), full_page=True)
        chequear(not errores, "sin errores de JS " + str(errores))
        await nav.close()
    print("Capturas en", carpeta)
    print("\nTODO OK" if not fallas else f"\n{len(fallas)} FALLAS")
    return 0 if not fallas else 1


if __name__ == "__main__":
    sys.exit(main())
