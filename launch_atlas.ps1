#requires -version 5
<#
  launch_atlas.ps1 - start the packaged Atlas.exe DETACHED from the caller.

  Why this exists:
    Terminals (Windows Terminal, and the Claude Code CLI harness) run their
    child processes inside a Windows Job Object created with
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. Anything launched as a descendant of
    that shell - directly, via 'start', or via Start-Process - inherits the job
    and is TERMINATED the instant the tab/shell closes. That is why closing a
    Claude Code tab that was working on Atlas also killed Atlas: Atlas.exe (and,
    through it, bridge/telegram/phone) were sitting in the tab's job.

    Win32_Process.Create runs CreateProcess inside WmiPrvSE.exe (a service host),
    so the new process is parented to WmiPrvSE - NOT to this shell - and is not a
    member of the shell's job. It survives the tab closing, exactly the way the
    Atlas you double-click from the Start Menu / desktop shortcut does.

  Usage:
    powershell -ExecutionPolicy Bypass -File launch_atlas.ps1            # start if not running
    powershell -ExecutionPolicy Bypass -File launch_atlas.ps1 -Restart  # kill existing, then start
#>
[CmdletBinding()]
param(
  [switch]$Restart
)

$ErrorActionPreference = 'Stop'

$root    = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe     = Join-Path $root 'client\release\win-unpacked\Atlas.exe'
$workdir = Split-Path -Parent $exe

if (-not (Test-Path $exe)) {
  Write-Host "[launch_atlas] Atlas.exe not found at:" -ForegroundColor Red
  Write-Host "  $exe" -ForegroundColor Red
  Write-Host "[launch_atlas] Build it first:  cd client; pnpm electron:build" -ForegroundColor Yellow
  exit 1
}

# Only the top-level Atlas.exe (renderer/gpu/utility children carry --type=).
function Get-AtlasMain {
  Get-CimInstance Win32_Process -Filter "Name='Atlas.exe'" |
    Where-Object { $_.CommandLine -and ($_.CommandLine -notmatch '--type=') }
}

$existing = Get-AtlasMain

if ($existing) {
  if (-not $Restart) {
    Write-Host "[launch_atlas] Atlas already running (PID $($existing.ProcessId)). Use -Restart to relaunch." -ForegroundColor Green
    exit 0
  }
  Write-Host "[launch_atlas] -Restart: stopping existing Atlas..." -ForegroundColor Yellow
  # Hard-kill the whole Atlas tree; port holders (bridge 5000 / phone 5050) are
  # reclaimed by killPortHolder() on next boot.
  Get-CimInstance Win32_Process -Filter "Name='Atlas.exe'" | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
  Start-Sleep -Milliseconds 800
}

# Launch detached via WMI so Atlas is parented to WmiPrvSE.exe, not this shell.
$cmdline = '"' + $exe + '"'
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
  CommandLine      = $cmdline
  CurrentDirectory = $workdir
}

if ($r.ReturnValue -ne 0) {
  Write-Host "[launch_atlas] Win32_Process.Create failed (ReturnValue=$($r.ReturnValue))." -ForegroundColor Red
  exit 1
}

$newpid = $r.ProcessId
Start-Sleep -Milliseconds 400
$proc = Get-CimInstance Win32_Process -Filter "ProcessId=$newpid" -ErrorAction SilentlyContinue
if ($proc) {
  $parent = (Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.ParentProcessId)" -ErrorAction SilentlyContinue).Name
  Write-Host "[launch_atlas] Atlas launched detached." -ForegroundColor Green
  Write-Host "               PID    : $newpid"
  Write-Host "               Parent : $parent (PID $($proc.ParentProcessId))"
  if ($parent -ne 'WmiPrvSE.exe') {
    Write-Host "[launch_atlas] WARNING: parent is not WmiPrvSE - detachment may not have taken." -ForegroundColor Yellow
  }
} else {
  Write-Host "[launch_atlas] Launched (PID $newpid) but it exited immediately - check bridge/venv." -ForegroundColor Yellow
}
