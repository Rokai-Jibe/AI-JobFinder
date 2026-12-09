# jf.ps1 - controls JobFinder "home server" on Windows (Docker Desktop). Same commands as the ./jf script of macOS/Linux.
# Usage (in a terminal):  jf.cmd help        Double-click jf.cmd for the guided start.
# Needs Windows PowerShell 5.1 (built into Windows 10/11) or newer. ASCII characters only (keeps old PowerShell happy).
# Runs nothing outside this folder and Docker.

# No param() block on purpose: every word typed after the command (also "--dry-run") arrives untouched in $args.
$ErrorActionPreference = 'Continue'      # native commands (docker) write progress to stderr: that is not an error here
Set-Location -LiteralPath $PSScriptRoot

$EnvFile = '.env.home'
if ($env:JF_ENV_FILE) { $EnvFile = $env:JF_ENV_FILE }
$ComposeArgs = @('compose', '--env-file', $EnvFile, '-f', 'docker-compose.home.yml')

function Say([string]$Text) { Write-Host $Text }
function Die([string]$Text) { [Console]::Error.WriteLine("Error: $Text"); exit 1 }

function Dc {
    # docker compose --env-file ... -f docker-compose.home.yml <arguments>
    & docker @($script:ComposeArgs + $args)
}

function Need-Env { if (-not (Test-Path -LiteralPath $EnvFile)) { Die "$EnvFile does not exist: run  jf.cmd init  first (or double-click jf.cmd)" } }

function Test-DockerReady {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $false }
    & docker info *> $null
    return ($LASTEXITCODE -eq 0)
}

function Start-DockerDesktop {
    # Best effort: start Docker Desktop if it is installed but not running, then wait up to 3 minutes.
    $candidates = @("$env:ProgramFiles\Docker\Docker\Docker Desktop.exe", "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe")
    $exe = $candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (-not $exe) { return $false }
    Say 'Starting Docker Desktop (this can take a minute) ...'
    Start-Process -FilePath $exe | Out-Null
    for ($i = 0; $i -lt 90; $i++) {
        Start-Sleep -Seconds 2
        if (Test-DockerReady) { return $true }
    }
    return $false
}

function Need-Docker {
    if (Test-DockerReady) { return }
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Die 'Docker was not found. Install Docker Desktop first: https://www.docker.com/products/docker-desktop/  (see WINDOWS.md)'
    }
    if (Start-DockerDesktop) { return }
    Die 'Docker does not answer. Start Docker Desktop, wait until it says "Engine running", then try again.'
}

function Get-Var([string]$Name) {
    $line = Get-Content -LiteralPath $EnvFile | Where-Object { $_ -match "^$Name=" } | Select-Object -First 1
    if ($null -eq $line) { return '' }
    return $line.Substring($Name.Length + 1).Trim()
}

function New-RandomText([int]$Length) {
    # Letters and digits from the operating system's secure random generator (no modulo bias: 248 = 4 x 62).
    $chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $buf = New-Object byte[] 1
    $sb = New-Object System.Text.StringBuilder
    while ($sb.Length -lt $Length) {
        $rng.GetBytes($buf)
        if ($buf[0] -lt 248) { [void]$sb.Append($chars[$buf[0] % 62]) }
    }
    $rng.Dispose()
    return $sb.ToString()
}

function New-FernetKey {
    # 32 random bytes, URL-safe base64 with padding = a valid Fernet key (same format as the macOS/Linux script).
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    return ([Convert]::ToBase64String($bytes)).Replace('+', '-').Replace('/', '_')
}

function Is-Interactive { return (-not [Console]::IsInputRedirected) }

function Latest-Backup {
    $dir = Get-Var 'BACKUP_DIR'
    if (-not $dir) { $dir = './backups' }
    if (-not (Test-Path -LiteralPath $dir)) { return $null }
    return (Get-ChildItem -LiteralPath $dir -Filter 'jobfinder-*.sql.gz' -File -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1)
}

