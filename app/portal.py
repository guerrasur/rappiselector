"""Portal Aliados de Rappi (restaurantes.rappi.com), diseño de diciembre 2026.

Todo lo que toca la página vive acá. Selectores confirmados contra el portal
real (captura del 2026-12-09, Turbo y Común):

- Tienda: la cuenta tiene UNA tienda abierta a la vez. Se cambia desde el
  panel «Elige una tienda» (role=dialog) que abre
  button[data-component="store-filter-trigger"]. Su aria-label dice qué
  tienda está abierta. Cada tienda del panel es
  label[data-component="store-filter-store"] con «ID <número>».
- Carta: categorías plegables (button[aria-expanded] con span.font-body-medium).
  Cada producto es una fila con p.font-body-medium (nombre), un switch
  [data-component="menu-item-availability-switch"] button[role=switch]
  (aria-checked = prendido) y el lápiz button[aria-label="Editar"]. El
  encabezado de la categoría tiene su propio switch «Activa»: no se toca.
- Apagar: switch → popover (aria-controls) con radios value=today /
  indefinitely → diálogo «¿Desactivar producto?» → «Sí, desactivar».
- Prender: el switch solo, sin diálogo.
"""
import json
import logging
import re
import time
from urllib.parse import urlsplit

log = logging.getLogger("portal")


class SesionCaida(Exception):
    """Rappi pide login o el código de verificación: no se puede operar."""


class ErrorPortal(Exception):
    """Algo de la página no está como se esperaba. El mensaje va a la pantalla."""


SEL_SWITCH = '[data-component="menu-item-availability-switch"] button[role="switch"]'
SEL_TITULO_CATEGORIA = ('button[aria-expanded]:not([role="switch"]):not([aria-haspopup])'
                        ':has(> div > span.font-body-medium)')
SEL_DISPARADOR = '[data-component="store-filter-trigger"]'
SEL_PANEL = ('[role="dialog"]:has([data-component="store-filter-panel-body"]), '
             '[role="dialog"]:has(label[data-component="store-filter-store"]), '
             '[role="dialog"]:has(section[data-component="store-filter-brand"]), '
             '[role="dialog"][data-component^="store-filter"]')
SEL_FILA_TIENDA = 'label[data-component="store-filter-store"]'
SEL_DESPLEGAR_MARCA = ('section[data-component="store-filter-brand"] '
                       'button[aria-expanded="false"][aria-label^="Desplegar "]')
SEL_CRUZ = ('button[aria-label="Cerrar" i], button[aria-label="Close" i], '
            'button[aria-label="Cerrar modal" i], button[aria-label="Cerrar diálogo" i]')

TEXTO_POR_HOY = "Sólo por hoy"
TEXTO_INDEFINIDO = "No disponible indefinidamente"
TEXTOS_VERIFICACION = (
    "verificación en dos pasos", "verificación de dos pasos", "código de verificación",
    "ingresá el código", "ingresa el código", "te enviamos un código", "probar otro método",
)

# Lee la carta entera en una pasada. Cada producto: nombre, categoría,
# aria-checked y el índice de SU switch entre todos los switches de la
# página (los de categoría incluidos), para poder clickear exactamente ese.
JS_LEER_CARTA = r"""(SWITCH) => {
  const esNombre = p => !p.closest('[data-component="menu-product-description"], [data-component="menu-product-tags"]');
  const switches = [...document.querySelectorAll(SWITCH)];
  const titulos = [...document.querySelectorAll('[data-component="menu-category"]')];
  const categoriaDe = (el) => {
    const cont = el.closest('[data-component="menu-category"]');
    const leer = c => {
      const s = c && c.querySelector('button[aria-expanded] span.font-body-medium');
      return s ? s.textContent.trim() : '';
    };
    if (cont && leer(cont)) return leer(cont);
    let mejor = '';
    for (const c of titulos)
      if (c.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) mejor = leer(c) || mejor;
    return mejor;
  };
  const filas = [];
  switches.forEach((sw, indice) => {
    // Subir hasta la fila: el primer ancestro con un solo switch, el lápiz
    // Editar y un nombre (el nombre está en un bloque hermano del switch).
    let fila = sw.parentElement;
    while (fila && fila !== document.body) {
      if (fila.querySelectorAll(SWITCH).length > 1) { fila = null; break; }
      if (fila.querySelector('button[aria-label="Editar"]') &&
          [...fila.querySelectorAll('p.font-body-medium')].some(esNombre)) break;
      fila = fila.parentElement;
    }
    if (!fila || fila === document.body) return;   // switch de categoría
    const nombres = [...fila.querySelectorAll('p.font-body-medium')].filter(esNombre);
    if (nombres.length !== 1) return;
    const nombre = nombres[0].textContent.replace(/\s+/g, ' ').trim();
    if (!nombre) return;
    const aria = sw.getAttribute('aria-checked');
    filas.push({nombre, categoria: categoriaDe(fila), indice,
                disponible: aria === 'true' ? true : aria === 'false' ? false : null});
  });
  return filas;
}"""


