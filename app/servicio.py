"""Estado de la app, cola de tareas y el ciclo que trabaja con el navegador.

Una sola pestaña de Rappi, una sola cosa a la vez. Una acción de la pantalla
se convierte en una tarea por tienda; la cola hace primero las de la tienda
que ya está abierta (cambiar de tienda cuesta unos segundos), recarga y
relee para confirmar, y recién ahí pasa a la otra.
"""
import asyncio
import itertools
import logging
import re
import shutil
import time
import unicodedata
from pathlib import Path

from .portal import ErrorPortal, PortalRappi, SesionCaida

log = logging.getLogger("servicio")

# Mientras Rappi siga pidiendo la sesión, se vuelve a notificar cada tanto.
REPETIR_AVISO = 300

ACCIONES = {"apagar_hoy": "Apagar por hoy", "apagar": "Apagar indefinido", "prender": "Prender"}


def clave_de(nombre):
    """Para juntar el mismo producto de las dos tiendas: sin tildes, sin
    mayúsculas, sin signos ni espacios de más. «Coca-Cola» = «coca cola»."""
    t = unicodedata.normalize("NFKD", nombre or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return " ".join(re.sub(r"[^0-9a-zñ]+", " ", t).split())


class Tarea:
    _ids = itertools.count(1)

    def __init__(self, producto, tienda, accion):
        self.id = next(self._ids)
        self.producto = producto      # clave del producto
        self.tienda = tienda          # clave de la tienda
        self.accion = accion
        self.estado = "pendiente"     # pendiente, corriendo, verificando, ok, error, cancelada
        self.mensaje = ""
        self.intentos = 0
        self.creada = time.time()
        self.terminada = None

    def a_dict(self):
        return {"id": self.id, "producto": self.producto, "tienda": self.tienda,
                "accion": self.accion, "estado": self.estado, "mensaje": self.mensaje}


class Servicio:
    def __init__(self, tiendas, datos: Path, abrir_pagina=None, intervalo_sesion=3.0,
                 notificar=None):
        # notificar(titulo, texto): la notificación de Windows. Se llama al
        # pasar a «login» o «verificacion» y se repite cada REPETIR_AVISO s.
        self._notificar = notificar
        self._avisado = 0.0                     # cuándo se notificó la sesión caída
        self._traer_rappi = False               # poner la ventana de Rappi adelante
        self.tiendas = tiendas                  # [{'clave','nombre','store_id'}]
        self.datos = datos
        self._abrir_pagina_externa = abrir_pagina
        self.intervalo_sesion = intervalo_sesion
        self.productos = {}                     # clave -> producto
        self.tareas = []
        self.sesion = "iniciando"               # iniciando, ok, login, verificacion
        self.haciendo = "Abriendo Chrome…"
        self.error = ""
        self.lecturas = {}                      # tienda -> timestamp
        self.pedir_lectura = True
        self.reintentar_sesion = False
        # Configuración de tiendas: la lista que ofrece el panel de Rappi.
        self.disponibles = None                 # [{'store_id','nombre','marca'}] o None
        self.pedir_listado = not tiendas        # sin tiendas: buscarlas al entrar
        self.error_listado = ""
        self._despertar = asyncio.Event()
        self._playwright = None
        self._contexto = None
        self.page = None
        self.portal = None
        # La persona cerró la pestaña o el Chrome de Rappi: no se reabre solo
        # (sería pelearle), se avisa y se espera el botón «Abrir Rappi».
        self.cerrado = False
        self._cerrada = None                    # la pestaña cuyo cierre ya se avisó

    # ------------------------------------------------------------------
    #  Lo que ve la pantalla
    # ------------------------------------------------------------------
    def tienda(self, clave):
        return next(t for t in self.tiendas if t["clave"] == clave)

    def estado(self):
        vivas = [t for t in self.tareas if t.estado in ("pendiente", "corriendo", "verificando")]
        recientes = [t for t in self.tareas if t.estado in ("ok", "error", "cancelada")
                     and t.terminada and time.time() - t.terminada < 120]
        return {
            "tiendas": [{"clave": t["clave"], "nombre": t["nombre"], "store_id": t["store_id"],
                         "leida": self.lecturas.get(t["clave"])} for t in self.tiendas],
            "configurada": bool(self.tiendas),
            "disponibles": self.disponibles,
            "listando": self.pedir_listado,
            "error_listado": self.error_listado,
            "sesion": self.sesion,
            "cerrado": self.cerrado,
            "haciendo": self.haciendo,
            "error": self.error,
            "productos": sorted(self.productos.values(),
                                key=lambda p: (p["orden_categoria"], p["orden"])),
            "tareas": [t.a_dict() for t in vivas],
            "recientes": [t.a_dict() for t in recientes[-30:]],
        }

    def _avisar(self):
        self._despertar.set()

    @property
    def sesion(self):
        return self._sesion

    @sesion.setter
    def sesion(self, valor):
        anterior = getattr(self, "_sesion", None)
        self._sesion = valor
        if valor in ("login", "verificacion") and valor != anterior:
            self._notificar_sesion()
            self._traer_rappi = True
        elif valor not in ("login", "verificacion"):
            self._avisado = 0.0

    def _notificar_sesion(self):
        self._avisado = time.time()
        if not self._notificar:
            return
        if self._sesion == "login":
            titulo, texto = "Rappi pide iniciar sesión", "Entrá a Rappi en la ventana de Chrome que abrió la app."
        else:
            titulo, texto = "Rappi pide el código de verificación", "Ponelo en la ventana de Chrome que abrió la app."
        if any(t.estado == "pendiente" for t in self.tareas):
            texto += " Hay cambios esperando en cola."
        try:
            self._notificar(titulo, texto)
        except Exception:
            log.exception("No pude notificar")

    async def _mostrar_rappi(self):
        """La ventana de Rappi al frente, para que se vea dónde iniciar sesión."""
        self._traer_rappi = False
        try:
            await self.page.bring_to_front()
        except Exception:
            pass

    # ------------------------------------------------------------------
    #  Pedidos de la pantalla
    # ------------------------------------------------------------------
    def encolar(self, producto, accion):
        if accion not in ACCIONES:
            raise ValueError("Acción desconocida")
        p = self.productos.get(producto)
        if not p:
            raise ValueError("Ese producto ya no está en la carta; tocá Actualizar")
        nuevas = []
        for clave, dato in p["tiendas"].items():
            if dato["duplicado"]:
                continue
            # La última intención manda: lo pendiente para este producto en esta
            # tienda se reemplaza (apagar y enseguida prender = prender).
            for t in self.tareas:
                if t.producto == producto and t.tienda == clave and t.estado == "pendiente":
                    t.estado, t.mensaje, t.terminada = "cancelada", "Reemplazada", time.time()
            quiere = accion == "prender"
            corriendo = any(t.producto == producto and t.tienda == clave
                            and t.estado in ("corriendo", "verificando") for t in self.tareas)
            if dato["disponible"] == quiere and not corriendo:
                continue
            t = Tarea(producto, clave, accion)
            self.tareas.append(t)
            nuevas.append(t)
        self._podar()
        self._avisar()
        return nuevas

    def cancelar(self, tarea_id):
        for t in self.tareas:
            if t.id == tarea_id and t.estado == "pendiente":
                t.estado, t.mensaje, t.terminada = "cancelada", "Cancelada", time.time()
                return True
        return False

    def actualizar(self):
        self.pedir_lectura = True
        self._avisar()

    def buscar_tiendas(self):
        """La pantalla de configuración pide la lista de tiendas de la cuenta."""
        self.pedir_listado = True
        self.error_listado = ""
        self._avisar()

    def configurar(self, tiendas):
        """Reemplaza las tiendas con las elegidas. Lo pendiente se cancela y la
        carta se vuelve a leer de cero."""
        for t in self.tareas:
            if t.estado == "pendiente":
                t.estado, t.mensaje, t.terminada = "cancelada", "Cambiaron las tiendas", time.time()
        self.tiendas = tiendas
        self.productos = {}
        self.lecturas = {}
        self.pedir_lectura = True
        self._avisar()

    def abrir_rappi(self):
        """Botón «Abrir Rappi»: vuelve a abrir la ventana y sigue con lo pendiente."""
        if self.cerrado:
            log.info("Vuelvo a abrir Rappi")
        self.cerrado = False
        self._avisar()

    def _reponer_en_curso(self):
        for t in self.tareas:
            if t.estado in ("corriendo", "verificando"):
                # No fue culpa de Rappi: no gasta el reintento.
                t.estado, t.intentos, t.mensaje = "pendiente", max(0, t.intentos - 1), ""

    def _se_cerro(self, *_):
        """La pestaña de Rappi (o todo Chrome) se cerró. Se avisa una vez por
        pestaña: si la persona ya tocó «Abrir Rappi», el error que deja la
        operación cortada no cuenta como otro cierre."""
        self._reponer_en_curso()
        if self.cerrado or self._cerrada is self.page:
            return
        self._cerrada = self.page
        self.cerrado = True
        self.haciendo = ""
        log.warning("Se cerró la ventana de Rappi; espero a que la vuelvas a abrir")
        self._avisar()

    def ya_inicie_sesion(self):
        self.reintentar_sesion = True
        self._avisar()

    def _podar(self):
        viejas = [t for t in self.tareas if t.terminada and time.time() - t.terminada > 600]
        for t in viejas:
            self.tareas.remove(t)

    # ------------------------------------------------------------------
    #  Lecturas
    # ------------------------------------------------------------------
    def _aplicar_lectura(self, tienda, filas):
        """Reemplaza lo que se sabía de esa tienda por lo que se acaba de leer."""
        for p in self.productos.values():
            p["tiendas"].pop(tienda, None)
        cuenta = {}
        for f in filas:
            cuenta[clave_de(f["nombre"])] = cuenta.get(clave_de(f["nombre"]), 0) + 1
        principal = self.tiendas[0]["clave"]
        for i, f in enumerate(filas):
            clave = clave_de(f["nombre"])
            nuevo = clave not in self.productos
            p = self.productos.setdefault(clave, {"clave": clave, "tiendas": {}})
            # Nombre, categoría y orden que se muestran: los de la primera tienda.
            if nuevo or tienda == principal or principal not in p["tiendas"]:
                p.update(nombre=f["nombre"], categoria=f["categoria"], orden=i)
            dup = cuenta[clave] > 1
            p["tiendas"][tienda] = {
                "nombre": f["nombre"],
                # Con dos filas iguales en la misma tienda no se sabe cuál es cuál:
                # se muestra y no se toca.
                "disponible": None if dup else f["disponible"],
                "duplicado": dup,
            }
        for clave in [k for k, p in self.productos.items() if not p["tiendas"]]:
            del self.productos[clave]
        orden = {}
        for p in sorted(self.productos.values(), key=lambda p: p["orden"]):
            orden.setdefault(p["categoria"], len(orden))
        for p in self.productos.values():
            p["orden_categoria"] = orden.get(p["categoria"], 99)
        self.lecturas[tienda] = time.time()

    async def _leer(self, tienda):
        t = self.tienda(tienda)
        self.haciendo = f"Leyendo la carta de {t['nombre']}…"
        filas = await self.portal.leer_carta(t["store_id"])
        antes = {clave for clave, p in self.productos.items() if tienda in p["tiendas"]}
        faltan = antes - {clave_de(f["nombre"]) for f in filas}
        if faltan:
            # Que desaparezcan productos es raro: antes de creerlo, recargar y
            # leer de nuevo. Vale la segunda lectura.
            log.info("%s: faltan %d producto(s) respecto de la lectura anterior; vuelvo a leer",
                     t["nombre"], len(faltan))
            await self.portal.recargar()
            filas = await self.portal.leer_carta(t["store_id"])
        self._aplicar_lectura(tienda, filas)
        log.info("%s: %d productos (%d apagados)", t["nombre"], len(filas),
                 sum(1 for f in filas if f["disponible"] is False))
        return filas

    def _orden_tiendas(self, claves):
        """La tienda abierta primero: cambiar cuesta una recarga."""
        actual = self.portal.tienda["id"] if self.portal and self.portal.tienda else None
        return sorted(claves, key=lambda c: (self.tienda(c)["store_id"] != actual,
                                             [t["clave"] for t in self.tiendas].index(c)))

    async def _listar(self):
        self.haciendo = "Buscando las tiendas de tu cuenta…"
        try:
            tiendas = await self.portal.listar_tiendas()
        except SesionCaida:
            raise
        except Exception as e:
            self.error_listado = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
            self.pedir_listado = False
            raise
        # Si Rappi no mostró el prefijo de país, usar el de las tiendas ya guardadas.
        prefijos = {re.match(r"[A-Za-z]*", t["store_id"]).group(0) for t in self.tiendas}
        if len(prefijos) == 1 and (prefijo := prefijos.pop()):
            for t in tiendas:
                if t["store_id"].isdigit():
                    t["store_id"] = prefijo + t["store_id"]
        self.disponibles = tiendas
        self.error_listado = ""
        self.pedir_listado = False

    async def _leer_todo(self):
        self.pedir_lectura = False
        for clave in self._orden_tiendas([t["clave"] for t in self.tiendas]):
            if any(t.estado == "pendiente" for t in self.tareas):
                # Si llega un pedido en el medio, se atiende primero.
                self.pedir_lectura = True
                return
            await self._leer(clave)

    # ------------------------------------------------------------------
    #  Tareas
    # ------------------------------------------------------------------
    async def _procesar(self):
        pendientes = [t for t in self.tareas if t.estado == "pendiente"]
        tienda = self._orden_tiendas(sorted({t.tienda for t in pendientes}))[0]
        datos = self.tienda(tienda)
        self.haciendo = f"Abriendo {datos['nombre']}…"
        await self.portal.elegir_tienda(datos["store_id"])
        await self.portal.esperar_carta()
        lote = [t for t in pendientes if t.tienda == tienda]
        hechas = []
        for t in lote:
            if t.estado != "pendiente":
                continue
            p = self.productos.get(t.producto)
            dato = p and p["tiendas"].get(tienda)
            if not dato:
                self._terminar(t, "error", "Ya no está en la carta de esta tienda")
                continue
            t.estado, t.intentos = "corriendo", t.intentos + 1
            self.haciendo = f"{ACCIONES[t.accion]}: {dato['nombre']} en {datos['nombre']}"
            log.info("%s «%s» en %s", ACCIONES[t.accion], dato["nombre"], datos["nombre"])
            try:
                if t.accion == "prender":
                    await self.portal.prender(datos["store_id"], dato["nombre"])
                else:
                    await self.portal.apagar(datos["store_id"], dato["nombre"],
                                             por_hoy=t.accion == "apagar_hoy")
                t.estado = "verificando"
            except SesionCaida:
                t.estado = "pendiente"
                raise
            except Exception as e:
                log.warning("Falló %s «%s» en %s: %s", t.accion, dato["nombre"],
                            datos["nombre"], e)
                t.estado, t.mensaje = "verificando", str(e)
            hechas.append(t)
        if not hechas:
            return
        # Confirmar de verdad: recargar y releer la tienda entera.
        self.haciendo = f"Confirmando en {datos['nombre']}…"
        await self.portal.recargar()
        filas = await self._leer(tienda)
        estados = {}
        for f in filas:
            estados.setdefault(f["nombre"], []).append(f["disponible"])
        for t in hechas:
            if t.estado != "verificando":
                continue
            nombre = self.productos.get(t.producto, {}).get("tiendas", {}).get(tienda, {}).get("nombre")
            visto = estados.get(nombre, [])
            quiere = t.accion == "prender"
            if visto == [quiere]:
                self._terminar(t, "ok", "")
            elif t.intentos < 2:
                log.info("No quedó confirmado; reintento una vez (%s)", t.mensaje or "sin error")
                t.estado = "pendiente"
            else:
                self._terminar(t, "error", t.mensaje or "Rappi no guardó el cambio")

    def _terminar(self, t, estado, mensaje):
        t.estado, t.mensaje, t.terminada = estado, mensaje, time.time()

    # ------------------------------------------------------------------
    #  Navegador
    # ------------------------------------------------------------------
    async def _abrir_navegador(self):
        if self._abrir_pagina_externa:
            self.page = await self._abrir_pagina_externa()
        else:
            from playwright.async_api import async_playwright
            perfil = self.datos / "chrome-profile"
            copiar_perfil_viejo(perfil)
            if not self._playwright:
                self._playwright = await async_playwright().start()
            self._contexto = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(perfil), headless=False, channel="chrome",
                args=["--start-maximized", "--no-first-run",
                      "--disable-background-timer-throttling",
                      "--disable-backgrounding-occluded-windows",
                      "--disable-renderer-backgrounding"],
                ignore_default_args=["--enable-automation"], no_viewport=True)
            contexto = self._contexto
            contexto.on("close", lambda *_: self._contexto is contexto and setattr(self, "_contexto", None))
            self.page = (self._contexto.pages[0] if self._contexto.pages
                         else await self._contexto.new_page())
        self._vigilar(self.page)

    def _vigilar(self, page):
        self.portal = PortalRappi(page)
        page.on("close", lambda *_: page is self.page and self._se_cerro())

    async def _asegurar_navegador(self):
        if self.page is None or self.page.is_closed():
            primera = self.page is None
            if self._contexto:
                try:
                    self.page = await self._contexto.new_page()
                    self._vigilar(self.page)
                except Exception:
                    self._contexto = None
            if self.page is None or self.page.is_closed():
                await self._abrir_navegador()
            if not primera:
                # Pestaña nueva y en blanco: hay que volver al menú y releer.
                self.portal.tienda = None
                self.pedir_lectura = True
                if self.sesion in ("login", "verificacion", "otra"):
                    self.sesion = "ok"

    async def cerrar(self):
        self.cerrado = True   # la app se apaga: no es que la persona cerró Rappi
        try:
            if self._contexto:
                await self._contexto.close()
            if self._playwright:
                await self._playwright.stop()
        except Exception:
            pass

    # ------------------------------------------------------------------
    #  El ciclo
    # ------------------------------------------------------------------
    async def _esperar(self, segundos):
        self._despertar.clear()
        try:
            await asyncio.wait_for(self._despertar.wait(), segundos)
        except asyncio.TimeoutError:
            pass

    async def correr(self):
        while True:
            if self.cerrado:
                await self._esperar(30)
                continue
            try:
                await self._asegurar_navegador()
                if self.sesion in ("login", "verificacion", "otra"):
                    # Solo mirar: navegar acá le borraría el código de verificación.
                    pantalla = await self.portal.pantalla()
                    if pantalla == "menu" or (self.reintentar_sesion and pantalla not in
                                              ("login", "verificacion")):
                        log.info("Sesión de Rappi lista; sigo")
                        self.sesion, self.error, self.pedir_lectura = "ok", "", True
                        self.reintentar_sesion = False
                        self.portal.tienda = None
                    else:
                        self.reintentar_sesion = False
                        self.sesion = pantalla if pantalla in ("login", "verificacion") else self.sesion
                        if self._traer_rappi:
                            await self._mostrar_rappi()
                        if (self.sesion in ("login", "verificacion") and self._avisado
                                and time.time() - self._avisado > REPETIR_AVISO):
                            self._notificar_sesion()
                        await self._esperar(self.intervalo_sesion)
                        continue
                if any(t.estado == "pendiente" for t in self.tareas):
                    self.sesion = "ok"
                    await self._procesar()
                elif self.pedir_listado:
                    self.sesion = "ok"
                    await self._listar()
                elif self.pedir_lectura and self.tiendas:
                    self.sesion = "ok"
                    await self._leer_todo()
                else:
                    self.haciendo = ""
                    await self._esperar(30)
                    continue
                self.error = ""
            except SesionCaida as e:
                self.sesion = str(e)
                self.haciendo = ""
                for t in self.tareas:
                    if t.estado in ("corriendo", "verificando"):
                        t.estado = "pendiente"
                log.warning("Rappi pide %s", "iniciar sesión" if self.sesion == "login"
                            else "el código de verificación")
            except Exception as e:
                if self.page is not None and self.page.is_closed():
                    self._se_cerro()
                    self.haciendo = ""
                    continue
                log.exception("Error trabajando con Rappi")
                self.error = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
                self.haciendo = ""
                for t in self.tareas:
                    if t.estado in ("corriendo", "verificando"):
                        if t.intentos >= 2:
                            self._terminar(t, "error", self.error)
                        else:
                            t.estado = "pendiente"
                if self.portal:
                    self.portal.tienda = None
                await self._esperar(5)


def copiar_perfil_viejo(destino: Path):
    """La primera vez, traer la sesión de Rappi del Chrome de Todo-Selector
    para no tener que loguearse (y pasar el código) de nuevo."""
    import os
    origen = Path(os.environ.get("LOCALAPPDATA", "")) / "TodoSelector" / "chrome-profile"
    if destino.exists() or not origen.exists():
        return
    log.info("Copio la sesión de Chrome de Todo-Selector")
    ignorar = shutil.ignore_patterns("Cache", "Code Cache", "GPUCache", "ShaderCache",
                                     "GrShaderCache", "DawnCache", "Service Worker",
                                     "Singleton*", "lockfile", "*.log", "Crashpad")

    def copiar(src, dst):
        try:
            shutil.copy2(src, dst)
        except OSError:
            pass
    try:
        shutil.copytree(origen, destino, ignore=ignorar, copy_function=copiar,
                        dirs_exist_ok=True)
    except Exception as e:
        log.warning("No pude copiar el perfil viejo (%s); vas a tener que loguearte", e)