function Test-GzipFile([string]$Path) {
    try {
        $fs = [System.IO.File]::OpenRead($Path)
        $gz = New-Object System.IO.Compression.GZipStream($fs, [System.IO.Compression.CompressionMode]::Decompress)
        $buf = New-Object byte[] 65536
        while ($gz.Read($buf, 0, $buf.Length) -gt 0) { }
        $gz.Dispose(); $fs.Dispose()
        return $true
    } catch { return $false }
}

function Cmd-Init([string]$Url) {
    if (Test-Path -LiteralPath $EnvFile) {
        Die "$EnvFile already exists (delete it only if you want to regenerate EVERYTHING: stored API keys would become unreadable)."
    }
    if (-not $Url) { $Url = 'https://localhost' }
    $fernet = New-FernetKey
    $values = @{
        'APP_BASE_URL'       = $Url
        'POSTGRES_PASSWORD'  = (New-RandomText 32)
        'APP_DB_PASSWORD'    = (New-RandomText 32)
        'SECRET_KEY'         = (New-RandomText 64)
        'APP_ENCRYPTION_KEY' = $fernet
    }
    $lines = @()
    foreach ($line in (Get-Content -LiteralPath '.env.home.example')) {
        $done = $false
        foreach ($k in $values.Keys) {
            if ($line -match "^$k=") { $lines += "$k=$($values[$k])"; $done = $true; break }
        }
        if (-not $done) { $lines += $line }
    }
    # UTF-8 without BOM, LF line endings: what Docker Compose expects.
    $text = ($lines -join "`n") + "`n"
    [System.IO.File]::WriteAllText((Join-Path (Get-Location).Path $EnvFile), $text, (New-Object System.Text.UTF8Encoding($false)))
    # Best effort: only your Windows account may read the file (it holds the database passwords and the encryption key).
    # (grant first, remove the inherited rights only if the grant worked: never lock yourself out)
    try {
        & icacls $EnvFile /grant:r "${env:USERNAME}:(R,W)" *> $null
        if ($LASTEXITCODE -eq 0) { & icacls $EnvFile /inheritance:r *> $null }
    } catch { }
    Say "Created $EnvFile (random secrets)."
    Say ''
    Say 'IMPORTANT - copy this key into your password manager. Without it, a restore cannot read the stored API keys:'
    Say "  APP_ENCRYPTION_KEY=$fernet"
    Say ''
    Say 'Next steps:  jf.cmd up   then   jf.cmd admin you@example.com   then   jf.cmd url'
    if ($Url -eq 'https://localhost') {
        Say "(APP_BASE_URL is https://localhost. To use JobFinder only on this PC, open http://127.0.0.1:8000 in Edge or Chrome. For your phone, put your Tailscale address in $EnvFile, then jf.cmd up)"
    }
}

function Cmd-Up {
    Need-Env; Need-Docker
    Dc up -d --build --remove-orphans
    if ($LASTEXITCODE -ne 0) { Die 'start-up failed (see: jf.cmd logs)' }
    Say 'Waiting for start-up ...'
    for ($i = 0; $i -lt 150; $i++) {      # up to 5 minutes: a slow PC needs time to prepare the database
        $out = & docker @($ComposeArgs + @('ps', '--format', '{{.Service}} {{.Health}}', 'web')) 2>$null
        $parts = ("$out").Trim() -split '\s+'
        if ($parts.Count -ge 2 -and $parts[1] -eq 'healthy') { Say 'JobFinder is ready.  jf.cmd url'; return }
        Start-Sleep -Seconds 2
    }
    Die 'the web service did not become healthy within 5 minutes. It may still be starting: wait a minute and run  jf.cmd status . Otherwise see: jf.cmd logs web'
}

function Cmd-Down   { Need-Env; Need-Docker; Dc down }
function Cmd-Stop   { Need-Env; Need-Docker; Dc stop }
function Cmd-Logs([string[]]$Services) { Need-Env; Need-Docker; Dc logs --tail 100 -f @Services }

function Cmd-Url {
    Need-Env
    Say "Local: http://127.0.0.1:$(Get-Var 'JOBFINDER_PORT')   (open it in Edge or Chrome on this PC)"
    Say "Configured address: $(Get-Var 'APP_BASE_URL')"
}

