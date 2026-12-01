<#
.SYNOPSIS
    The ETAPE tape server as a Windows task that starts with the system.

.DESCRIPTION
    This is not a native Windows service (the Service Control Manager): it
    registers a Task Scheduler task that starts at boot, before anyone logs
    on, under a dedicated account, and runs deploy\windows\etape_service.py.
    That runner starts python_server\per_drive_server.py, appends its
    standard output and error to the console file, restarts it when it
    fails (never after exit status 2, a configuration or start refused, nor
    75, a lease held), and stops it in order when -Stop writes the stop
    file.  The server's own log goes to its rotated log file (--log-file,
    --log-max-bytes, --log-backups).

    It uses only what Windows has (Task Scheduler, icacls, local accounts)
    and the Python already installed for the server: no other program and
    no Python package.

    -Install     registers the task and starts it.  The account: a local
                 user (default "etape"), made here when it does not exist
                 with a random password that is used once to register the
                 task and never shown nor kept.  When that account exists
                 and this script made it (its description says so), it
                 gets a new random password, used the same way: -Install
                 can be run again after -Uninstall.  Any other existing
                 account, or a domain one, needs its password given with
                 -Credential (Get-Credential NAME); nothing is asked.  Or
                 'NT AUTHORITY\LOCAL SERVICE' (no password).  The account
                 gets Modify on the configuration's folder and each
                 library's folder, and Read on the installation.  The log
                 folder, which holds the stop file, is only the system's,
                 the administrators' and the account's (nothing inherited:
                 no other user can stop the server by making that file);
                 a log folder holding other files than ETAPE's is refused.
                 Run it as an administrator.
    -Start       starts the task now.
    -Stop        the orderly stop: writes the stop file and waits for the
                 server to end (-StopWaitSeconds); only then, if it still
                 runs, ends the task at once (its volumes are recovered at
                 the next start).
    -Status      the task, its last result and the end of the console file.
    -Uninstall   -Stop, then removes the task.  The account, the logs, the
                 configuration and the tapes stay; the account is removed
                 with Remove-LocalUser -Name etape (its name), if no other
                 installation uses it.

    -WhatIf shows what -Install, -Stop or -Uninstall would do, without
    doing it (and without administrator rights).

.EXAMPLE
    .\install-etape-service.ps1 -Install -Configuration D:\ETAPE\data\etape.json

.EXAMPLE
    .\install-etape-service.ps1 -Install -Configuration D:\ETAPE\data\etape.json `
        -Python 'C:\Program Files\Python314\python.exe' -Account 'NT AUTHORITY\LOCAL SERVICE' `
        -ServerArguments '--host','0.0.0.0','--port','3490','--api-port','3495'

.EXAMPLE
    .\install-etape-service.ps1 -Stop
    .\install-etape-service.ps1 -Status
    .\install-etape-service.ps1 -Uninstall