def limpio(texto):
    return " ".join((texto or "").split())


# Todas las tiendas del panel «Elige una tienda»: nombre, «ID N» y marca.
JS_LEER_TIENDAS = r"""(FILA) => [...document.querySelectorAll(FILA)].map(fila => {
  const casilla = fila.querySelector('button[role="checkbox"]');
  const texto = (fila.innerText || '').replace(/\s+/g, ' ');
  const id = (texto.match(/(?:^|[^0-9])ID\s*(\d+)(?![0-9])/) || [])[1] || '';
  const marca = fila.closest('section[data-component="store-filter-brand"]');
  const tituloMarca = marca && marca.querySelector('button span');
  return {
    id,
    nombre: ((casilla && casilla.getAttribute('aria-label')) || '').replace(/^Elegir\s+/, '').trim(),
    marca: tituloMarca ? tituloMarca.textContent.trim() : '',
  };
})"""


class PortalRappi:
    URL_MENU = "https://restaurantes.rappi.com/menu?storeIds={}"
    URL_MENU_SOLO = "https://restaurantes.rappi.com/menu"

    def __init__(self, page):
        self.page = page
        # La tienda que esta pestaña tiene verificada: {'id', 'nombre', 'huella'}.
        # La huella es el aria-label del selector de tienda en ese momento.
        self.tienda = None

    # ------------------------------------------------------------------
    #  Qué pantalla hay (solo mira: no navega ni clickea)
    # ------------------------------------------------------------------
    async def pantalla(self) -> str:
        """'menu', 'login', 'verificacion', 'cargando' u 'otra'."""
        try:
            url = urlsplit(self.page.url)
            if await self.page.locator('input[type="password"]').count():
                return "login"
            if url.path.startswith("/login") or "auth0" in (url.hostname or ""):
                return "login"
            texto = (await self.page.evaluate(
                "() => (document.body && document.body.innerText || '').slice(0, 4000)")).lower()
            if any(t in texto for t in TEXTOS_VERIFICACION):
                return "verificacion"
            if url.hostname == "restaurantes.rappi.com" and url.path.rstrip("/") == "/menu":
                if (await self.page.locator(SEL_DISPARADOR).count()
                        and await self.page.locator(SEL_TITULO_CATEGORIA).count()):
                    return "menu"
                return "cargando"
            return "otra"
        except Exception:
            return "cargando"

    async def _exigir_sesion(self):
        p = await self.pantalla()
        if p in ("login", "verificacion"):
            raise SesionCaida(p)

    # ------------------------------------------------------------------
    #  Ir al menú
    # ------------------------------------------------------------------
    async def ir_al_menu(self, store_id):
        await self.page.goto(self.URL_MENU.format(store_id), wait_until="domcontentloaded")
        await self._esperar_menu()

    async def recargar(self):
        await self.page.reload(wait_until="domcontentloaded")
        await self._esperar_menu()

    async def _esperar_menu(self, timeout=30):
        limite = time.monotonic() + timeout
        while True:
            p = await self.pantalla()
            if p == "menu":
                await self.cerrar_avisos()
                # Con pantalla ancha Rappi abre solo el panel de tiendas al
                # entrar, y tapa la carta: cerrarlo (elegir_tienda lo reabre).
                await self._cerrar_panel()
                return
            if p in ("login", "verificacion"):
                raise SesionCaida(p)
            if time.monotonic() >= limite:
                raise ErrorPortal(f"El menú de Rappi no cargó (pantalla: {p}, {self.page.url})")
            await self.page.wait_for_timeout(300)

    # ------------------------------------------------------------------
    #  Avisos que tapan la pantalla (el que se cierra con la cruz)
    # ------------------------------------------------------------------
    async def _dialogos_en_pantalla(self, selector):
        return await self.page.locator(selector).evaluate_all("""els => els.flatMap((el, i) => {
            const r = el.getBoundingClientRect(), s = getComputedStyle(el);
            return s.display !== 'none' && s.visibility !== 'hidden' &&
                   r.width > 1 && r.height > 1 ? [i] : []; })""")

    async def cerrar_avisos(self):
        """Cierra diálogos que no son nuestros: el panel de tiendas y los del
        apagado no se tocan. Con una cruz explícita se usa la cruz; si no, Escape."""
        for _ in range(3):
            dialogos = self.page.locator('[role="dialog"], [role="alertdialog"]')
            ajenos = []
            for i in await self._dialogos_en_pantalla('[role="dialog"], [role="alertdialog"]'):
                d = dialogos.nth(i)
                propio = await d.evaluate("""e => !!(e.matches('[data-component^="store-filter"]')
                    || e.querySelector('[data-component^="store-filter"], [role="radiogroup"]')
                    || /Elige una tienda|¿Desactivar producto\\?/i.test(e.innerText || ''))""")
                if not propio:
                    ajenos.append(d)
            if not ajenos:
                return
            d = ajenos[0]
            texto = limpio(await d.inner_text())[:80]
            cruz = d.locator(SEL_CRUZ)
            if await cruz.count() == 1:
                log.info("Cierro un aviso de Rappi con la cruz: %s", texto)
                await cruz.click(timeout=3000)
            else:
                log.info("Cierro un aviso de Rappi con Escape: %s", texto)
                await self.page.keyboard.press("Escape")
            await self.page.wait_for_timeout(500)
        log.warning("Quedó un aviso de Rappi abierto que no pude cerrar")

    # ------------------------------------------------------------------
    #  Tienda abierta
    # ------------------------------------------------------------------
    async def huella(self):
        """aria-label del selector de tienda, o None si no se puede leer con certeza.
        No exige que esté en pantalla (al desplegar la carta queda arriba), pero
        sí renderizado, y si hay varios todos tienen que decir lo mismo."""
        botones = self.page.locator(SEL_DISPARADOR)
        indices = await botones.evaluate_all("""els => els.flatMap((el, i) => {
            const r = el.getBoundingClientRect(), s = getComputedStyle(el);
            return s.display !== 'none' && s.visibility !== 'hidden' &&
                   r.width > 1 && r.height > 1 ? [i] : []; })""")
        etiquetas = {limpio(await botones.nth(i).get_attribute("aria-label")) for i in indices}
        if len(etiquetas) != 1:
            return None
        return etiquetas.pop() or None

    async def _boton_tienda(self, timeout=15):
        limite = time.monotonic() + timeout
        while True:
            botones = self.page.locator(SEL_DISPARADOR)
            indices = await botones.evaluate_all("""els => els.flatMap((el, i) => {
                const r = el.getBoundingClientRect(), s = getComputedStyle(el);
                return s.display !== 'none' && s.visibility !== 'hidden' &&
                       r.width > 1 && r.height > 1 ? [i] : []; })""")
            if indices:
                return botones.nth(indices[0])
            if time.monotonic() >= limite:
                raise ErrorPortal("No aparece el selector de tiendas de Rappi")
            await self.page.wait_for_timeout(200)

    async def exigir_tienda(self, store_id):
        """Antes de cada clic que cambia algo: la pestaña sigue en esta tienda."""
        if (not self.tienda or self.tienda["id"] != store_id
                or await self.huella() != self.tienda["huella"]):
            raise ErrorPortal("Rappi cambió de tienda en el medio; no toqué el producto")

    async def _panel(self):
        paneles = self.page.locator(SEL_PANEL)
        indices = await self._dialogos_en_pantalla(SEL_PANEL)
        if len(indices) > 1:
            indices = await paneles.evaluate_all(
                """(els, idx) => idx.filter(i => !idx.some(j => j !== i && els[i].contains(els[j])))""",
                indices)
        if len(indices) > 1:
            raise ErrorPortal("Hay más de un panel de tiendas abierto en Rappi")
        return paneles.nth(indices[0]) if indices else None

    async def _esperar_panel(self, abierto, timeout=10):
        limite = time.monotonic() + timeout
        while True:
            panel = await self._panel()
            if (panel is not None) == abierto:
                return panel
            if time.monotonic() >= limite:
                raise ErrorPortal("El panel de tiendas de Rappi no se " +
                                  ("abrió" if abierto else "cerró"))
            await self.page.wait_for_timeout(100)

    async def _clic(self, objetivo):
        """Clic; si un aviso lo tapa, cerrarlo y probar una vez más."""
        try:
            await objetivo.click(timeout=5000)
        except Exception:
            await self.cerrar_avisos()
            await objetivo.click(timeout=5000)

    async def _abrir_panel(self):
        panel = await self._panel()
        if panel is None:
            await self._clic(await self._boton_tienda())
            panel = await self._esperar_panel(True)
        # Las tiendas de una marca plegada no están en el DOM.
        plegadas = panel.locator(SEL_DESPLEGAR_MARCA)
        for _ in range(30):
            antes = await plegadas.count()
            if not antes:
                return panel
            await self._clic(plegadas.first)
            limite = time.monotonic() + 5
            while await plegadas.count() >= antes:
                if time.monotonic() >= limite:
                    raise ErrorPortal("No se desplegó una marca del panel de tiendas")
                await self.page.wait_for_timeout(100)
        raise ErrorPortal("El panel de tiendas tiene demasiadas marcas")

    async def _cerrar_panel(self):
        if await self._panel() is None:
            return
        await self.page.keyboard.press("Escape")
        try:
            await self._esperar_panel(False, timeout=3)
            return
        except ErrorPortal:
            pass
        overlay = self.page.locator('[data-slot="drawer-overlay"][data-state="open"]')
        if await overlay.count() == 1:
            await overlay.click(position={"x": 5, "y": 5}, timeout=2000)
        await self._esperar_panel(False, timeout=5)

    @staticmethod
    def _numero(store_id):
        m = re.fullmatch(r"(?:[A-Za-z]{2})?(\d+)", str(store_id).strip())
        if not m:
            raise ErrorPortal(f"El ID de tienda «{store_id}» no tiene un formato válido")
        return m.group(1)

    async def _fila_tienda(self, panel, numero):
        filas = panel.locator(SEL_FILA_TIENDA).filter(
            has_text=re.compile(r"(?<!\d)ID\s*" + re.escape(numero) + r"(?!\d)"))
        n = await filas.count()
        if n != 1:
            raise ErrorPortal(f"La tienda ID {numero} aparece {n} veces en el panel de Rappi")
        casilla = filas.first.locator('button[role="checkbox"]')
        if await casilla.count() != 1:
            raise ErrorPortal("La fila de la tienda no tiene una única casilla")
        nombre = limpio(re.sub(r"^Elegir\s+", "", await casilla.get_attribute("aria-label") or ""))
        return casilla, nombre

    async def elegir_tienda(self, store_id):
        """Deja la pestaña en la tienda pedida y verificada. Si ya estaba, no hace nada."""
        await self._exigir_sesion()
        if (self.tienda and self.tienda["id"] == store_id
                and await self.pantalla() == "menu" and await self.huella() == self.tienda["huella"]):
            return self.tienda["nombre"]
        self.tienda = None
        if await self.pantalla() != "menu":
            await self.ir_al_menu(store_id)
        numero = self._numero(store_id)
        try:
            await self.cerrar_avisos()
            panel = await self._abrir_panel()
            casilla, nombre = await self._fila_tienda(panel, numero)
            if await casilla.get_attribute("aria-checked") == "true":
                await self._cerrar_panel()
            else:
                antes = await self.huella()
                log.info("Cambio la tienda abierta en Rappi a %s", nombre)
                await self._clic(casilla)
                limite = time.monotonic() + 15
                while (await self._panel() is not None
                       and await casilla.get_attribute("aria-checked") != "true"):
                    if time.monotonic() >= limite:
                        raise ErrorPortal("Rappi no marcó la tienda elegida")
                    await self.page.wait_for_timeout(100)
                await self._cerrar_panel()
                limite = time.monotonic() + 15
                while await self.huella() in (antes, None):
                    if time.monotonic() >= limite:
                        raise ErrorPortal("El selector de Rappi no cambió de tienda")
                    await self.page.wait_for_timeout(200)
                # Recargar para no leer filas de la tienda anterior, y confirmar
                # en el panel que la única marcada es la pedida.
                await self.recargar()
                panel = await self._abrir_panel()
                casilla, nombre = await self._fila_tienda(panel, numero)
                marcadas = await panel.locator('button[role="checkbox"][aria-checked="true"]').count()
                marcada = await casilla.get_attribute("aria-checked") == "true"
                await self._cerrar_panel()
                if not marcada or marcadas != 1:
                    raise ErrorPortal("Rappi no confirmó la tienda elegida")
            huella = await self.huella()
            if not huella:
                raise ErrorPortal("No pude leer qué tienda quedó abierta")
            self.tienda = {"id": store_id, "nombre": nombre, "huella": huella}
            log.info("Tienda verificada: %s", nombre)
            return nombre
        except Exception:
            self.tienda = None
            try:
                await self._cerrar_panel()
            except Exception:
                pass
            raise

    async def listar_tiendas(self):
        """Todas las tiendas de la cuenta, leídas del panel «Elige una tienda».
        Devuelve [{store_id, nombre, marca}]. No cambia la tienda abierta."""
        await self._exigir_sesion()
        if await self.pantalla() != "menu":
            await self.page.goto(self.URL_MENU_SOLO, wait_until="domcontentloaded")
            await self._esperar_menu()
        await self.cerrar_avisos()
        await self._abrir_panel()   # despliega las marcas plegadas
        try:
            filas = await self.page.evaluate(JS_LEER_TIENDAS, SEL_FILA_TIENDA)
        finally:
            await self._cerrar_panel()
        # El prefijo de país (AR, CO, MX...) sale de la URL si Rappi lo usa.
        m = re.search(r"storeIds=([A-Za-z]{2})\d", self.page.url)
        prefijo = m.group(1).upper() if m else ""
        vistas, tiendas = set(), []
        for f in filas:
            if not f["id"] or f["id"] in vistas:
                continue
            vistas.add(f["id"])
            tiendas.append({"store_id": prefijo + f["id"], "nombre": limpio(f["nombre"]) or f"Tienda {f['id']}",
                            "marca": limpio(f["marca"])})
        if not tiendas:
            raise ErrorPortal("El panel de tiendas de Rappi no mostró ninguna tienda")
        log.info("Tiendas de la cuenta: %d", len(tiendas))
        return tiendas

    # ------------------------------------------------------------------
    #  Carta
    # ------------------------------------------------------------------
    async def desplegar_categorias(self):
        cerradas = self.page.locator(SEL_TITULO_CATEGORIA + '[aria-expanded="false"]')
        for _ in range(100):
            antes = await cerradas.count()
            if not antes:
                return
            await self._cerrar_panel()   # por si Rappi lo abrió solo, tarde
            await self._clic(cerradas.first)
            await self.page.wait_for_function(
                "({sel, antes}) => document.querySelectorAll(sel).length < antes",
                arg={"sel": SEL_TITULO_CATEGORIA + '[aria-expanded="false"]', "antes": antes},
                timeout=5000)
        raise ErrorPortal("No se pudieron desplegar todas las categorías")

    async def _filas(self):
        return await self.page.evaluate(JS_LEER_CARTA, SEL_SWITCH)

    async def _titulos_categorias(self):
        return await self.page.evaluate("""() =>
            [...document.querySelectorAll('[data-component="menu-category"]')].map(c => {
              const s = c.querySelector('button[aria-expanded] span.font-body-medium');
              return s ? s.textContent.trim() : '';
            }).filter(Boolean)""")

    async def _recorrer_carta(self):
        """Pasa por cada categoría, por si Rappi solo dibuja lo que se ve."""
        await self.page.evaluate("""() => {
            for (const c of document.querySelectorAll('[data-component="menu-category"]'))
              c.scrollIntoView({block: 'end'});
            window.scrollTo(0, 0);
        }""")

    async def esperar_carta(self, timeout=30):
        """Despliega todo y espera a que la carta esté COMPLETA: cada categoría
        con sus productos y la misma lectura varias veces seguidas. Rappi dibuja
        las filas de a poco; leer antes deja productos afuera (pasaba con
        Bebidas). Si no se completa, error: una lectura parcial haría creer
        que faltan productos."""
        limite = time.monotonic() + timeout
        inicio = time.monotonic()
        anterior, iguales = None, 0
        while True:
            await self.desplegar_categorias()
            await self._recorrer_carta()
            filas = await self._filas()
            titulos = await self._titulos_categorias()
            con_productos = {f["categoria"] for f in filas}
            vacias = [t for t in titulos if t not in con_productos]
            firma = tuple((f["nombre"], f["disponible"]) for f in filas)
            iguales = iguales + 1 if firma == anterior else 0
            anterior = firma
            if filas and iguales >= 3 and (not vacias or time.monotonic() - inicio > 8):
                if vacias:
                    log.info("Categorías sin productos en Rappi: %s", ", ".join(vacias))
                return filas
            if time.monotonic() >= limite:
                if not filas:
                    raise ErrorPortal("La carta de Rappi no mostró ningún producto")
                raise ErrorPortal("La carta de Rappi no terminó de cargar"
                                  + (f" (sin productos: {', '.join(vacias)})" if vacias else ""))
            await self.page.wait_for_timeout(400)

    async def leer_carta(self, store_id):
        """Lista de {nombre, categoria, disponible} de la tienda pedida."""
        await self.elegir_tienda(store_id)
        filas = await self.esperar_carta()
        await self.exigir_tienda(store_id)
        return [{"nombre": f["nombre"], "categoria": f["categoria"],
                 "disponible": f["disponible"]} for f in filas]

    async def _switch_de(self, nombre, esperar=True):
        """El switch del producto con ese nombre exacto. Error si hay 0 o más de 1."""
        filas = [f for f in await self._filas() if f["nombre"] == nombre]
        if not filas and esperar:
            # Puede que Rappi todavía no lo haya dibujado.
            filas = [f for f in await self.esperar_carta() if f["nombre"] == nombre]
        if not filas:
            raise ErrorPortal(f"No encontré «{nombre}» en la carta")
        if len(filas) > 1:
            raise ErrorPortal(f"Hay {len(filas)} productos llamados «{nombre}»; no toco ninguno")
        return self.page.locator(SEL_SWITCH).nth(filas[0]["indice"]), filas[0]["disponible"]

    async def _esperar_estado(self, nombre, disponible, timeout=12):
        limite = time.monotonic() + timeout
        while time.monotonic() < limite:
            try:
                _, estado = await self._switch_de(nombre, esperar=False)
                if estado == disponible:
                    break
            except ErrorPortal:
                pass
            await self.page.wait_for_timeout(250)
        else:
            log.warning("El switch de «%s» no mostró el cambio a tiempo", nombre)
        try:
            await self.page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass

    async def cerrar_dialogos_propios(self):
        """Escape a lo que haya quedado abierto de un apagado a medias."""
        for _ in range(2):
            if not await self._dialogos_en_pantalla('[role="dialog"]'):
                return
            await self.page.keyboard.press("Escape")
            await self.page.wait_for_timeout(400)

    async def apagar(self, store_id, nombre, por_hoy):
        """Hace el clic. Devuelve 'hecho' o 'ya estaba'. La confirmación real
        es la relectura después de recargar (la hace el servicio)."""
        await self.exigir_tienda(store_id)
        await self.cerrar_dialogos_propios()
        switch, disponible = await self._switch_de(nombre)
        if disponible is False:
            return "ya estaba"
        await switch.click(timeout=5000)
        controles = await switch.get_attribute("aria-controls")
        if not controles:
            raise ErrorPortal("El switch no abrió su diálogo de disponibilidad")
        dialogo = self.page.locator('[role="dialog"][id=' + json.dumps(controles) + ']')
        try:
            await dialogo.wait_for(state="visible", timeout=15000)
            valor = "today" if por_hoy else "indefinitely"
            texto = TEXTO_POR_HOY if por_hoy else TEXTO_INDEFINIDO
            radio = dialogo.locator(f'button[role="radio"][value="{valor}"]')
            if await radio.count() != 1:
                raise ErrorPortal(f"El diálogo no ofrece la opción «{texto}»")
            fila = radio.locator('xpath=ancestor::div[.//label and count(.//button[@role="radio"])=1][1]')
            etiquetas = [t.strip() for t in await fila.locator("label").all_text_contents()]
            if etiquetas != [texto]:
                raise ErrorPortal(f"La opción «{valor}» dice {etiquetas}, no «{texto}»")
            await self.exigir_tienda(store_id)
            await radio.click(timeout=5000)
            confirmar = self.page.get_by_role("dialog", name="¿Desactivar producto?", exact=True)
            await confirmar.wait_for(state="visible", timeout=15000)
            boton = confirmar.get_by_role("button", name="Sí, desactivar", exact=True)
            if await boton.count() != 1:
                raise ErrorPortal("No hay un único botón «Sí, desactivar»")
            await self.exigir_tienda(store_id)
            await boton.click(timeout=5000)
            await confirmar.wait_for(state="hidden", timeout=15000)
        except Exception:
            await self.cerrar_dialogos_propios()
            raise
        await self._esperar_estado(nombre, False)
        return "hecho"

    async def prender(self, store_id, nombre):
        await self.exigir_tienda(store_id)
        await self.cerrar_dialogos_propios()
        switch, disponible = await self._switch_de(nombre)
        if disponible is True:
            return "ya estaba"
        await switch.click(timeout=5000)
        await self._esperar_estado(nombre, True)
        return "hecho"