function Cmd-Status {
    Need-Env; Need-Docker
    Dc ps --format 'table {{.Service}}\t{{.Status}}'
    Say ''
    $last = Latest-Backup
    if ($last) { Say "Latest backup: $($last.FullName) ($($last.LastWriteTime.ToString('yyyy-MM-dd HH:mm')))" } else { Say 'No backup yet (jf.cmd backup).' }
}

function Run-Manage([string[]]$ManageArgs, [bool]$NeedsTerminal) {
    Need-Env; Need-Docker
    $tty = @()
    if ($NeedsTerminal -and (Is-Interactive)) { $tty = @('-it') } elseif ($NeedsTerminal) { $tty = @('-T') }
    Dc run --rm @tty --no-deps web python manage.py @ManageArgs
}

function Cmd-Admin([string]$Email)  { if (-not $Email) { Die 'usage: jf.cmd admin you@example.com' };  Run-Manage @('create-admin', '--email', $Email) $true }
function Cmd-User([string]$Email)   { if (-not $Email) { Die 'usage: jf.cmd user email' };              Run-Manage @('create-user', '--email', $Email) $true }
function Cmd-Passwd([string]$Email) { if (-not $Email) { Die 'usage: jf.cmd passwd email' };            Run-Manage @('set-password', '--email', $Email) $true }
function Cmd-Users { Run-Manage @('list-users') $false }

function Cmd-Backup {
    Need-Env; Need-Docker
    Dc run --rm --no-deps -e FORCE=1 backup
    if ($LASTEXITCODE -ne 0) { Die 'the backup failed' }
}