#>
[CmdletBinding(SupportsShouldProcess = $true, DefaultParameterSetName = 'Status')]
param(
    [Parameter(ParameterSetName = 'Install', Mandatory = $true)][switch]$Install,
    [Parameter(ParameterSetName = 'Uninstall', Mandatory = $true)][switch]$Uninstall,
    [Parameter(ParameterSetName = 'Start', Mandatory = $true)][switch]$Start,
    [Parameter(ParameterSetName = 'Stop', Mandatory = $true)][switch]$Stop,
    [Parameter(ParameterSetName = 'Status')][switch]$Status,

    [Parameter(ParameterSetName = 'Install', Mandatory = $true)][string]$Configuration,
    [Parameter(ParameterSetName = 'Install')][string]$Python,
    [Parameter(ParameterSetName = 'Install')][string]$Account = 'etape',
    [Parameter(ParameterSetName = 'Install')][pscredential]$Credential,
    [Parameter(ParameterSetName = 'Install')]
    [string[]]$ServerArguments = @('--host', '0.0.0.0', '--port', '3490', '--api-port', '3495'),
    [Parameter(ParameterSetName = 'Install')][long]$LogMaxBytes = 52428800,
    [Parameter(ParameterSetName = 'Install')][int]$LogBackups = 10,
    [Parameter(ParameterSetName = 'Install')][switch]$NoStart,
    [Parameter(ParameterSetName = 'Install')]
    [string]$LogDirectory = (Join-Path $env:ProgramData 'ETAPE\logs'),

    [Parameter(ParameterSetName = 'Stop')][Parameter(ParameterSetName = 'Uninstall')]
    [int]$StopWaitSeconds = 150,

    [string]$TaskName = 'ETAPE tape server'
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Runner = Join-Path $PSScriptRoot 'etape_service.py'
$Server = Join-Path $Root 'python_server\per_drive_server.py'
$LocalService = 'NT AUTHORITY\LOCAL SERVICE'
# The description of the local account this script makes: the mark that
# lets a later -Install give it a new password (never another account).
$AccountMark = 'ETAPE tape server (scheduled task)'
# What ETAPE writes in the log folder: the only names a log folder that is
# there already may hold.
$LogNames = '^etape-(server|console)\.(log(\.[0-9]+)?|stop)$'

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function ConvertTo-CommandLineArgument([string]$Text) {
    # One argument of a Windows command line (the C runtime's rules).
    if ($Text -ne '' -and $Text -notmatch '[\s"]') { return $Text }
    $escaped = $Text -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Get-EtapeTask {
    return Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

function Get-StopFile($Task) {
    # The stop file the task's runner watches, from its own arguments.
    $arguments = $Task.Actions[0].Arguments
    if ($arguments -match '--stop-file\s+"([^"]+)"') { return $Matches[1] }
    if ($arguments -match '--stop-file\s+(\S+)') { return $Matches[1] }
    throw "The task $TaskName has no --stop-file: not one this script registered"
}

function Get-ConsoleFile($Task) {
    $arguments = $Task.Actions[0].Arguments
    if ($arguments -match '--console-log\s+"([^"]+)"') { return $Matches[1] }
    if ($arguments -match '--console-log\s+(\S+)') { return $Matches[1] }
    return $null
}

function New-RandomPassword {
    $bytes = New-Object byte[] 30
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    # Letters, digits and signs of every class a password policy asks for.
    return [Convert]::ToBase64String($bytes) + 'aZ7!'
}

function Resolve-Python {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Python not found: $Python" }
        $found = (Resolve-Path -LiteralPath $Python).Path
    } else {
        $command = Get-Command python.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notmatch '\\WindowsApps\\' } | Select-Object -First 1
        if (-not $command) { throw 'Python not found in the PATH: give -Python (3.11 or later)' }
        $found = $command.Source
    }
    $usersRoot = Split-Path -Parent $env:PUBLIC
    if ($found.StartsWith($usersRoot, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Python $found is installed for one user: the task's account cannot run it. " +
              'Install Python for all users (e.g. C:\Program Files\Python314) and give -Python.'
    }
    $ok = & $found -c 'import sys; print(sys.version_info >= (3, 11))'
    if ($ok -ne 'True') { throw "Python $found is older than 3.11" }
    return $found
}

function Get-LibraryFolders([string]$ConfigurationPath) {
    # Each library's tape_directory, as the server resolves it.
    $base = Split-Path -Parent $ConfigurationPath
    $data = Get-Content -LiteralPath $ConfigurationPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $entries = @()
    if ($data.PSObject.Properties.Name -contains 'libraries') { $entries = @($data.libraries) }
    else { $entries = @($data) }
    $folders = @()
    foreach ($entry in $entries) {
        if (-not ($entry.PSObject.Properties.Name -contains 'tape_directory')) { continue }
        $folder = [string]$entry.tape_directory
        if (-not [IO.Path]::IsPathRooted($folder)) { $folder = Join-Path $base $folder }
        $folders += [IO.Path]::GetFullPath($folder)
    }
    return $folders
}

function Grant-Folder([string]$Folder, [string]$Who, [string]$Right) {
    if ($PSCmdlet.ShouldProcess($Folder, "icacls /grant ${Who}:(OI)(CI)$Right")) {
        & icacls.exe $Folder /grant "${Who}:(OI)(CI)$Right" /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "icacls could not grant $Right on $Folder to $Who" }
    }
}

function Protect-LogFolder([string]$Folder, [string]$Who) {
    # Only the system, the administrators and the account, nothing
    # inherited: the stop file in it stops the server, so no other local
    # user may create files there (%ProgramData% lets every user do so).
    $grants = @('*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', "${Who}:(OI)(CI)M")
    if ($PSCmdlet.ShouldProcess($Folder, "icacls /inheritance:r /grant:r $($grants -join ' ')")) {
        & icacls.exe $Folder /inheritance:r /grant:r @grants /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "icacls could not narrow the access of $Folder" }
    }
}

