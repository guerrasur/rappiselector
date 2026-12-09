# Autoactualizacion de Rappi Selector. La llama "Iniciar Rappi Selector.bat"
# en cada arranque. Al final deja el acceso directo del escritorio (una vez).
#
# Si la carpeta es un clon de git, usa "git pull". Si no lo es (o sea: bajaste
# el zip y listo), baja el zip del repo y copia los archivos que cambiaron.
# En cualquier caso, si no hay internet sigue de largo sin romper nada.
#
# El unico archivo que no se puede pisar es el lanzador .bat, porque esta
# corriendo mientras esto se ejecuta: se deja como "<lanzador>.nuevo" y el
# propio .bat lo aplica antes de salir.

param(
    [string]$Carpeta = $PSScriptRoot,
    [string]$Repo    = 'guerrasur/rappiselector',
    [string]$Rama    = 'main'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference    = 'SilentlyContinue'   # Invoke-WebRequest es mucho mas rapido sin la barra

$LANZADOR = 'Iniciar Rappi Selector.bat'


function Iguales($a, $b) {
    if (-not (Test-Path -LiteralPath $b)) { return $false }
    return (Get-FileHash -LiteralPath $a).Hash -eq (Get-FileHash -LiteralPath $b).Hash
}


function Copiar-Sobre {
    # Copia solo lo que cambio. No borra nada que no venga en el zip, asi que
    # archivos locales (notas, .venv) quedan intactos.
    param($Origen, $Destino)

    $cambios = 0
    foreach ($f in Get-ChildItem -LiteralPath $Origen -Recurse -File) {
        $rel    = $f.FullName.Substring($Origen.Length).TrimStart('\')
        $actual = Join-Path $Destino $rel
        if (Iguales $f.FullName $actual) { continue }

        if ($rel -ieq $LANZADOR) {
            Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $Destino "$LANZADOR.nuevo") -Force
        } else {
            $dir = Split-Path -Parent $actual
            if (-not (Test-Path -LiteralPath $dir)) {
                New-Item -ItemType Directory -Path $dir -Force | Out-Null
            }
            Copy-Item -LiteralPath $f.FullName -Destination $actual -Force
        }
        Write-Host "  actualizado: $rel"
        $cambios++
    }
    return $cambios
}


function Actualizar-ConGit {
    # git manda avisos por stderr que no son errores: no cortar por eso.
    $ErrorActionPreference = 'Continue'
    & git -C $Carpeta pull --ff-only 2>&1 | ForEach-Object { Write-Host "  $_" }
    return ($LASTEXITCODE -eq 0)
}


function Actualizar-ConZip {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

    $url  = "https://github.com/$Repo/archive/refs/heads/$Rama.zip"
    $tmp  = Join-Path $env:TEMP ('rappiselector-' + [guid]::NewGuid().ToString('N'))
    $zip  = "$tmp.zip"

    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    try {
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -TimeoutSec 30
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force

        # GitHub empaqueta todo adentro de una carpeta tipo "rappiselector-main"
        $raiz = Get-ChildItem -LiteralPath $tmp -Directory | Select-Object -First 1
        if (-not $raiz) { throw 'el zip vino vacio' }

        return (Copiar-Sobre $raiz.FullName $Carpeta)
    } finally {
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}


function Crear-AccesoDirecto {
    # Deja "Rappi Selector" en el escritorio, con el icono rappi.ico.
    #
    # Se hace UNA sola vez y queda la marca en la carpeta de datos: si el
    # usuario lo borra a proposito, no se lo volvemos a poner en cada
    # arranque. La marca vive fuera del repo para que sobreviva a las
    # actualizaciones y a bajar el zip de nuevo.

    $datos = Join-Path $env:LOCALAPPDATA 'RappiSelector'
    $marca = Join-Path $datos 'acceso-directo.ok'
    if (Test-Path -LiteralPath $marca) { return }

    $lanzador = Join-Path $Carpeta $LANZADOR
    if (-not (Test-Path -LiteralPath $lanzador)) { return }

    $escritorio = [Environment]::GetFolderPath('Desktop')
    if (-not $escritorio -or -not (Test-Path -LiteralPath $escritorio)) { return }

    if (-not (Test-Path -LiteralPath $datos)) {
        New-Item -ItemType Directory -Path $datos -Force | Out-Null
    }

    $destino = Join-Path $escritorio 'Rappi Selector.lnk'
    if (Test-Path -LiteralPath $destino) {
        # Ya estaba (lo hizo el usuario a mano, o una version anterior).
        Set-Content -LiteralPath $marca -Value 'ya existia' -Encoding ASCII
        return
    }

    $shell  = New-Object -ComObject WScript.Shell
    $acceso = $shell.CreateShortcut($destino)
    $acceso.TargetPath       = $lanzador
    $acceso.WorkingDirectory = $Carpeta
    $acceso.Description      = 'Rappi Selector: prender y apagar productos en Rappi'

    $icono = Join-Path $Carpeta 'rappi.ico'
    if (Test-Path -LiteralPath $icono) { $acceso.IconLocation = "$icono,0" }

    $acceso.Save()
    Set-Content -LiteralPath $marca -Value (Get-Date -Format s) -Encoding ASCII

    Write-Host '  te deje un acceso directo "Rappi Selector" en el escritorio.'
}


function Leer-Version($Carpeta) {
    $archivo = Join-Path $Carpeta 'VERSION'
    if (-not (Test-Path -LiteralPath $archivo)) { return $null }
    return (Get-Content -LiteralPath $archivo -Raw).Trim()
}


$esClon = Test-Path -LiteralPath (Join-Path $Carpeta '.git')
$hayGit = [bool](Get-Command git -ErrorAction SilentlyContinue)

$versionAntes = Leer-Version $Carpeta

try {
    if ($esClon -and $hayGit) {
        Write-Host 'Buscando actualizaciones (git)...'
        if (-not (Actualizar-ConGit)) {
            Write-Host '  no se pudo (sin conexion o cambios locales). Sigo con la version que tengo.'
        }
    }
    elseif ($esClon) {
        # Carpeta de desarrollo sin git instalado: pisar por zip borraria trabajo.
        Write-Host 'Esta carpeta es un clon de git pero git no esta instalado: no la toco.'
    }
    else {
        Write-Host 'Buscando actualizaciones...'
        $n = Actualizar-ConZip
        if ($n -eq 0) { Write-Host '  ya estabas al dia.' }
        else          { Write-Host "  listo: $n archivo(s) actualizados." }
    }
}
catch {
    Write-Host "No se pudo actualizar: $($_.Exception.Message)"
    Write-Host 'Sigo con la version que ya tengo.'
}

# El numero de VERSION es el unico dato estable entre un metodo de
# actualizacion y el otro (git pull o copia de zip). Si cambio, hubo
# actualizacion de verdad; si no, aunque git haya bajado commits menores
# (o el zip haya tocado algun archivo suelto) no hay nada que anunciar.
$versionDespues = Leer-Version $Carpeta
if ($versionAntes -and $versionDespues -and $versionAntes -ne $versionDespues) {
    Write-Host "Actualizando de version $versionAntes a version $versionDespues"
}

# Despues de actualizar, porque el icono puede haber llegado recien ahora.
try {
    Crear-AccesoDirecto
}
catch {
    Write-Host "No pude crear el acceso directo: $($_.Exception.Message)"
}

exit 0