function Cmd-Import([string[]]$ImportArgs) {
    Need-Env; Need-Docker
    if ($ImportArgs.Count -lt 2 -or -not (Test-Path -LiteralPath $ImportArgs[0] -PathType Leaf)) {
        Die 'usage: jf.cmd import path\to\jobfinder.db you@example.com [--replace|--dry-run]'
    }
    $file = (Resolve-Path -LiteralPath $ImportArgs[0]).Path.Replace('\', '/')   # C:/Users/... (forward slashes are accepted by Docker)
    $email = $ImportArgs[1]
    $extra = @()
    if ($ImportArgs.Count -gt 2) { $extra = $ImportArgs[2..($ImportArgs.Count - 1)] }
    Dc run --rm --no-deps -v "${file}:/import/jobfinder.db:ro" web python manage.py import-sqlite /import/jobfinder.db --user $email @extra
}

function Cmd-Restore([string]$File) {
    Need-Env; Need-Docker
    if (-not $File -or -not (Test-Path -LiteralPath $File -PathType Leaf)) { Die 'usage: jf.cmd restore backups\jobfinder-YYYYMMDD-HHMMSS.sql.gz' }
    if (-not (Test-GzipFile $File)) { Die 'this is not a valid gzip backup.' }
    $full = (Resolve-Path -LiteralPath $File).Path
    Say "WARNING: the current database will be REPLACED by: $full"
    Say '(a safety backup of the current state is made first)'
    $ok = Read-Host 'Type YES to continue'
    if ($ok -cne 'YES') { Die 'cancelled.' }
    Dc up -d db | Out-Null
    if ($LASTEXITCODE -ne 0) { Die 'could not start the database' }
    # Safety backup: made by the "backup" service (inside Linux: no binary data passes through PowerShell).
    $before = Latest-Backup
    Dc run --rm --no-deps -e FORCE=1 backup
    $after = Latest-Backup
    if ($LASTEXITCODE -ne 0 -or -not $after -or ($before -and $before.FullName -eq $after.FullName)) { Die 'the safety backup failed: nothing was changed.' }
    Say "Safety backup: $($after.FullName)"
    Dc stop web worker backup | Out-Null
    Dc exec -T db psql -U jobfinder -d postgres -v ON_ERROR_STOP=1 -q -c 'DROP DATABASE IF EXISTS jobfinder WITH (FORCE)' -c 'CREATE DATABASE jobfinder'
    if ($LASTEXITCODE -ne 0) { Die "could not recreate the database (safety backup: $($after.FullName))" }
    # The backup file is mounted into a container that unpacks and loads it (again: no binary data through PowerShell).
    $mount = "$($full.Replace('\', '/')):/restore/in.sql.gz:ro"
    Dc run --rm --no-deps --entrypoint sh -v $mount backup -c 'gunzip -c /restore/in.sql.gz | psql -h db -U jobfinder -d jobfinder -v ON_ERROR_STOP=1 -q > /dev/null'
    if ($LASTEXITCODE -ne 0) { Die "the restore failed (your safety backup: $($after.FullName))" }
    Dc run --rm --no-deps migrate
    if ($LASTEXITCODE -ne 0) { Die 'the upgrade step failed' }
    Dc up -d | Out-Null
    Say 'Restore finished. Check with jf.cmd status'
}

function Cmd-Doctor {
    # Checks this PC against what Docker Desktop needs. Informational: never changes anything.
    Say 'JobFinder - checking this PC'
    $warn = 0
    try {
        $os = Get-CimInstance Win32_OperatingSystem
        $cs = Get-CimInstance Win32_ComputerSystem
        $ram = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
        Say "  Windows : $($os.Caption), build $($os.BuildNumber)"
        Say "  Memory  : $ram GB"
        # An 8 GB PC reports about 7.9 GB to Windows (part is reserved for the graphics chip): warn only below 7.5.
        if ($ram -lt 7.5) { Say '  ! Docker Desktop officially asks for 8 GB of memory. The app may start, but a search with the browser can run out of memory.'; $warn++ }
        if ([int]$os.BuildNumber -lt 19045) { Say '  ! Docker Desktop needs Windows 10 22H2 (build 19045) or Windows 11. Update Windows first.'; $warn++ }
        $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
        if ($cs.HypervisorPresent -or $cpu.VirtualizationFirmwareEnabled) { Say '  Virtualization : on' }
        else { Say '  ! Virtualization looks OFF: enable it in the BIOS/UEFI (Intel VT-x / AMD-V / SVM), Docker needs it.'; $warn++ }
        $drive = (Get-Item -LiteralPath '.').PSDrive
        $freeGb = [math]::Round($drive.Free / 1GB, 1)
        Say "  Disk    : $freeGb GB free on drive $($drive.Name):"
        if ($freeGb -lt 10) { Say '  ! Less than 10 GB free: the first build may fail.'; $warn++ }
    } catch { Say '  (could not read all system information)' }
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Say '  ! Docker is not installed (see WINDOWS.md).'; $warn++ }
    elseif (Test-DockerReady) { Say '  Docker  : running' }
    else { Say '  Docker  : installed but not running (jf.cmd will try to start it)' }
    if ($warn -eq 0) { Say 'Everything looks fine.' } else { Say "$warn point(s) to look at (see above)." }
}

function Cmd-Start {
    # Guided start: what a double-click on jf.cmd does.
    Cmd-Doctor
    Say ''
    Need-Docker
    if (-not (Test-Path -LiteralPath $EnvFile)) { Cmd-Init '' ; Say '' }
    Cmd-Up
    Say ''
    $mail = Read-Host 'E-mail address for the administrator account (leave empty if you already have one)'
    if ($mail) { Cmd-Admin ($mail.Trim()) }
    $port = Get-Var 'JOBFINDER_PORT'
    if (-not $port) { $port = '8000' }
    Say ''
    Say "Opening http://127.0.0.1:$port ..."
    Start-Process "http://127.0.0.1:$port" | Out-Null
    Say 'To stop JobFinder later: jf.cmd stop    To start it again: double-click jf.cmd'
}

# ---------------------------------------------------------------- uninstall (JobFinder and/or Docker Desktop)
# Principles: show what will be removed and how big it is, ask you to TYPE a word for each removal, touch only a fixed list of
# folders and the two WSL distributions Docker Desktop creates ("docker-desktop", "docker-desktop-data"). Never any other WSL distribution.