function Wait-TaskEnd([int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $task = Get-EtapeTask
        if (-not $task -or $task.State -ne 'Running') { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Stop-EtapeTask {
    $task = Get-EtapeTask
    if (-not $task) { Write-Output "The task $TaskName is not installed."; return }
    if ($task.State -ne 'Running') { Write-Output "The task $TaskName is not running."; return }
    $stopFile = Get-StopFile $task
    if ($PSCmdlet.ShouldProcess($stopFile, 'write the stop file (the orderly stop)')) {
        Set-Content -LiteralPath $stopFile -Value 'stop' -Encoding ASCII
        Write-Output "Orderly stop asked; waiting up to $StopWaitSeconds s..."
        if (Wait-TaskEnd $StopWaitSeconds) {
            Write-Output 'The ETAPE tape server stopped.'
            return
        }
        Write-Warning ("The server did not stop in $StopWaitSeconds s: the task is ended at once " +
                       '(its volumes are recovered at the next start).')
        Stop-ScheduledTask -TaskName $TaskName
    }
}

switch ($PSCmdlet.ParameterSetName) {
    'Install' {
        if (-not $WhatIfPreference -and -not (Test-Administrator)) {
            throw 'Run -Install as an administrator.'
        }
        foreach ($file in @($Runner, $Server)) {
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Not found: $file" }
        }
        if (-not (Test-Path -LiteralPath $Configuration -PathType Leaf)) {
            throw "Configuration not found: $Configuration"
        }
        $Configuration = (Resolve-Path -LiteralPath $Configuration).Path
        $pythonPath = Resolve-Python
        if ($LogMaxBytes -lt 0 -or $LogBackups -lt 1) { throw '-LogMaxBytes 0 or more, -LogBackups 1 or more' }
        if (Get-EtapeTask) { throw "The task $TaskName exists: -Uninstall it first" }
        # The log folder becomes the system's, the administrators' and the
        # account's only (the stop file): never a folder of other files.
        if (Test-Path -LiteralPath $LogDirectory) {
            $others = @(Get-ChildItem -LiteralPath $LogDirectory -Force |
                        Where-Object { $_.Name -notmatch $LogNames })
            if ($others.Count -gt 0) {
                throw ("The log folder $LogDirectory holds other files than ETAPE's (" +
                       $others[0].Name + '): give a folder of its own (-LogDirectory); its ' +
                       'access is narrowed to the system, the administrators and the account.')
            }
        }

        # The account.
        $user = $Account
        $password = $null
        $isLocalService = $Account -in @($LocalService, 'LOCAL SERVICE', 'NT AUTHORITY\LocalService')
        if ($isLocalService) {
            $user = $LocalService
        } elseif ($Credential) {
            $user = $Credential.UserName
            $password = $Credential.GetNetworkCredential().Password
        } else {
            $local = $null
            if ($Account -notmatch '\\') {
                $local = Get-LocalUser -Name $Account -ErrorAction SilentlyContinue
            }
            if ($Account -notmatch '\\' -and -not $local) {
                if ($PSCmdlet.ShouldProcess($Account, 'create the local user (random password, never shown)')) {
                    $password = New-RandomPassword
                    $secure = ConvertTo-SecureString $password -AsPlainText -Force
                    New-LocalUser -Name $Account -Password $secure -PasswordNeverExpires `
                        -UserMayNotChangePassword -AccountNeverExpires `
                        -Description $AccountMark | Out-Null
                }
            } elseif ($local -and $local.Description -eq $AccountMark) {
                # This script's own account (an -Install again, after
                # -Uninstall or a run that failed after making it): a new
                # random password, used once to register the task.
                if ($PSCmdlet.ShouldProcess($Account, 'give the local user made by this script a new random password (never shown)')) {
                    $password = New-RandomPassword
                    $secure = ConvertTo-SecureString $password -AsPlainText -Force
                    Set-LocalUser -Name $Account -Password $secure
                }
            } else {
                # Not one this script made: its password is its owner's.
                # Nothing is asked (the installer runs it -NonInteractive).
                $why = "The account $Account exists and was not made by this script: give its " +
                       "password with -Credential (Get-Credential '$Account'), or " +
                       "-Account 'NT AUTHORITY\LOCAL SERVICE'."
                if ($WhatIfPreference) { Write-Warning $why } else { throw $why }
            }
        }

        # Its folders and rights.
        $grant = $user
        if ($isLocalService) { $grant = '*S-1-5-19' }
        if (-not (Test-Path -LiteralPath $LogDirectory)) {
            if ($PSCmdlet.ShouldProcess($LogDirectory, 'create the log folder')) {
                New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
            }
        }
        $dataFolders = @(Split-Path -Parent $Configuration) + @(Get-LibraryFolders $Configuration)
        foreach ($folder in ($dataFolders | Select-Object -Unique)) {
            if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
                throw "Library folder not found: $folder (the server does not create it)"
            }
            Grant-Folder $folder $grant 'M'
        }
        Protect-LogFolder $LogDirectory $grant
        Grant-Folder $Root $grant 'RX'

        # The task: the runner, the server's arguments and its log.
        $consoleLog = Join-Path $LogDirectory 'etape-console.log'
        $stopFile = Join-Path $LogDirectory 'etape-server.stop'
        $serverLog = Join-Path $LogDirectory 'etape-server.log'
        $arguments = @($Runner, 'run', '--console-log', $consoleLog, '--stop-file', $stopFile,
                       '--', $Configuration) + $ServerArguments +
                     @('--log-file', $serverLog, '--log-max-bytes', [string]$LogMaxBytes,
                       '--log-backups', [string]$LogBackups)
        $line = ($arguments | ForEach-Object { ConvertTo-CommandLineArgument ([string]$_) }) -join ' '
        $action = New-ScheduledTaskAction -Execute $pythonPath -Argument $line -WorkingDirectory $Root
        $trigger = New-ScheduledTaskTrigger -AtStartup
        # No time limit; normal priority (a task's default, 7, is below
        # normal for the processor and the disk); the restart here is the
        # task's own, when it cannot start (the runner restarts the server).
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 5 `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
        $description = "ETAPE tape server (deploy\windows\install-etape-service.ps1). " +
                       "Console: $consoleLog. Log: $serverLog. Stop: install-etape-service.ps1 -Stop."
        if ($PSCmdlet.ShouldProcess($TaskName, "register the task (at boot, as $user): $pythonPath $line")) {
            if ($isLocalService) {
                $principal = New-ScheduledTaskPrincipal -UserId $LocalService -LogonType ServiceAccount `
                    -RunLevel Limited
                Register-ScheduledTask -TaskName $TaskName -Description $description -Action $action `
                    -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
            } else {
                Register-ScheduledTask -TaskName $TaskName -Description $description -Action $action `
                    -Trigger $trigger -Settings $settings -User $user -Password $password `
                    -RunLevel Limited | Out-Null
            }
            $password = $null
            Write-Output "Task '$TaskName' registered: at boot, as $user."
            Write-Output "  Console (events, start errors): $consoleLog"
            Write-Output "  Log: $serverLog (rotated at $LogMaxBytes bytes, $LogBackups kept)"
            if (-not $NoStart) {
                Start-ScheduledTask -TaskName $TaskName
                Write-Output 'Started.  Check: python tools\etape_health.py --ready'
            }
        }
    }
    'Start' {
        if (-not (Get-EtapeTask)) { throw "The task $TaskName is not installed" }
        Start-ScheduledTask -TaskName $TaskName
        Write-Output "Task '$TaskName' started."
    }
    'Stop' {
        Stop-EtapeTask
    }
    'Uninstall' {
        $task = Get-EtapeTask
        if (-not $task) { Write-Output "The task $TaskName is not installed."; return }
        Stop-EtapeTask
        if ($PSCmdlet.ShouldProcess($TaskName, 'remove the task')) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Write-Output ("Task '$TaskName' removed.  The account, the logs, the configuration " +
                          'and the tapes stay.  To remove the account (if no other ' +
                          "installation uses it): Remove-LocalUser -Name etape (or its name).")
        }
    }
    default {
        $task = Get-EtapeTask
        if (-not $task) { Write-Output "The task $TaskName is not installed."; return }
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Output ("Task '{0}': {1}; last run {2}, last result {3}" -f $TaskName, $task.State,
                      $info.LastRunTime, $info.LastTaskResult)
        $console = Get-ConsoleFile $task
        if ($console -and (Test-Path -LiteralPath $console)) {
            Write-Output "End of $console :"
            Get-Content -LiteralPath $console -Tail 10
        }
    }
}
