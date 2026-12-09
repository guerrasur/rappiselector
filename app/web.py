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


def leer_tiendas():
    """Las tiendas viven en config.json de la carpeta de datos, no en el código."""
    ruta = DATOS / "config.json"
    if not ruta.exists():
        raise SystemExit(f"Falta {ruta} con las tiendas de Rappi")
    tiendas = json.loads(ruta.read_text(encoding="utf-8-sig"))["tiendas"]
    for t in tiendas:
        if not {"clave", "nombre", "store_id"} <= set(t):
            raise SystemExit("Cada tienda de config.json necesita clave, nombre y store_id")
    return tiendas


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
        tiendas = [{"clave": "turbo", "nombre": "Turbo", "store_id": "AR200"},
                   {"clave": "comun", "nombre": "Común", "store_id": "AR100"}]
        servicio = Servicio(tiendas, DATOS, abrir_pagina=abrir_replica)
    else:
        servicio = Servicio(leer_tiendas(), DATOS)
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
def estado():
    return {**servicio.estado(), "version": VERSION}


class Accion(BaseModel):
    producto: str
    accion: str


@app.post("/api/accion")
def accion(a: Accion):
    try:
        nuevas = servicio.encolar(a.producto, a.accion)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"encoladas": len(nuevas)}


@app.post("/api/actualizar")
def actualizar():
    servicio.actualizar()
    return {"ok": True}


@app.post("/api/sesion")
def sesion():
    servicio.ya_inicie_sesion()
    return {"ok": True}


@app.post("/api/cancelar/{tarea_id}")
def cancelar(tarea_id: int):
    return {"ok": servicio.cancelar(tarea_id)}