function Format-Size([long]$Bytes) {
    if ($Bytes -ge 1GB) { return ('{0:N1} GB' -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N0} MB' -f ($Bytes / 1MB)) }
    return ('{0:N0} KB' -f ($Bytes / 1KB))
}

function Get-DirBytes([string]$Path) {
    try {
        $m = Get-ChildItem -LiteralPath $Path -Recurse -Force -File -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum
        if ($m.Sum) { return [long]$m.Sum }
    } catch { }
    return 0
}

function Get-FreeGb {
    try {
        $root = [System.IO.Path]::GetPathRoot($env:USERPROFILE)
        if (-not $root) { return $null }
        $d = New-Object System.IO.DriveInfo($root)
        return [math]::Round($d.AvailableFreeSpace / 1GB, 1)
    } catch { return $null }
}

function Confirm-Typed([string]$Question, [string]$Word) {
    $a = Read-Host "$Question Type $Word to confirm (anything else cancels)"
    return ($a -ceq $Word)
}

function Join-Known([string]$Base, [string]$Leaf) {
    # Never builds a path from an empty variable (it would point at the root of a drive).
    if ([string]::IsNullOrWhiteSpace($Base)) { return $null }
    return (Join-Path $Base $Leaf)
}

function Get-DockerResidualPaths {
    $list = @(
        (Join-Known $env:ProgramData 'Docker'), (Join-Known $env:ProgramData 'DockerDesktop'),
        (Join-Known $env:ProgramFiles 'Docker'),
        (Join-Known $env:LOCALAPPDATA 'Docker'), (Join-Known $env:LOCALAPPDATA 'Programs\DockerDesktop'),
        (Join-Known $env:APPDATA 'Docker'), (Join-Known $env:APPDATA 'Docker Desktop'),
        (Join-Known $env:USERPROFILE '.docker')
    )
    return @($list | Where-Object { $_ -and (Test-Path -LiteralPath $_) })
}

function Get-WslDistros {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return @() }
    $raw = (& wsl.exe -l -q 2>$null) -join "`n"
    $raw = $raw -replace "`0", ''            # older Windows prints UTF-16: remove the NUL characters between letters
    return @($raw -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}

function Uninstall-Project([bool]$DeleteData) {
    # Returns $false if you cancelled.
    if (-not (Test-DockerReady)) {
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Say 'Docker is not installed: nothing to remove from Docker.'; return $true }
        if (-not (Start-DockerDesktop)) { Say 'Docker does not start: skipping the JobFinder step (removing Docker Desktop below also removes its data).'; return $true }
    }
    if (-not $DeleteData) {
        Say 'Stopping JobFinder and removing its containers (your data is KEPT) ...'
        Dc down
        & docker image rm jobfinder:local 2>$null | Out-Null
        Say 'Done. jf.cmd starts it again (the program image is rebuilt, a few minutes).'
        return $true
    }
    Say 'This permanently deletes the JobFinder database: accounts, companies, jobs, stored API keys.'
    if (Test-Path -LiteralPath $EnvFile) {
        $b = Read-Host 'Make a backup copy first, into the "backups" folder? [Y/n]'
        if ($b -notmatch '^[nN]') {
            Dc up -d db | Out-Null
            Dc run --rm --no-deps -e FORCE=1 backup
            if ($LASTEXITCODE -ne 0) {
                Say 'The backup FAILED.'
                if (-not (Confirm-Typed 'Continue WITHOUT a backup?' 'DELETE')) { Say 'Cancelled. Nothing was removed.'; return $false }
            } else { Say 'Backup done (folder "backups", next to jf.cmd). It is NOT deleted by this script.' }
        }
    }
    if (-not (Confirm-Typed 'Delete ALL JobFinder data?' 'DELETE')) { Say 'Cancelled. Nothing was removed.'; return $false }
    Dc down -v --rmi all --remove-orphans
    foreach ($v in @('jobfinder_pgdata', 'jobfinder_appdata')) { & docker volume rm $v 2>$null | Out-Null }
    Say 'JobFinder containers, images and data were removed from Docker.'
    if (Test-Path -LiteralPath $EnvFile) {
        Say "The file $EnvFile holds the passwords and the encryption key. Without the key, API keys stored in a backup cannot be read."
        if (Confirm-Typed "Also delete $EnvFile ?" 'DELETE KEYS') { Remove-Item -LiteralPath $EnvFile -Force; Say "$EnvFile deleted." } else { Say "$EnvFile kept." }
    }
    return $true
}

