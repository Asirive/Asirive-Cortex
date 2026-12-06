<#
 One-time setup of the Cortex box simulation on a Windows PC (dev machines only).

   powershell -ExecutionPolicy Bypass -File core\scripts\sim\setup_pc.ps1 [-Backend auto|cpu|vulkan|cuda] [-Root DIR]

 Puts everything under -Root (default %LOCALAPPDATA%\cortex-sim): a Python venv with the core's dependencies, the
 llama.cpp Windows build the engine is pinned to (b12679), and the box's model (LFM3-Omni-2B Q4_0 + its mmproj,
 about 2 GB). Safe to run again: whatever is already there is kept, downloads resume.
 Needs: Python 3.11+ (py launcher or python on PATH), and ffmpeg on PATH for the webcam and microphone
 (winget install Gyan.FFmpeg).
#>
param(
  [string]$Root = (Join-Path $env:LOCALAPPDATA 'cortex-sim'),
  [ValidateSet('auto', 'cpu', 'vulkan', 'cuda')][string]$Backend = 'auto'
)
$ErrorActionPreference = 'Stop'
$Tag = 'b12679'
$Core = Resolve-Path (Join-Path $PSScriptRoot '..\..')
New-Item -ItemType Directory -Force $Root | Out-Null
function Step($m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Get-File($url, $dest) {
  if (Test-Path $dest) { Write-Host "have $dest"; return }
  Write-Host "download $url"
  & curl.exe -L --fail --retry 5 -C - -o "$dest.part" $url
  if ($LASTEXITCODE -ne 0) { throw "download failed: $url" }
  Move-Item "$dest.part" $dest
}

Step 'ffmpeg'
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { Write-Host 'ffmpeg found' }
else { Write-Warning 'ffmpeg is not on PATH: the webcam and microphone need it (winget install Gyan.FFmpeg), then open a new terminal.' }

Step 'Python venv'
$Venv = Join-Path $Root 'venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $Py)) {
  if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $Venv } else { & python -m venv $Venv }
}
& $Py -m pip install --quiet --upgrade pip
& $Py -m pip install --quiet -r (Join-Path $Core 'requirements.txt') numpy pillow textual
Write-Host "venv: $Venv"

Step 'llama.cpp'
if ($Backend -eq 'auto') { $Backend = if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { 'cuda' } else { 'vulkan' } }
$suffix = @{ cpu = 'cpu-x64'; vulkan = 'vulkan-x64'; cuda = 'cuda-12.4-x64' }[$Backend]
Write-Host "backend: $Backend"
$Dir = Join-Path $Root "llama.cpp\$Tag"
if (-not (Get-ChildItem $Dir -Recurse -Filter llama-server.exe -ErrorAction SilentlyContinue)) {
  New-Item -ItemType Directory -Force $Dir | Out-Null
  $zip = Join-Path $Root "llama-$Tag-$Backend.zip"
  Get-File "https://github.com/ggml-org/llama.cpp/releases/download/$Tag/llama-$Tag-bin-win-$suffix.zip" $zip
  Expand-Archive $zip $Dir -Force
  if ($Backend -eq 'cuda') {  # the CUDA runtime DLLs ship separately
    $rt = Join-Path $Root "cudart-$Tag.zip"
    Get-File "https://github.com/ggml-org/llama.cpp/releases/download/$Tag/cudart-llama-bin-win-cuda-12.4-x64.zip" $rt
    $exe = (Get-ChildItem $Dir -Recurse -Filter llama-server.exe | Select-Object -First 1).DirectoryName
    Expand-Archive $rt $exe -Force
  }
}
Get-ChildItem $Dir -Recurse -Filter llama-server.exe | Select-Object -First 1 | ForEach-Object { Write-Host "llama-server: $($_.FullName)" }

Step 'model (LFM3-Omni-2B, the box''s own)'
$Models = Join-Path $Root 'models'
New-Item -ItemType Directory -Force $Models | Out-Null
$hf = 'https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF/resolve/main'
Get-File "$hf/LFM3-Omni-2B-Q4_0.gguf" (Join-Path $Models 'LFM3-Omni-2B-Q4_0.gguf')
Get-File "$hf/mmproj-LFM3-Omni-2B-Q8_0.gguf" (Join-Path $Models 'mmproj-LFM3-Omni-2B-Q8_0.gguf')

Step 'firewall (so the phone can reach the box)'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$rule = 'Cortex sim'
if (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue) { Write-Host 'rule exists' }
elseif ($admin) {
  New-NetFirewallRule -DisplayName $rule -Direction Inbound -Action Allow -Profile Private -Program $Py -Protocol TCP -LocalPort 8765 | Out-Null
  New-NetFirewallRule -DisplayName "$rule beacon" -Direction Inbound -Action Allow -Profile Private -Program $Py -Protocol UDP -LocalPort 8766 | Out-Null
  Write-Host 'added inbound rules for the venv python (Private networks only): TCP 8765, UDP 8766'
} else {
  Write-Warning 'Not an administrator, so no firewall rule was added: the phone cannot reach the box until one exists. In an admin PowerShell run:'
  Write-Host "  New-NetFirewallRule -DisplayName '$rule' -Direction Inbound -Action Allow -Profile Private -Program '$Py' -Protocol TCP -LocalPort 8765"
  Write-Host "  New-NetFirewallRule -DisplayName '$rule beacon' -Direction Inbound -Action Allow -Profile Private -Program '$Py' -Protocol UDP -LocalPort 8766"
}

Step 'run script'
$Run = Join-Path $Root 'run-cortex-sim.ps1'
@"
`$env:CORTEX_DEV_BUILD = '1'
`$env:CORTEX_SIM_HOME = '$Root'
Set-Location '$Core'
& '$Py' -m cortex_core.sim @args
"@ | Set-Content -Encoding UTF8 $Run
Write-Host "`nDone. List devices:  powershell -File `"$Run`" --list-devices"
Write-Host "Start the box:       powershell -File `"$Run`"   (add --tui for the screen)"
