"""Prueba de punta a punta contra la réplica del Portal Aliados (datos inventados).

Corre el Servicio real (cola, lecturas, confirmación) y el PortalRappi real
contra pruebas/replica.html servida en lugar de restaurantes.rappi.com.
No toca Rappi. Uso:  py pruebas\\probar_app.py
"""
import asyncio
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from playwright.async_api import async_playwright  # noqa: E402

from app.servicio import Servicio, clave_de  # noqa: E402

REPLICA = (RAIZ / "pruebas" / "replica.html").read_text(encoding="utf-8")
LOGIN = ("<!DOCTYPE html><html><body><h1>Ingresá</h1>"
         "<input type='email'><input type='password'></body></html>")
TIENDAS = [{"clave": "turbo", "nombre": "Turbo", "store_id": "AR200"},
           {"clave": "comun", "nombre": "Común", "store_id": "AR100"}]

fallas = []


def chequear(cond, texto):
    print(("  OK    " if cond else "  FALLA ") + texto)
    if not cond:
        fallas.append(texto)


async def esperar(cond, segundos=60, texto="condición"):
    for _ in range(int(segundos * 10)):
        if cond():
            return True
        await asyncio.sleep(0.1)
    print("  (se agotó la espera: " + texto + ")")
    return False


def sin_cola(s):
    return not any(t.estado in ("pendiente", "corriendo", "verificando") for t in s.tareas)


async def estado_en_replica(page, tienda, nombre):
    return await page.evaluate("([t, n]) => localStorage.getItem('estado:' + t + ':' + n) !== 'off'",
                               [tienda, nombre])


