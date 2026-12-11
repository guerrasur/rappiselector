import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .aviso import notificar_windows
from .servicio import Servicio

RAIZ = Path(__file__).resolve().parent.parent
DATOS = Path(os.environ.get("RAPPI_SELECTOR_DATOS")
             or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "RappiSelector")
VERSION = (RAIZ / "VERSION").read_text(encoding="utf-8").strip() if (RAIZ / "VERSION").exists() else "dev"


def configurar_log():
    DATOS.mkdir(parents=True, exist_ok=True)
    formato = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    archivo = RotatingFileHandler(DATOS / "rappi-selector.log", maxBytes=2_000_000,
                                  backupCount=3, encoding="utf-8")
    archivo.setFormatter(formato)
    consola = logging.StreamHandler()
    consola.setFormatter(formato)
    raiz = logging.getLogger()
    raiz.setLevel(logging.INFO)
    raiz.handlers = [archivo, consola]


def leer_config():
    ruta = DATOS / "config.json"
    if not ruta.exists():
        return {}
    return json.loads(ruta.read_text(encoding="utf-8-sig"))


def leer_tiendas():
    """Las tiendas viven en config.json de la carpeta de datos, no en el código.
    Si todavía no hay, la pantalla pide elegirlas (lista vacía)."""
    tiendas = leer_config().get("tiendas") or []
    for t in tiendas:
        if not {"clave", "nombre", "store_id"} <= set(t):
            raise SystemExit("Cada tienda de config.json necesita clave, nombre y store_id")
    return tiendas


def guardar_tiendas(tiendas):
    config = leer_config()
    config["tiendas"] = tiendas
    DATOS.mkdir(parents=True, exist_ok=True)
    ruta = DATOS / "config.json"
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    temporal.replace(ruta)


servicio: Servicio = None


async def abrir_replica():
    """Modo prueba (RAPPI_SELECTOR_REPLICA=1): la réplica del portal en vez de Rappi."""
    from playwright.async_api import async_playwright
    html = (RAIZ / "pruebas" / "replica.html").read_text(encoding="utf-8")
    pw = await async_playwright().start()
    nav = await pw.chromium.launch(channel="chrome", headless=True)
    ctx = await nav.new_context(viewport={"width": 1400, "height": 900})
    await ctx.route("https://restaurantes.rappi.com/**", lambda r: r.fulfill(
        status=200, content_type="text/html; charset=utf-8", body=html))
    return await ctx.new_page()


@asynccontextmanager
async def ciclo_de_vida(app):
    global servicio
    configurar_log()
    logging.getLogger("web").info("Rappi Selector %s", VERSION)
    if os.environ.get("RAPPI_SELECTOR_REPLICA") == "1":
        # Modo prueba: con RAPPI_SELECTOR_REPLICA_VACIA=1 arranca sin tiendas
        # para probar la pantalla de configuración.
        tiendas = leer_tiendas() if os.environ.get("RAPPI_SELECTOR_REPLICA_VACIA") == "1" else [
            {"clave": "turbo", "nombre": "Turbo", "store_id": "AR200"},
            {"clave": "comun", "nombre": "Común", "store_id": "AR100"}]
        servicio = Servicio(tiendas, DATOS, abrir_pagina=abrir_replica)
    else:
        url = f"http://127.0.0.1:{os.environ.get('RAPPI_SELECTOR_PUERTO') or 8010}"
        servicio = Servicio(leer_tiendas(), DATOS,
                            notificar=lambda titulo, texto: notificar_windows(titulo, texto, url))
    tarea = asyncio.create_task(servicio.correr())
    yield
    tarea.cancel()
    await servicio.cerrar()


app = FastAPI(lifespan=ciclo_de_vida)


@app.get("/")
def inicio():
    return FileResponse(RAIZ / "static" / "index.html", headers={"Cache-Control": "no-store"})


ICONO = RAIZ / "rappi.ico"


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """El icono de la pestaña. Vive en la raíz porque el mismo archivo lo usa
    el acceso directo del escritorio (ver crear_acceso.ps1)."""
    if not ICONO.exists():
        raise HTTPException(404, "no hay icono")
    return FileResponse(ICONO, media_type="image/x-icon")


@app.get("/icono.png", include_in_schema=False)
def icono_png():
    return FileResponse(RAIZ / "rappi.png", media_type="image/png")


@app.get("/api/estado")
async def estado():
    return {**servicio.estado(), "version": VERSION}


class Accion(BaseModel):
    producto: str
    accion: str


@app.post("/api/accion")
async def accion(a: Accion):
    try:
        nuevas = servicio.encolar(a.producto, a.accion)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"encoladas": len(nuevas)}


@app.post("/api/actualizar")
async def actualizar():
    servicio.actualizar()
    return {"ok": True}


@app.post("/api/sesion")
async def sesion():
    servicio.ya_inicie_sesion()
    return {"ok": True}


@app.post("/api/abrir-rappi")
async def abrir_rappi():
    servicio.abrir_rappi()
    return {"ok": True}


@app.post("/api/cancelar/{tarea_id}")
async def cancelar(tarea_id: int):
    return {"ok": servicio.cancelar(tarea_id)}


@app.post("/api/tiendas/buscar")
async def buscar_tiendas():
    servicio.buscar_tiendas()
    return {"ok": True}


class TiendaElegida(BaseModel):
    store_id: str
    nombre: str


class Tiendas(BaseModel):
    tiendas: list[TiendaElegida]


@app.post("/api/tiendas")
async def elegir_tiendas(t: Tiendas):
    """Guarda las tiendas elegidas en config.json y arranca con ellas."""
    if not t.tiendas:
        raise HTTPException(400, "Elegí al menos una tienda")
    ofrecidas = {d["store_id"] for d in servicio.disponibles or []}
    actuales = {x["store_id"]: x["clave"] for x in servicio.tiendas}
    nuevas, usadas = [], set()
    for e in t.tiendas:
        store_id, nombre = e.store_id.strip(), " ".join(e.nombre.split())
        if store_id not in ofrecidas and store_id not in actuales:
            raise HTTPException(400, f"La tienda {store_id} no está en tu cuenta de Rappi")
        if not nombre:
            raise HTTPException(400, f"Ponele un nombre a la tienda {store_id}")
        if store_id in usadas:
            continue
        usadas.add(store_id)
        nuevas.append({"clave": actuales.get(store_id) or "t" + "".join(filter(str.isdigit, store_id)),
                       "nombre": nombre, "store_id": store_id})
    if len({n["nombre"].casefold() for n in nuevas}) != len(nuevas):
        raise HTTPException(400, "Dos tiendas tienen el mismo nombre")
    guardar_tiendas(nuevas)
    servicio.configurar(nuevas)
    logging.getLogger("web").info("Tiendas elegidas: %s", ", ".join(n["nombre"] for n in nuevas))
    return {"ok": True}
