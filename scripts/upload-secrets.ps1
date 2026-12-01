param(
    [string]$Repo = "Vladislav-Cheremisin/game-factory",
    [string]$File = "secrets.local.txt"
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    Write-Host "gh не найден в PATH. Перезапусти терминал." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $File)) {
    Write-Host "Нет файла $File" -ForegroundColor Red
    exit 1
}

$allowed = @("FACTORY_TOKEN", "DEEPSEEK_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
$values = @{}

foreach ($line in Get-Content -Encoding UTF8 $File) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
    $idx = $trimmed.IndexOf("=")
    if ($idx -lt 1) { continue }
    $name = $trimmed.Substring(0, $idx).Trim()
    $value = $trimmed.Substring($idx + 1).Trim()
    if ($allowed -notcontains $name) {
        Write-Host "  неизвестный ключ пропущен: $name" -ForegroundColor DarkYellow
        continue
    }
    if ($value -and $value -notlike "*ВСТАВЬ*") { $values[$name] = $value }
}

$uploaded = 0
foreach ($key in $allowed) {
    if (-not $values.ContainsKey($key)) { continue }
    $values[$key] | gh secret set $key --repo $Repo
    Write-Host "  $key — OK" -ForegroundColor Green
    $uploaded++
}

if (Test-Path "personas\game.txt") {
    cmd /c "gh secret set PERSONA_LAO --repo $Repo < `"personas\game.txt`""
    Write-Host "  PERSONA_LAO — OK (personas\game.txt)" -ForegroundColor Green
    $uploaded++
}

$values.Clear()
Remove-Item $File -Force

Write-Host ""
Write-Host "Загружено: $uploaded. Файл $File удалён." -ForegroundColor Cyan
Write-Host "Проверка: gh secret list --repo $Repo" -ForegroundColor DarkGray
