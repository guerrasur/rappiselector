# Rappi Selector

Prende y apaga productos en las dos tiendas de Rappi (Turbo y Común) con un solo botón.

- **Abrir:** doble clic en el acceso directo **Rappi Selector** del Escritorio (o `Iniciar Rappi Selector.bat` acá).
  Abre un Chrome para Rappi y la pantalla en `http://127.0.0.1:8010`.
  La primera vez que se abre, la app crea ese acceso directo con el icono `rappi.ico`. Se hace una
  sola vez: queda la marca `%LOCALAPPDATA%\RappiSelector\acceso-directo.ok`, así que si lo borrás
  no vuelve a aparecer. El mismo icono es el de la pestaña del navegador (`/favicon.ico`).
- **Tiendas:** `%LOCALAPPDATA%\RappiSelector\config.json` (no van en el código).
- **Log:** `%LOCALAPPDATA%\RappiSelector\rappi-selector.log`.
- **Pruebas:** `Probar.bat` (usa la réplica del portal; no toca Rappi).

## Cómo funciona

- Al abrir lee la carta de las dos tiendas y arma un solo menú. El mismo producto se
  reconoce aunque cambien mayúsculas, tildes, guiones o espacios («Coca-Cola» = «coca cola»).
  Un nombre distinto de verdad queda como dos productos, cada uno marcado «no está en …».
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
- `crear_acceso.ps1`: crea el acceso directo del escritorio (una sola vez).
