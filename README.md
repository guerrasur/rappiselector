# Rappi Selector

Prende y apaga productos en varias tiendas de Rappi a la vez, con un solo botón.
Sirve para cualquier cuenta del Portal Aliados de Rappi: las tiendas se eligen en la app.

- **Instalar en una PC nueva:** bajar el zip del repo (botón verde **Code → Download ZIP**),
  descomprimirlo y abrir `Iniciar Rappi Selector.bat`. Si falta Python lo instala (con winget),
  instala las dependencias (`requirements.txt`, solo cuando cambian) y de ahí en más **se actualiza
  solo** en cada arranque (con `git pull` si la carpeta es un clon, o bajando el zip si no).
  Necesita Google Chrome instalado. `Iniciar Rappi Selector.bat reinstalar` fuerza reinstalar las dependencias.
- **Abrir:** doble clic en el acceso directo **Rappi Selector** del Escritorio (o `Iniciar Rappi Selector.bat` acá).
  Abre un Chrome para Rappi y la pantalla en `http://127.0.0.1:8010`.
  La primera vez que se abre, la app crea ese acceso directo con el icono `rappi.ico`. Se hace una
  sola vez: queda la marca `%LOCALAPPDATA%\RappiSelector\acceso-directo.ok`, así que si lo borrás
  no vuelve a aparecer. El mismo icono es el de la pestaña del navegador (`/favicon.ico`).
- **Elegir las tiendas:** la primera vez la app abre Chrome en Rappi; iniciás sesión y la pantalla
  muestra todas las tiendas de tu cuenta (las lee del panel «Elige una tienda»). Tildás las que querés
  manejar juntas, les ponés un nombre corto («Turbo», «Común») y Guardar. Se cambian cuando quieras
  con el botón **Tiendas**. Quedan en `%LOCALAPPDATA%\RappiSelector\config.json` (no van en el código).
- **Probar desde cero:** `Probar desde cero.bat` abre la app como la primera vez (sin tiendas), en el
  puerto 8011 y con sus datos en `%LOCALAPPDATA%\RappiSelector-prueba`, sin autoactualizar y sin tocar
  la instalación de siempre. Para repetir la prueba, borrar esa carpeta.
- **Log:** `%LOCALAPPDATA%\RappiSelector\rappi-selector.log`.
- **Pruebas:** `Probar.bat` (usa la réplica del portal; no toca Rappi).

## Cómo funciona

- Al abrir lee la carta de las tiendas elegidas y arma un solo menú. El mismo producto se
  reconoce aunque cambien mayúsculas, tildes, guiones o espacios («Coca-Cola» = «coca cola»).
  Un nombre distinto de verdad queda como productos separados, cada uno marcado «no está en …».
- Un botón crea una tarea por tienda. La cola hace primero la tienda que ya está abierta,
  recarga, relee y recién ahí da el cambio por hecho. Si no quedó, reintenta una vez.
- Si se pide apagar y enseguida prender el mismo producto, gana lo último.
- Si Rappi pide login o el código de verificación, la app espera sin tocar la pestaña y
  sigue sola cuando ve el menú.
- Un producto repetido dentro de una misma tienda se muestra y no se toca.

## Archivos

- `app/portal.py`: todo lo que toca la página de Rappi (selectores confirmados 2026-12-09).
- `app/servicio.py`: menú unificado, cola y ciclo de trabajo.
- `app/web.py`: API. `static/index.html`: la pantalla.
- `rappi.ico` / `rappi.png`: icono del acceso directo y de la pestaña.
- `actualizar.ps1`: autoactualización y acceso directo del escritorio (este, una sola vez).
- `Iniciar Rappi Selector.bat`: lanzador (actualiza, instala Python y dependencias, arranca).