async def main():
    print("A) claves para juntar tiendas")
    chequear(clave_de("Coca-Cola Zero") == clave_de("coca cola  zero"), "Coca-Cola Zero = coca cola zero")
    chequear(clave_de("Atún") == clave_de("Atun "), "Atún = Atun")
    chequear(clave_de("Tarta de verdura") != clave_de("Tarta de verdura chica"), "un prefijo no es el mismo producto")

    estado = {"login": False}
    async with async_playwright() as p:
        nav = await p.chromium.launch(channel="chrome", headless=True)
        ctx = await nav.new_context(viewport={"width": 1400, "height": 900})

        async def servir(route):
            cuerpo = LOGIN if estado["login"] else REPLICA
            await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=cuerpo)
        await ctx.route("https://restaurantes.rappi.com/**", servir)
        page = await ctx.new_page()
        navegaciones = []
        page.on("framenavigated", lambda f: navegaciones.append(f.url) if f == page.main_frame else None)

        paginas = {"actual": page}

        async def abrir():
            # Si la persona cerró la pestaña, la app abre una nueva.
            if paginas["actual"].is_closed():
                paginas["actual"] = await ctx.new_page()
            return paginas["actual"]
        datos = Path(tempfile.mkdtemp())
        notificaciones = []
        s = Servicio(TIENDAS, datos, abrir_pagina=abrir, intervalo_sesion=0.3,
                     notificar=lambda titulo, texto: notificaciones.append(titulo))
        tarea = asyncio.create_task(s.correr())
        try:
            print("B) al abrir lee las dos cartas y arma un solo menú")
            await esperar(lambda: len(s.lecturas) == 2, texto="lecturas")
            claves = {k: sorted(v["tiendas"]) for k, v in s.productos.items()}
            chequear(claves.get("tarta de verdura") == ["comun", "turbo"], "Tarta de verdura en las dos")
            chequear(claves.get("agua con gas") == ["comun", "turbo"], "Agua con gas en las dos")
            chequear(claves.get("tarta de verdura chica") == ["comun"], "Tarta chica solo en Común")
            chequear(claves.get("coca cola zero") == ["turbo"], "Coca-Cola Zero solo en Turbo")
            chequear(s.productos["agua con gas"]["categoria"] == "Bebidas", "categoría leída")
            chequear(all(d["disponible"] is True for p in s.productos.values()
                         for d in p["tiendas"].values()), "todo prendido al arrancar")

            print("C) un botón apaga en las dos tiendas")
            nuevas = s.encolar("agua con gas", "apagar_hoy")
            chequear(len(nuevas) == 2, "dos tareas, una por tienda")
            await esperar(lambda: sin_cola(s), texto="apagar agua")
            chequear(all(t.estado == "ok" for t in nuevas), "las dos confirmadas: " +
                     str([(t.tienda, t.estado, t.mensaje) for t in nuevas]))
            chequear(not await estado_en_replica(page, "100", "Agua con gas"), "apagada en Común (réplica)")
            chequear(not await estado_en_replica(page, "200", "Agua con gas"), "apagada en Turbo (réplica)")
            chequear(all(d["disponible"] is False for d in s.productos["agua con gas"]["tiendas"].values()),
                     "la pantalla la muestra apagada en las dos")

            print("D) un prefijo no arrastra al otro producto")
            nuevas = s.encolar("tarta de verdura", "apagar")
            await esperar(lambda: sin_cola(s), texto="apagar tarta")
            chequear(all(t.estado == "ok" for t in nuevas), "tarta apagada en las dos")
            chequear(await estado_en_replica(page, "100", "Tarta de verdura chica"), "la chica sigue prendida")

            print("E) prender, sin diálogo")
            nuevas = s.encolar("agua con gas", "prender")
            await esperar(lambda: sin_cola(s), texto="prender agua")
            chequear(all(t.estado == "ok" for t in nuevas), "prendida en las dos")
            chequear(await estado_en_replica(page, "100", "Agua con gas")
                     and await estado_en_replica(page, "200", "Agua con gas"), "prendida en la réplica")

            print("F) producto de una sola tienda")
            nuevas = s.encolar("coca cola zero", "apagar_hoy")
            chequear([t.tienda for t in nuevas] == ["turbo"], "solo una tarea, en Turbo")
            await esperar(lambda: sin_cola(s), texto="apagar coca")
            chequear(nuevas and nuevas[0].estado == "ok", "apagada en Turbo")

            print("G) la última intención manda")
            s.encolar("coca cola zero", "prender")
            s.encolar("coca cola zero", "apagar")
            s.encolar("coca cola zero", "prender")
            await esperar(lambda: sin_cola(s), texto="intenciones")
            vivas = [t for t in s.tareas if t.producto == "coca cola zero" and t.estado == "ok"]
            chequear(await estado_en_replica(page, "200", "Coca-Cola Zero"), "quedó prendida")
            chequear(vivas[-1].accion == "prender", "lo último hecho fue prender")

            print("H) lo que ya está como se pide no se encola")
            chequear(s.encolar("coca cola zero", "prender") == [], "prender algo prendido: nada")

            print("I) aviso con cruz al entrar")
            await page.evaluate("localStorage.setItem('promo', '1')")
            s.actualizar()
            antes = dict(s.lecturas)
            await esperar(lambda: all(s.lecturas.get(k, 0) > antes.get(k, 0) for k in ("turbo", "comun")),
                          texto="relectura con aviso")
            chequear(all(s.lecturas[k] > antes[k] for k in ("turbo", "comun")), "releyó las dos con el aviso")
            await page.evaluate("localStorage.removeItem('promo')")

            print("J) sesión caída: espera sin navegar y sigue sola")
            estado["login"] = True
            s.encolar("tarta de verdura", "prender")
            await esperar(lambda: s.sesion == "login", texto="detectar login")
            chequear(s.sesion == "login", "detecta el login")
            n = len(navegaciones)
            await asyncio.sleep(2)
            chequear(len(navegaciones) == n, "no navega mientras espera")
            chequear(any(t.estado == "pendiente" for t in s.tareas), "el pedido queda en cola")
            chequear(notificaciones == ["Rappi pide iniciar sesión"],
                     "notifica una sola vez: " + str(notificaciones))
            estado["login"] = False
            await page.goto("https://restaurantes.rappi.com/menu?storeIds=AR100")  # la persona entra
            await esperar(lambda: sin_cola(s) and s.sesion == "ok", texto="seguir tras login")
            chequear(s.sesion == "ok", "retoma sola al ver el menú")
            chequear(await estado_en_replica(page, "100", "Tarta de verdura")
                     and await estado_en_replica(page, "200", "Tarta de verdura"), "y hace lo pendiente")

            print("K) panel abierto al entrar (pantalla ancha)")
            await page.evaluate("localStorage.setItem('ancho', '1')")
            nuevas = s.encolar("agua con gas", "apagar_hoy")
            await esperar(lambda: sin_cola(s), texto="ancho")
            chequear(all(t.estado == "ok" for t in nuevas), "apaga igual con el panel abierto solo")
            await page.evaluate("localStorage.removeItem('ancho')")

            print("L) carta que tarda en dibujar las filas (Bebidas última)")
            await page.evaluate("localStorage.setItem('lenta', '1')")
            s.actualizar()
            antes = dict(s.lecturas)
            await esperar(lambda: all(s.lecturas.get(k, 0) > antes.get(k, 0) for k in ("turbo", "comun")),
                          texto="relectura lenta")
            claves = {k: sorted(v["tiendas"]) for k, v in s.productos.items()}
            chequear(claves.get("agua con gas") == ["comun", "turbo"], "Agua con gas en las dos")
            chequear(claves.get("coca cola zero") == ["turbo"], "Coca-Cola Zero sigue en Turbo")
            chequear(len(s.productos) == 4, f"los 4 productos (hay {len(s.productos)})")
            nuevas = s.encolar("agua con gas", "prender")
            await esperar(lambda: sin_cola(s), texto="prender lenta")
            chequear(all(t.estado == "ok" for t in nuevas), "prende Bebidas en las dos con la carta lenta: "
                     + str([(t.tienda, t.estado, t.mensaje) for t in nuevas]))
            await page.evaluate("localStorage.removeItem('lenta')")

            print("M) la persona cierra la ventana de Rappi")
            await esperar(lambda: sin_cola(s) and not s.haciendo, texto="quieto")
            await page.close()
            await esperar(lambda: s.cerrado, 10, "detectar cierre")
            chequear(s.estado()["cerrado"], "avisa que se cerró")
            nuevas = s.encolar("agua con gas", "apagar_hoy")
            await asyncio.sleep(2)
            chequear(len(ctx.pages) == 0, "no la reabre sola")
            chequear(all(t.estado == "pendiente" for t in nuevas), "lo pedido queda en cola")
            s.abrir_rappi()
            await esperar(lambda: sin_cola(s), texto="seguir al reabrir")
            chequear(not s.cerrado and all(t.estado == "ok" for t in nuevas),
                     "con «Abrir Rappi» reabre y hace lo pendiente: "
                     + str([(t.tienda, t.estado, t.mensaje) for t in nuevas]))
            p2 = paginas["actual"]
            chequear(not await estado_en_replica(p2, "100", "Agua con gas")
                     and not await estado_en_replica(p2, "200", "Agua con gas"), "apagada en las dos")

            print("N) se cierra en medio de una operación")
            nuevas = s.encolar("agua con gas", "prender")
            await esperar(lambda: any(t.estado in ("corriendo", "verificando") for t in nuevas)
                          or sin_cola(s), 30, "empezar")
            await p2.close()
            await esperar(lambda: s.cerrado, 10, "detectar cierre")
            chequear(s.cerrado, "avisa que se cerró")
            chequear(not any(t.estado in ("corriendo", "verificando") for t in nuevas)
                     and not any(t.estado == "error" for t in nuevas), "nada queda a medias ni en error")
            s.abrir_rappi()
            await esperar(lambda: sin_cola(s), texto="terminar al reabrir")
            chequear(all(t.estado == "ok" for t in nuevas), "termina al reabrir: "
                     + str([(t.tienda, t.estado, t.mensaje) for t in nuevas]))
        finally:
            tarea.cancel()
            await nav.close()
    print("\nTODO OK" if not fallas else f"\n{len(fallas)} FALLAS")
    return not fallas


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
