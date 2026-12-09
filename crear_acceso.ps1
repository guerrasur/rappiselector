# Deja "Rappi Selector" en el escritorio, con el icono rappi.ico.
#
# Se hace UNA sola vez y queda la marca en la carpeta de datos: si el usuario
# lo borra a proposito, no se lo volvemos a poner en cada arranque. La marca
# vive fuera del repo para que sobreviva a bajar el zip de nuevo.
#
# Nada de esto puede impedir que la app arranque: si algo falla, se avisa y
# se sigue.

$ErrorActionPreference = 'Stop'
try {
    $carpeta  = $PSScriptRoot
    $datos    = Join-Path $env:LOCALAPPDATA 'RappiSelector'
    $marca    = Join-Path $datos 'acceso-directo.ok'
    if (Test-Path -LiteralPath $marca) { exit 0 }

    $lanzador = Join-Path $carpeta 'Iniciar Rappi Selector.bat'
    if (-not (Test-Path -LiteralPath $lanzador)) { exit 0 }

    $escritorio = [Environment]::GetFolderPath('Desktop')
    if (-not $escritorio -or -not (Test-Path -LiteralPath $escritorio)) { exit 0 }

    if (-not (Test-Path -LiteralPath $datos)) {
        New-Item -ItemType Directory -Path $datos -Force | Out-Null
    }

    $destino = Join-Path $escritorio 'Rappi Selector.lnk'
    if (Test-Path -LiteralPath $destino) {
        # Ya estaba (lo hizo el usuario a mano).
        Set-Content -LiteralPath $marca -Value 'ya existia' -Encoding ASCII
        exit 0
    }

    $shell  = New-Object -ComObject WScript.Shell
    $acceso = $shell.CreateShortcut($destino)
    $acceso.TargetPath       = $lanzador
    $acceso.WorkingDirectory = $carpeta
    $acceso.Description      = 'Rappi Selector: prender y apagar productos en Rappi'
    $icono = Join-Path $carpeta 'rappi.ico'
    if (Test-Path -LiteralPath $icono) { $acceso.IconLocation = "$icono,0" }
    $acceso.Save()

    Set-Content -LiteralPath $marca -Value (Get-Date -Format s) -Encoding ASCII
    Write-Host 'Te deje un acceso directo "Rappi Selector" en el escritorio.'
}
catch {
    Write-Host "No pude crear el acceso directo: $($_.Exception.Message)"
}
exit 0
