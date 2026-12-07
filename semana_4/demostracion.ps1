param(
    [ValidateSet('Todo', 'Principal', 'Indeterminado', 'Warning', 'Senales', 'Fpu', 'Vivado', 'VivadoVariantes')]
    [string]$Caso = 'Todo',
    [string]$DatosExternos = $env:RCA_DATOS_EXTERNOS
)

$ErrorActionPreference = 'Stop'
$proyecto = Split-Path -Parent $PSScriptRoot
if (-not $DatosExternos) {
    $DatosExternos = Join-Path (Split-Path -Parent $proyecto) 'Archivos-adicionales-residencia'
}
$sesion = Join-Path (Join-Path $PSScriptRoot 'demostracion_local') ([guid]::NewGuid().ToString('N'))
$capturas = Join-Path $sesion 'capturas'
New-Item -ItemType Directory -Path $sesion -Force | Out-Null

function Invoke-LogsJson {
    param([string[]]$Argumentos)
    $salida = & python -B -X utf8 -m semana_4.logs @Argumentos --storage $capturas --json
    $codigo = $LASTEXITCODE
    if ($codigo -ne 0) {
        throw "logs $($Argumentos[0]) termino con codigo $codigo. $salida"
    }
    $salida | ConvertFrom-Json
}

function Assert-Igual {
    param($Observado, $Esperado, [string]$Criterio)
    if ($Observado -cne $Esperado) {
        throw "$Criterio. Esperado [$Esperado], observado [$Observado]."
    }
}

function Show-Resumen {
    param($Resumen)
    $dictamen = $Resumen.data.functional_result
    [pscustomobject]@{
        Corrida = $Resumen.run_id
        Test = $Resumen.test_name
        Captura = $Resumen.status
        Resultado = $dictamen.result
        Motivo = $dictamen.reason_code
        Explicacion = $dictamen.reason
        Observabilidad = $Resumen.data.correlation.status
        Archivo = $Resumen.provenance[0].log_file
    } | Format-List | Out-Host
}

function Show-Contexto {
    param($Contexto)
    Write-Host "Evento $($Contexto.data.event.event_id)"
    $Contexto.data.lines | Select-Object log_line_start, decoding_lossy, texto_original |
        Format-List | Out-Host
}