function Uninstall-Docker {
    $freeBefore = Get-FreeGb
    Say 'Removing Docker Desktop'
    Say '  WARNING: this deletes EVERY Docker container, image and volume on this PC (not only JobFinder).'
    # @( ... ) around the whole pipeline: with ONE result PowerShell would give a plain string, and $installers[0] its first letter.
    $installers = @(@((Join-Known $env:ProgramFiles 'Docker\Docker\Docker Desktop Installer.exe'),
                      (Join-Known $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop Installer.exe')) | Where-Object { $_ -and (Test-Path -LiteralPath $_) })
    $distros = @(Get-WslDistros | Where-Object { $_ -ceq 'docker-desktop' -or $_ -ceq 'docker-desktop-data' })
    $others = @(Get-WslDistros | Where-Object { $_ -cne 'docker-desktop' -and $_ -cne 'docker-desktop-data' })
    $folders = @(Get-DockerResidualPaths)
    Say ''
    if ($installers.Count -gt 0) { Say "  Program: Docker Desktop ($($installers[0]))" } else { Say '  Program: not found (already uninstalled? otherwise use Windows Settings > Apps)' }
    foreach ($d in $distros) { Say "  Linux data (WSL): $d" }
    foreach ($f in $folders) { Say ('  Folder: {0}  ({1})' -f $f, (Format-Size (Get-DirBytes $f))) }
    if ($others.Count -gt 0) { Say ('  Other WSL systems found and left UNTOUCHED: ' + ($others -join ', ')) }
    Say ''
    if (-not (Confirm-Typed 'Remove Docker Desktop as listed above?' 'REMOVE DOCKER')) { Say 'Cancelled. Nothing was removed.'; return }

    foreach ($n in @('Docker Desktop', 'com.docker.backend', 'com.docker.build', 'com.docker.proxy', 'vpnkit')) {
        Stop-Process -Name $n -Force -ErrorAction SilentlyContinue
    }
    if (Get-Command wsl.exe -ErrorAction SilentlyContinue) { & wsl.exe --shutdown 2>$null | Out-Null }

    if ($installers.Count -gt 0) {
        Say 'Running the official Docker uninstaller (Windows may ask for permission; this takes a minute or two) ...'
        Start-Process -FilePath $installers[0] -ArgumentList 'uninstall' -Wait | Out-Null
    }

    $distros = @(Get-WslDistros | Where-Object { $_ -ceq 'docker-desktop' -or $_ -ceq 'docker-desktop-data' })
    if ($distros.Count -gt 0) {
        Say ('Docker Linux data still present: ' + ($distros -join ', '))
        if (Confirm-Typed 'Delete it (WSL unregister, exactly these names, no other WSL system)?' 'UNREGISTER') {
            foreach ($d in $distros) { & wsl.exe --unregister $d | Out-Null; Say "  removed $d" }
        } else { Say '  kept.' }
    }

    $folders = @(Get-DockerResidualPaths)
    if ($folders.Count -gt 0) {
        Say 'Leftover Docker folders:'
        foreach ($f in $folders) { Say ('  {0}  ({1})' -f $f, (Format-Size (Get-DirBytes $f))) }
        if (Confirm-Typed 'Delete these folders?' 'YES') {
            foreach ($f in $folders) {
                try { Remove-Item -LiteralPath $f -Recurse -Force -ErrorAction Stop; Say "  deleted $f" }
                catch { Say "  could not delete $f (in use or needs administrator rights): delete it by hand after a restart" }
            }
        } else { Say '  kept.' }
    }

    $freeAfter = Get-FreeGb
    Say ''
    if ($null -ne $freeBefore -and $null -ne $freeAfter) { Say "Free disk space: $freeBefore GB before, $freeAfter GB after." }
    Say 'Restart Windows to finish (it releases the memory Docker reserved).'
    Say 'WSL itself and the Windows feature "Virtual Machine Platform" stay installed (small, other programs may use them).'
    if ($env:USERPROFILE -and (Test-Path -LiteralPath (Join-Path $env:USERPROFILE '.wslconfig'))) { Say 'A .wslconfig file exists in your user folder (memory settings for WSL): left untouched.' }
}

function Cmd-Uninstall([string]$Choice) {
    # Safety: this removes Docker Desktop and WSL data. It is written for Windows only and refuses to run anywhere else
    # (the environment variable below exists only for the automated tests).
    if ($env:OS -ne 'Windows_NT' -and $env:JF_TEST_ALLOW_NON_WINDOWS -ne '1') {
        Die 'uninstall only works on Windows. Nothing was changed.'
    }
    if (-not $Choice) {
        Say 'JobFinder - uninstall. Nothing is removed without your confirmation.'
        Say ''
        Say '  1  Stop JobFinder and remove its containers. KEEP my data (jf.cmd starts it again).'
        Say '  2  Remove JobFinder AND ALL ITS DATA (accounts, companies, jobs, API keys).'
        Say '  3  Remove Docker Desktop and the Linux data it created (frees disk space and memory).'
        Say '  4  Everything: 2, then 3.'
        Say '  0  Cancel'
        $Choice = Read-Host 'Your choice'
    }
    if (-not $Choice) { $Choice = '' }
    switch ($Choice.Trim()) {
        '1' { [void](Uninstall-Project $false) }
        '2' { [void](Uninstall-Project $true) }
        '3' { Uninstall-Docker }
        '4' { if (Uninstall-Project $true) { Uninstall-Docker } }
        default { Say 'Cancelled. Nothing was changed.' }
    }
}

function Cmd-Help {
@'
jf - JobFinder "home server" (Windows)

  jf.cmd                 guided start (double-click): checks, creates the secrets, starts, creates the administrator, opens the app
  jf.cmd doctor          check this PC (memory, Windows version, virtualization, disk, Docker)
  jf.cmd init [url]      create .env.home (random secrets). url = your HTTPS Tailscale address, if known
  jf.cmd up              build and start everything (first run: several minutes)
  jf.cmd status          state of the services and of the latest backup
  jf.cmd url             access address
  jf.cmd admin EMAIL     create (or promote) an administrator
  jf.cmd user EMAIL      create an ordinary account (no email needed)
  jf.cmd passwd EMAIL    change an account's password
  jf.cmd users           list the accounts
  jf.cmd backup          back up the database now
  jf.cmd restore FILE    restore a backup (with a safety backup first)
  jf.cmd import DB EMAIL import an old jobfinder.db into an account (--dry-run to test, --replace to replace)
  jf.cmd logs [service]  logs (web, worker, db, backup)
  jf.cmd stop | down     stop (stop: keeps everything; down: removes containers, not your data)
  jf.cmd uninstall       remove JobFinder and/or Docker Desktop (asks for confirmation at every step; double-click uninstall.cmd)
'@ | Write-Host
}

$Command = 'help'
$Rest = @()
if ($args.Count -gt 0) { $Command = [string]$args[0] }
if ($args.Count -gt 1) { $Rest = @($args[1..($args.Count - 1)]) }
$First = ''
if ($Rest.Count -gt 0) { $First = [string]$Rest[0] }

switch ($Command.ToLower()) {
    'start'   { Cmd-Start }
    'doctor'  { Cmd-Doctor }
    'init'    { Cmd-Init $First }
    'up'      { Cmd-Up }
    'down'    { Cmd-Down }
    'stop'    { Cmd-Stop }
    'logs'    { Cmd-Logs $Rest }
    'url'     { Cmd-Url }
    'status'  { Cmd-Status }
    'admin'   { Cmd-Admin $First }
    'user'    { Cmd-User $First }
    'passwd'  { Cmd-Passwd $First }
    'users'   { Cmd-Users }
    'backup'  { Cmd-Backup }
    'restore' { Cmd-Restore $First }
    'import'  { Cmd-Import $Rest }
    'uninstall' { Cmd-Uninstall $First }
    { $_ -in 'help', '-h', '--help', '/?' } { Cmd-Help }
    default   { Cmd-Help; exit 1 }
}