function Test-Vivado {
    param([string]$Lote, [string]$NombreCaso, [int]$LineaEsperada)
    $raiz = Join-Path $DatosExternos $Lote
    $indice = Get-Content -LiteralPath (Join-Path $raiz 'indice_logs.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $corrida = $indice.cases | Where-Object { $_.test -ceq $NombreCaso } | Select-Object -First 1
    $log = $corrida.logs | Where-Object { $_.path -clike '*/xsim.log' } | Select-Object -First 1
    if (-not $log) { throw "Falta la muestra $NombreCaso en $Lote." }
    $raizAbsoluta = (Resolve-Path -LiteralPath $raiz).Path
    if ($env:OS -eq 'Windows_NT' -and $raizAbsoluta -match '^[A-Za-z]:\\') {
        $raizAbsoluta = '\\?\' + $raizAbsoluta
    }
    $argumentos = @('ingest', $log.path, '--allowed-root', $raizAbsoluta)
    if ($log.known_truncated) { $argumentos += '--known-truncated' }
    $captura = Invoke-LogsJson $argumentos
    Assert-Igual $captura.provenance[0].sha256 $log.sha256 'Hash de la muestra en el indice'
    $resumen = Invoke-LogsJson @('summary', $captura.run_id)
    $busqueda = Invoke-LogsJson @('search', $captura.run_id, '--message-id', 'RNTST')
    Assert-Igual $resumen.test_name 'mytest' 'Nombre del test Vivado'
    Assert-Igual $busqueda.data.total_matches 1 'Cantidad de anuncios de inicio'
    $evento = $busqueda.data.events[0]
    Assert-Igual $evento.log_line_start $LineaEsperada 'Linea fisica del anuncio RNTST'
    $contexto = Invoke-LogsJson @('context', $captura.run_id, $evento.event_id, '--before', '1', '--after', '1')
    Assert-Igual $contexto.data.event.event_id $evento.event_id 'Identidad del evento RNTST'
    Assert-Igual $resumen.status 'partial' 'Estado de la captura con bytes invalidos'
    Assert-Igual $resumen.data.functional_result.reason_code 'incomplete_capture' 'Motivo del dictamen Vivado'
    Assert-Igual ($resumen.warnings.code -contains 'decode_replacement') $true 'Advertencia de decodificacion'
    Assert-Igual ($contexto.data.lines.decoding_lossy -contains $true) $true 'Marca de perdida en la ventana'
    Write-Host "Lote $Lote. Etiqueta del ejecutor $($corrida.status). SHA-256 $($log.sha256)"
    Show-Resumen $resumen
    Show-Contexto $contexto
}

$casos = @('Principal', 'Indeterminado', 'Warning', 'Senales', 'Fpu', 'Vivado', 'VivadoVariantes')
if ($Caso -ne 'Todo') { $casos = @($Caso) }

Push-Location -LiteralPath $proyecto
$codificacionOriginal = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    foreach ($nombre in $casos) {
        Write-Host "`n=== $nombre ==="
        switch ($nombre) {
            'Principal' {
                $captura = Invoke-LogsJson @('ingest', 'pruebas_funcionales_logs/casos/F01_error_scoreboard.log')
                $resumen = Invoke-LogsJson @('summary', $captura.run_id)
                Assert-Igual $resumen.data.functional_result.result 'FAIL' 'Resultado del caso F01'
                Assert-Igual $resumen.data.counts.by_severity.UVM_ERROR 2 'Mensajes UVM_ERROR'
                Show-Resumen $resumen
                $resumen.data.relevant_errors.items | Select-Object event_id, log_line_start, message_id, message |
                    Format-List | Out-Host
                $evento = $resumen.data.relevant_errors.items[0]
                $contexto = Invoke-LogsJson @('context', $captura.run_id, $evento.event_id, '--before', '1', '--after', '2')
                Assert-Igual $contexto.data.event.event_id $evento.event_id 'Evento seleccionado directamente en summary'
                Assert-Igual ($contexto.data.lines.log_line_start -join ',') '4,5,6,7' 'Ventana fisica del scoreboard'
                Show-Contexto $contexto
            }
            'Indeterminado' {
                $entrada = Join-Path $sesion 'sin_cierre.log'
                @(
                    'UVM_INFO demo_test.sv(10) @ 0 ns: uvm_test_top [RNTST] Running test demo_sin_cierre...'
                    'UVM_INFO demo_test.sv(20) @ 10 ns: uvm_test_top [TEST_RESULT] TEST PASSED'
                ) | Set-Content -LiteralPath $entrada -Encoding Ascii
                $captura = Invoke-LogsJson @('ingest', 'sin_cierre.log', '--allowed-root', $sesion)
                $resumen = Invoke-LogsJson @('summary', $captura.run_id)
                $dictamen = $resumen.data.functional_result
                Assert-Igual $dictamen.result 'INDETERMINADO' 'Resultado sin cierre'
                Assert-Igual $dictamen.reason_code 'missing_finish_after_success' 'Motivo de evidencia faltante'
                Assert-Igual $resumen.status 'ok' 'Estado de la consulta del caso sintetico'
                Show-Resumen $resumen
                $contexto = Invoke-LogsJson @('context', $captura.run_id, $dictamen.evidence[0].event_id, '--before', '1', '--after', '1')
                Show-Contexto $contexto
            }
            'Warning' {
                $captura = Invoke-LogsJson @('ingest', 'pruebas_funcionales_logs/casos/N02_pass_con_warning.log')
                $filtro = @('--severity', 'UVM_WARNING', '--message-id', 'WARMUP')
                $resumen = Invoke-LogsJson (@('summary', $captura.run_id) + $filtro)
                $conteo = Invoke-LogsJson (@('count', $captura.run_id) + $filtro)
                Assert-Igual $resumen.data.functional_result.result 'PASS' 'Resultado con warning'
                Assert-Igual $conteo.data.total_matches 1 'Warnings WARMUP'
                Assert-Igual $resumen.data.warning_clues.items[0].log_line_start 5 'Linea fisica de WARMUP'
                Show-Resumen $resumen
                $resumen.data.warning_clues.items | Select-Object message_id, log_line_start, source_line, message |
                    Format-List | Out-Host
            }
            'Senales' {
                @(
                    'UVM_WARNING demo_monitor.sv(12) @ 5 ns: uvm_test_top.env.monitor [SAMPLE] signal=tb.dut.ready'
                    'trace signal_path=tb.dut.ready'
                    'UVM_INFO @ 8 ns: uvm_test_top.env.monitor [SAMPLE] addr=0x10'
                ) | Set-Content -LiteralPath (Join-Path $sesion 'senales.log') -Encoding Ascii
                $captura = Invoke-LogsJson @('ingest', 'senales.log', '--allowed-root', $sesion)
                $pagina = Invoke-LogsJson @('signals', $captura.run_id, '--signal-path', 'tb.dut.ready', '--limit', '1')
                Assert-Igual $pagina.data.total_matches 2 'Apariciones explicitas de la ruta'
                $referencia = $pagina.data.occurrences[0]
                $porEvento = Invoke-LogsJson @('signals', $captura.run_id, '--event-id', $referencia.event_id)
                Assert-Igual $porEvento.data.total_matches 1 'Apariciones dentro del evento'
                Assert-Igual $referencia.source_file 'demo_monitor.sv' 'Archivo fuente citado'
                $siguiente = Invoke-LogsJson @('signals', $captura.run_id, '--signal-path', 'tb.dut.ready', '--limit', '1', '--cursor', $pagina.data.next_cursor)
                Assert-Igual $siguiente.data.occurrences[0].log_line_start 2 'Linea independiente en la segunda pagina'
                Assert-Igual $siguiente.data.occurrences[0].event_id $null 'Identidad semantica de la linea independiente'
                $componente = Invoke-LogsJson @('signals', $captura.run_id, '--signal-path', 'uvm_test_top.env.monitor')
                Assert-Igual $componente.data.status 'no_observado' 'Consulta del componente como senal'
                @($referencia) + @($siguiente.data.occurrences) | Format-List | Out-Host
                Write-Host "Componente consultado como ruta: $($componente.data.status)."
            }
            'Fpu' {
                $captura = Invoke-LogsJson @('ingest', 'pruebas_archivos_reales_logs/fpu_random_test_seed1.log.txt')
                $resumen = Invoke-LogsJson @('summary', $captura.run_id)
                $busqueda = Invoke-LogsJson @('search', $captura.run_id, '--message-id', 'FPU_MONITOR_REQ', '--limit', '1')
                $evento = $busqueda.data.events[0]
                $contexto = Invoke-LogsJson @('context', $captura.run_id, $evento.event_id, '--before', '0', '--after', '3')
                Assert-Igual $resumen.data.correlation.status 'NOT_EVALUATED' 'Observabilidad FPU'
                Assert-Igual $evento.log_line_start 74 'Primera solicitud encontrada'
                $ids = @($contexto.data.event.message_id) + @($contexto.data.neighboring_events.message_id)
                Assert-Igual ($ids -join ',') 'FPU_MONITOR_REQ,FPU_SB_REQ,FPU_MONITOR_RSP,FPU_SB_RSP' 'Secuencia impresa en la ventana FPU'
                Show-Resumen $resumen
                Show-Contexto $contexto
            }
            'Vivado' {
                Test-Vivado 'uvm_projects_vivado' 'AbhishekTaur__YAPP-UVM-Verification__testMaster_test' 48
            }
            'VivadoVariantes' {
                Test-Vivado 'uvm_projects_vivado_variants' 'AbhishekTaur__YAPP-UVM-Verificatio__testMaster_test' 49
            }
        }
        Write-Host "Comprobaciones aprobadas para $nombre."
    }
} finally {
    [Console]::OutputEncoding = $codificacionOriginal
    Pop-Location
}

Write-Host "`nCapturas y entradas de esta ejecucion en $sesion"
