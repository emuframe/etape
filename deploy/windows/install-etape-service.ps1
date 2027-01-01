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
    75, a lease held) or when it was asked to be (tools\etape_drain.py
    restart, which fails no job), and stops it in order when -Stop writes
    the stop file.  The server's own log goes to its rotated log file (--log-file,
    --log-max-bytes, --log-backups).

    It uses only what Windows has (Task Scheduler, icacls, local accounts)
    and the Python already installed for the server: no other program and
    no Python package.

    -Install     registers the task and starts it.  The account: a local
                 user (default "etape"), made here when it does not exist
                 with a random password that is used only to register the
                 task and never shown nor kept.  When that account exists
                 and this script made it (its description says so), it
                 gets a new random password, used the same way: -Install
                 can be run again after -Uninstall.  Any other existing
                 account, or a domain one, needs its password given with
                 -Credential (Get-Credential NAME); nothing is asked.  Or
                 'NT AUTHORITY\LOCAL SERVICE' (no password).  The account
                 gets Modify on the configuration's folder and each
                 library's folder, Read on the installation, and the right
                 to log on as a batch job if it has not got it.  One of
                 those two that every user of the machine can read (as one
                 made under the root of a disk) becomes only the system's,
                 the administrators', the installing user's and the
                 account's: it holds the tapes, the users and the API
                 token.  The installation's folder, and those above it and
                 above the data, are left to every user only to be read:
                 the task runs the programs with the account's rights.  A
                 folder with other files than ETAPE's, a whole disk or one
                 on a file server is left as it is, and a warning says so
                 and how to narrow it.  The log
                 folder, which holds the stop file, is only the system's,
                 the administrators' and the account's (nothing inherited:
                 no other user can stop the server by making that file);
                 a log folder holding other files than ETAPE's is refused.
                 To install again (another version, other options):
                 -Uninstall, which says the account and the options it
                 had, and then -Install with them.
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

    All of them as an administrator: Windows shows the task to nobody else.
    -WhatIf shows what -Install, -Stop or -Uninstall would do, without
    doing it (that of -Install, without administrator rights too).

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
# The commands of the Task Scheduler are functions of a module and do not see
# it: each that changes something says -ErrorAction Stop itself.
$ErrorActionPreference = 'Stop'

$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$Runner = Join-Path $PSScriptRoot 'etape_service.py'
$Server = Join-Path $Root 'python_server\per_drive_server.py'
$LocalService = 'NT AUTHORITY\LOCAL SERVICE'
# Windows translates that name ("NT AUTHORITY\SERVICIO LOCAL"): only its
# identifier is the same in every language.
$LocalServiceSid = 'S-1-5-19'
# The description of the local account this script makes: the mark that
# lets a later -Install give it a new password (never another account).
$AccountMark = 'ETAPE tape server (scheduled task)'
# What ETAPE writes in the log folder: the only names a log folder that is
# there already may hold.
$LogNames = '^etape-(server|console)\.(log(\.[0-9]+)?|stop)$'
# And what ETAPE has in the folder of its configuration and of a library.
$DataNames = '^(etape-state|quarantine|zos|logs|setup-answers\.json|[A-Z0-9]{6}\.aws' +
             '|\.etape-.*|\.[A-Z0-9]{6}\..*|\..*\.tmp)$'
# What the folder of the installation holds, as it is downloaded.
$ProgramNames = '^(\.(dockerignore|etape-export|git|gitattributes|github)|deploy|docker|docs' +
                '|python_server|tools|web|zos|VERSION|LICENSE|__pycache__|ETAPE.*|SHA256SUMS.*' +
                '|[A-Z_]+(\.e[ns])?\.(md|jcl))$'
# And which of its folders have what is run, or given to a browser.
$ProgramParts = [ordered]@{
    'python_server' = @('python_server', 'python_server\__pycache__')
    'deploy' = @('deploy', 'deploy\windows', 'deploy\windows\__pycache__')
    'tools' = @('tools', 'tools\__pycache__')
    'web' = @('web', 'web\dist', 'web\dist\assets')
}
# The groups of every user of the machine, those of the server's own warning
# (per_drive_access.py): Everyone, Authenticated Users, Users, INTERACTIVE,
# ANONYMOUS LOGON and Guests; and Domain Users, of any domain.
$WideGroups = @('S-1-1-0', 'S-1-5-11', 'S-1-5-32-545', 'S-1-5-4', 'S-1-5-7', 'S-1-5-32-546')
$DomainUsers = '^S-1-5-21-\d+-\d+-\d+-513$'
# The rights of an access list, with the generic ones: to read; to write,
# add, delete or give the right to; and to rename the folder or what is in it.
$ReadBits = 0x90000001
$ChangeBits = 0x500D0046
$RenameBits = 0x100D0040
# To read and execute, and nothing else.
$ReadRights = 0x1200A9

# How long -Install and -Start wait until Windows runs the task.
$StartWaitSeconds = 20

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-LocalService([string]$Name) {
    if ($Name -in @($LocalService, 'LOCAL SERVICE', 'NT AUTHORITY\LocalService', $LocalServiceSid)) {
        return $true
    }
    try {
        $sid = ([Security.Principal.NTAccount]$Name).Translate([Security.Principal.SecurityIdentifier])
        return $sid.Value -eq $LocalServiceSid
    } catch { return $false }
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

function Get-AskedTask {
    # The task that -Start, -Stop, -Status and -Uninstall are for.
    $task = Get-EtapeTask
    if (-not $task -and -not (Test-Administrator)) {
        throw ("The task $TaskName is not seen from here: Windows shows it only to an administrator.  " +
               'Run this in PowerShell as an administrator.')
    }
    return $task
}

function Get-HealthOrder([string[]]$Arguments) {
    # How to ask this server, at the address of its API, whether it serves.
    $said = $Arguments -join ' '
    if ($said -notmatch '--api-port[ =](\d+)') { return '.\deploy\windows\install-etape-service.ps1 -Status' }
    $port = $Matches[1]
    $at = '127.0.0.1'
    if ($said -match '--api-host[ =](\S+)' -and
        $Matches[1] -notin @('0.0.0.0', '::', '[::]', 'localhost')) { $at = $Matches[1] }
    if ($at -match ':' -and $at -notmatch '^\[') { $at = "[$at]" }
    $scheme = 'http'
    if ($said -match '--api-tls-cert') { $scheme = 'https' }
    return "python tools\etape_health.py --ready --url ${scheme}://${at}:$port"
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

# What only the Windows API does: a logon as the Task Scheduler's, and the right to it.
$LogonCode = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;
public static class EtapeLogon {
    [StructLayout(LayoutKind.Sequential)]
    struct Attributes { public int Length; public IntPtr Root, Name; public int Flags; public IntPtr Descriptor, Quality; }
    [StructLayout(LayoutKind.Sequential)]
    struct Text { public ushort Length, Maximum; [MarshalAs(UnmanagedType.LPWStr)] public string Buffer; }
    [DllImport("advapi32", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool LogonUserW(string user, string domain, string password, int type, int provider, out IntPtr token);
    [DllImport("kernel32")]
    static extern bool CloseHandle(IntPtr handle);
    [DllImport("advapi32")]
    static extern int LsaOpenPolicy(IntPtr system, ref Attributes attributes, int access, out IntPtr policy);
    [DllImport("advapi32")]
    static extern int LsaAddAccountRights(IntPtr policy, byte[] account, Text[] rights, int count);
    [DllImport("advapi32")]
    static extern int LsaNtStatusToWinError(int status);
    [DllImport("advapi32")]
    static extern int LsaClose(IntPtr policy);

    // 0, or the error of Windows for a logon as a batch job.
    public static int Try(string user, string domain, string password) {
        IntPtr token;
        if (!LogonUserW(user, domain, password, 4, 0, out token)) { return Marshal.GetLastWin32Error(); }
        CloseHandle(token);
        return 0;
    }

    static void Check(int status) {
        int error = LsaNtStatusToWinError(status);
        if (error != 0) { throw new Win32Exception(error); }
    }

    public static void Grant(SecurityIdentifier account) {
        byte[] sid = new byte[account.BinaryLength];
        account.GetBinaryForm(sid, 0);
        string right = "SeBatchLogonRight";
        Text[] rights = { new Text { Buffer = right, Length = (ushort)(right.Length * 2),
                                     Maximum = (ushort)(right.Length * 2 + 2) } };
        Attributes attributes = new Attributes();
        IntPtr policy;
        Check(LsaOpenPolicy(IntPtr.Zero, ref attributes, 0x810, out policy));     // CREATE_ACCOUNT, LOOKUP_NAMES
        try { Check(LsaAddAccountRights(policy, sid, rights, 1)); } finally { LsaClose(policy); }
    }
}
'@

function Test-BatchLogon([string]$User, [string]$Secret) {
    # 0, or why Windows would not run a task as this account.
    if (-not ('EtapeLogon' -as [type])) { Add-Type -TypeDefinition $LogonCode }
    $name = $User
    $domain = '.'
    if ($User -match '^([^\\]+)\\(.+)$') { $domain = $Matches[1]; $name = $Matches[2] }
    elseif ($User.Contains('@')) { $domain = [NullString]::Value }        # not an empty one
    else {
        # An account of this machine or of its domain, as for icacls.
        try {
            $sid = ([Security.Principal.NTAccount]$User).Translate([Security.Principal.SecurityIdentifier])
            $domain, $name = $sid.Translate([Security.Principal.NTAccount]).Value -split '\\', 2
        } catch { $domain = '.' }                               # there is none: Windows says so
    }
    return [EtapeLogon]::Try($name, $domain, $Secret)
}

function Set-BatchLogon([string]$User, [string]$Secret) {
    # The Task Scheduler registers a task for an account that may not log on
    # as a batch job, says nothing and never runs it.  A new local account
    # may not: it is given the right.
    $notGranted = 1385                                          # ERROR_LOGON_TYPE_NOT_GRANTED
    $why = Test-BatchLogon $User $Secret
    if ($why -eq $notGranted) {
        [EtapeLogon]::Grant(([Security.Principal.NTAccount]($User -replace '^\.\\')).Translate([Security.Principal.SecurityIdentifier]))
        Write-Output "$User was given the right to log on as a batch job, which its task needs."
        $why = Test-BatchLogon $User $Secret
    }
    if ($why -eq 0) { return }
    $text = (New-Object ComponentModel.Win32Exception $why).Message
    if ($why -eq $notGranted) { $text += "  (a policy of this machine or of its domain denies it the logon as a batch job)" }
    throw "Windows would not run the task as ${User}: $text"
}

function Start-EtapeTask {
    # Windows says nothing of a task that it does not manage to run.
    $before = (Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction Stop).LastRunTime
    Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    $end = [Diagnostics.Stopwatch]::StartNew()
    while ($end.Elapsed.TotalSeconds -lt $StartWaitSeconds) {
        $task = Get-EtapeTask
        $info = Get-ScheduledTaskInfo -TaskName $TaskName -ErrorAction Stop
        if (($task -and "$($task.State)" -eq 'Running') -or $info.LastRunTime -ne $before) { return }
        Start-Sleep -Milliseconds 250
    }
    throw ("Windows did not run the task $TaskName in $StartWaitSeconds s (its last result: " +
           "0x$('{0:X8}' -f $info.LastTaskResult)).  It stays registered.  Its account may lack the right to log on " +
           'as a batch job, or have another password now: -Uninstall and then -Install put both right.')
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
        $folders += Get-FullFolder ([IO.Path]::GetFullPath($folder))
    }
    return $folders
}

function Grant-Folder([string]$Folder, [string]$Who, [string]$Right) {
    if ($PSCmdlet.ShouldProcess($Folder, "icacls /grant ${Who}:(OI)(CI)$Right")) {
        & icacls.exe $Folder /grant "${Who}:(OI)(CI)$Right" /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "icacls could not grant $Right on $Folder to $Who" }
    }
}

function ConvertTo-Sid([string]$Who) {
    # The identifier of an account as icacls takes it: a name, or *SID.
    if ($Who.StartsWith('*')) { return $Who.Substring(1) }
    return ([Security.Principal.NTAccount]$Who).Translate([Security.Principal.SecurityIdentifier]).Value
}

function Get-FullFolder([string]$Folder) {
    # The whole path, with no \ at its end: icacls would take the one of
    # "D:\my tapes\" and its quote as part of the name.
    $full = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($Folder)
    if (Test-Disk $full) { return $full }
    return $full.TrimEnd('\')
}

function Test-Disk([string]$Folder) {
    return $Folder -eq [IO.Path]::GetPathRoot($Folder)
}

function Test-FileServer([string]$Folder) {
    return $Folder.StartsWith('\\') -or
        ([IO.DriveInfo][IO.Path]::GetPathRoot($Folder)).DriveType -eq [IO.DriveType]::Network
}

function Test-In([string]$Folder, [string]$Above) {
    return $Folder.StartsWith($Above.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Get-Link([string]$Folder) {
    # Where a folder that is a link (mklink /J or /D) leads; $Target is empty
    # when that is no folder with a name, as a disk mounted in one.  icacls
    # changes one of /D itself only with /L.
    $item = Get-Item -LiteralPath $Folder -Force -ErrorAction SilentlyContinue
    if (-not $item -or -not $item.LinkType) { return }
    $said = "$(@($item.Target)[0])"
    $target = $said
    if ($said -and -not [IO.Path]::IsPathRooted($said)) {
        $target = [IO.Path]::Combine((Split-Path -Parent $Folder), $said)
    }
    if ($target -match '^([A-Za-z]:\\|\\\\[^?.])' -and (Test-Path -LiteralPath $target -PathType Container)) {
        $target = Get-FullFolder $target
    } else { $target = '' }
    return [pscustomobject]@{ Target = $target; Said = $said }
}

function Get-RealFolder([string]$Folder) {
    # Where its files are, whichever folder of the path is a link: icacls
    # changes, and Get-Acl shows, the access of a link itself.  Nothing for
    # a disk mounted in a folder: that is only said.
    $real = [IO.Path]::GetPathRoot($Folder)
    $names = @($Folder.Substring($real.Length).Split('\') | Where-Object { $_ })
    for ($i = 0; $i -lt $names.Count; $i++) {
        $real = [IO.Path]::Combine($real, $names[$i])
        $link = Get-Link $real
        if (-not $link) { continue }
        if ($link.Target) {
            $real = Get-RealFolder $link.Target
            if (-not $real) { return }
        } elseif ($i -eq $names.Count - 1) {
            Write-Warning ("$real is a link to $($link.Said), as a disk mounted in a folder: who can read " +
                           'or change what is there is neither looked at nor changed.  Only the system, the ' +
                           'administrators and the account must: better a folder in that disk, given by its name.')
            return
        }
    }
    return $real
}

function Get-AccessList($Item) {
    # Get-Acl takes ten times longer, and a library has thousands of files;
    # PowerShell 7 has only that.
    if ($PSVersionTable.PSVersion.Major -le 5) { return $Item.GetAccessControl('Access') }
    return Get-Acl -LiteralPath $Item.FullName
}

function Get-AccessRules($Item, [bool]$Inherited) {
    return (Get-AccessList $Item).GetAccessRules($true, $Inherited, [Security.Principal.SecurityIdentifier])
}

function Remove-Access([string]$Folder, [string[]]$Sids, [switch]$ButRead) {
    # Takes from these what the folder itself gives them, in one change; with
    # -ButRead, all but the right to read, where they had it.  Not icacls:
    # it takes no identifier that Windows cannot name, as the one that an
    # account leaves when it is removed.
    $item = Get-Item -LiteralPath $Folder -Force
    $list = Get-AccessList $item
    $rules = @($list.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier]))
    if (-not $list.AreAccessRulesCanonical) {
        # .NET changes none that is not in Windows' order (refusals first):
        # the same entries, in it.  Nothing is inherited any more here.
        $list = New-Object Security.AccessControl.DirectorySecurity
        $list.SetAccessRuleProtection($true, $false)
        foreach ($rule in $rules) { $list.AddAccessRule($rule) }
    }
    foreach ($rule in $rules) {
        if ($rule.IdentityReference.Value -notin $Sids -or "$($rule.AccessControlType)" -ne 'Allow') { continue }
        $list.RemoveAccessRuleSpecific($rule)
        $rights = [int]$rule.FileSystemRights -band $ReadRights
        if ([int]$rule.FileSystemRights -band $ReadBits) { $rights = $ReadRights }
        if (-not $ButRead -or $rights -ne $ReadRights) { continue }
        $list.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
            $rule.IdentityReference, [Security.AccessControl.FileSystemRights]$ReadRights,
            $rule.InheritanceFlags, $rule.PropagationFlags, $rule.AccessControlType)))
    }
    if ($PSVersionTable.PSVersion.Major -le 5) { $item.SetAccessControl($list) }
    else { Set-Acl -LiteralPath $Folder -AclObject $list }
}

function Set-Owner([string]$Folder, [string[]]$More) {
    # The owner of a folder can always give himself what was taken from him,
    # and where every user can make one, any of them can have made this one.
    if (-not (Test-Administrator) -or (Test-FileServer $Folder)) { return }     # who can give it to them
    & icacls.exe $Folder /setowner '*S-1-5-32-544' /L @More /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls could not give $Folder to the administrators" }
}

function Select-Wide($Rules, [int]$Bits, [bool]$Itself) {
    # Those of $WideGroups, and $DomainUsers, that the entries give one of
    # these rights; $Itself: to the folder, not only to what is in it.
    foreach ($rule in $Rules) {
        if (([int]$rule.FileSystemRights -band $Bits) -and "$($rule.AccessControlType)" -eq 'Allow' -and
            ($rule.IdentityReference.Value -in $WideGroups -or
             $rule.IdentityReference.Value -match $DomainUsers) -and
            -not ($Itself -and ($rule.PropagationFlags -band
                                [Security.AccessControl.PropagationFlags]::InheritOnly))) {
            $rule.IdentityReference.Value
        }
    }
}

function Get-WideAccess([string]$Folder, [switch]$ToChange, [switch]$ToRename) {
    # Which groups of every user can read what is in the folder; or change
    # it; or rename the folder, and put another in its place.
    $bits = $ReadBits
    if ($ToChange) { $bits = $ChangeBits }
    if ($ToRename) { $bits = $RenameBits }
    $rules = Get-AccessRules (Get-Item -LiteralPath $Folder -Force) $true
    return @(Select-Wide $rules $bits $ToRename | Select-Object -Unique)
}

function Get-OpenItems($Items, [int]$Bits) {
    # Those that every user can read, or change, by an entry of their own: the
    # folder they are in, once narrowed, does not close them.
    foreach ($item in $Items) {
        $rules = Get-AccessRules $item $false
        if ($rules -and @(Select-Wide $rules $Bits $false).Count) { $item.FullName }
    }
}

function Get-GroupNames([string[]]$Sids) {
    return @($Sids | ForEach-Object {
        $sid = [Security.Principal.SecurityIdentifier]$_
        # One of a domain that this Windows does not know has no name here.
        try { $sid.Translate([Security.Principal.NTAccount]).Value } catch { $sid.Value }
    }) -join ', '
}

function Join-Quoted([string[]]$Texts) {
    return ($Texts | ForEach-Object { "`"$_`"" }) -join ' '
}

function Write-Orders([string]$Why, [string[]]$Orders) {
    # Each order whole, on a line of its own, to be copied: Write-Warning
    # cuts its text at the width of the window.
    Write-Warning $Why
    foreach ($order in $Orders) { Write-Host "  $order" }
}

function Get-Inheriting([string]$Folder, [string[]]$Own) {
    # The folders of ETAPE in this one that take their access from it, each
    # once: not those that are in another of them.
    $seen = @()
    foreach ($inside in ($Own | Sort-Object Length)) {
        if (-not (Test-In $inside $Folder) -or -not (Test-Path -LiteralPath $inside -PathType Container) -or
            @($seen | Where-Object { $inside -eq $_ -or (Test-In $inside $_) }).Count) { continue }
        $seen += $inside
        try {
            if (-not (Get-AccessList (Get-Item -LiteralPath $inside -Force)).AreAccessRulesProtected) { $inside }
        } catch { if (-not $WhatIfPreference) { throw } }       # -WhatIf, who may not see it
    }
}

function Protect-Inside([string]$Folder, [string[]]$Own) {
    # Before the access of a folder changes, those of ETAPE in it keep the one
    # they have: what every user is given to read above is not for the tapes.
    foreach ($inside in @(Get-Inheriting $Folder $Own)) {
        if ($PSCmdlet.ShouldProcess($inside, 'icacls /inheritance:d')) {
            & icacls.exe $inside /inheritance:d /L /Q | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "icacls could not keep the access of $inside" }
        }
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
        # Nor those it was given to before (the account of an earlier
        # installation, there still or not, or every user).
        $keep = @('S-1-5-18', 'S-1-5-32-544', (ConvertTo-Sid $Who))
        $others = @(Get-AccessRules (Get-Item -LiteralPath $Folder -Force) $true |
                    ForEach-Object { $_.IdentityReference.Value } |
                    Where-Object { $_ -notin $keep } | Select-Object -Unique)
        if ($others.Count -gt 0) { Remove-Access $Folder $others }
        Set-Owner $Folder '/T'
        if (@(Get-WideAccess $Folder).Count -gt 0) { throw "The access of $Folder could not be narrowed" }
    }
}

function Protect-ProgramFolder([string]$Folder, [string]$What, [string]$Names, [string[]]$Own) {
    # The task runs these programs with the account's rights: who can change
    # them has the tapes and the token.  Every user keeps the right to read
    # them, nothing else changes; a folder with other files than those of
    # $Names (none given: not ETAPE's) is only said.
    try { $wide = @(Get-WideAccess $Folder -ToChange) } catch {
        Write-Warning "Who can change $Folder is not known: $($_.Exception.Message)"
        return
    }
    if ($wide.Count -gt 0) {
        $says = "$Folder, $What, can be changed by every user of the machine " +
                "($(Get-GroupNames $wide)), and the task runs it"
        if (-not (Set-ReadOnlyFolder $Folder $says $Names $Own $wide)) { return }
    }
    if (-not $Names) { return }
    # What has an entry of its own keeps it: what the task or an administrator
    # runs, and what the server gives to a browser.
    $open = @()
    $orders = @()
    foreach ($part in $ProgramParts.Keys) {
        $path = Join-Path $Folder $part
        $found = @()
        try {
            foreach ($place in $ProgramParts[$part]) {
                $place = Join-Path $Folder $place
                if (-not (Test-Path -LiteralPath $place -PathType Container)) { continue }
                $items = @(Get-Item -LiteralPath $place -Force) + @(Get-ChildItem -LiteralPath $place -File -Force)
                $found += @(Get-OpenItems $items $ChangeBits)
            }
        } catch {
            Write-Warning "Who can change $path is not known: $($_.Exception.Message)"
            return
        }
        if ($found.Count -eq 0) { continue }
        $open += $found
        # Not all of a folder with the tapes in it: they would be read again.
        if (@($Own | Where-Object { Test-In $_ $path }).Count) {
            $orders += @($found | ForEach-Object { "icacls `"$_`" /reset /Q" })
        } else { $orders += "icacls `"$path`" /reset /T /Q" }
    }
    if ($open.Count -gt 0) {
        $more = ''
        if ($open.Count -gt 1) { $more = " (and $($open.Count - 1) more)" }
        Write-Orders ("$($open[0])$more, $What, can still be changed by every user of the machine: they " +
                      'were given it by name.  To leave it as the folder it is in, as an administrator:') $orders
        return
    }
    if ($wide.Count -gt 0) {
        Write-Output "$Folder, $What, can be changed no more by every user of the machine."
    }
}

function Set-ReadOnlyFolder([string]$Folder, [string]$Says, [string]$Names, [string[]]$Own,
                            [string[]]$Wide) {
    # The groups of $Wide keep only the right to read the folder: true once
    # it is so.  Under the root of a disk each has two entries, one for the
    # folder and one for what is in it, and icacls /grant:r puts a third
    # beside them: the orders remove them first.
    $why = ''
    if (Test-FileServer $Folder) { $why = 'it is on a file server' }
    elseif (Test-Disk $Folder) { $why = 'it is a whole disk' }
    if ($why) {
        Write-Warning "$Says.  It is left as it is: $why.  Narrow it there, or install in another folder."
        return $false
    }
    if (-not $Names) { $why = "it is not ETAPE's" }
    elseif ($Names -ne '.') {                                   # a link: what it holds is not in it
        $others = @(Get-ChildItem -LiteralPath $Folder -Force |
                    Where-Object { $_.Name -notmatch $Names -and $_.FullName -notin $Own })
        if ($others.Count -gt 0) { $why = "it holds other files than ETAPE's ($($others[0].Name))" }
    }
    if ($why) {
        $orders = @(Get-Inheriting $Folder $Own | ForEach-Object { "icacls `"$_`" /inheritance:d /L /Q" })
        $orders += "icacls `"$Folder`" /inheritance:d /Q"
        $orders += "icacls `"$Folder`" /remove:g $(Join-Quoted @($Wide | ForEach-Object { "*$_" })) /Q"
        $orders += "icacls `"$Folder`" /grant $(Join-Quoted @($Wide | ForEach-Object { "*${_}:(OI)(CI)RX" })) /Q"
        Write-Orders ("$Says.  It is left as it is: $why.  To leave them only the right to read it, " +
                      'as an administrator:') $orders
        return $false
    }
    Protect-Inside $Folder $Own
    if (-not $PSCmdlet.ShouldProcess($Folder,
            "icacls /inheritance:d, and leave $(Get-GroupNames $Wide) only the right to read")) {
        return $false
    }
    & icacls.exe $Folder /inheritance:d /L /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls could not narrow the access of $Folder" }
    Remove-Access $Folder @($Wide + @(Get-WideAccess $Folder -ToChange) | Select-Object -Unique) -ButRead
    Set-Owner $Folder
    if (@(Get-WideAccess $Folder -ToChange).Count -gt 0) { throw "The access of $Folder could not be narrowed" }
    return $true
}

function Protect-FoldersAbove([string[]]$Folders, [string[]]$Own) {
    # Who can rename a folder that these are in puts one of their own in its
    # place while the server is stopped, with other programs or another
    # token; and who can remove a link that leads to one, the same.  Up to
    # the disk, whose root Windows does not let them change.
    $places = @()
    $links = @()
    $todo = @($Folders)
    for ($i = 0; $i -lt $todo.Count; $i++) {
        $up = $todo[$i]
        if (Test-FileServer $up) { continue }
        while ($up -and -not (Test-Disk $up) -and $up -notin $places) {
            $places += $up
            $link = Get-Link $up
            if ($link) {
                $links += $up
                if ($link.Target) { $todo += $link.Target }
            }
            $up = Split-Path -Parent $up
        }
    }
    $ours = @($places | Where-Object { $place = $_
                                       @($Own | Where-Object { $_ -eq $place -or (Test-In $_ $place) }).Count })
    foreach ($folder in ($places | Sort-Object Length -Descending)) {
        # These themselves were looked at, but not the link that one is.
        if ($folder -in $Folders -and $folder -notin $links) { continue }
        if (-not (Test-Path -LiteralPath $folder)) { continue }         # -WhatIf: it is not made
        try {
            $wide = @(Get-WideAccess $folder -ToRename)
            if ($wide.Count -eq 0) { continue }
            # Only ETAPE's (and its Python in one of ETAPE's), and each narrow
            # already: what every user can change still, they have files in.
            $known = $Own + $ours
            if ($folder -in $ours) { $known += $Folders }
            $narrow = @($known | Where-Object {
                (Test-Path -LiteralPath $_) -and
                ($WhatIfPreference -or @(Get-WideAccess $_ -ToChange).Count -eq 0) })
        } catch {
            Write-Warning "Who can rename $folder is not known: $($_.Exception.Message)"
            continue
        }
        $names = '(?!)'
        $what = 'that holds folders of ETAPE'
        $more = ', nor can they add anything to it'
        if ($folder -in $links) {
            $names = '.'
            $what = "that is a link to a folder of ETAPE's"
            $more = ''
        } elseif ($folder -notin $ours) { $what = 'that holds the Python of the task' }
        $says = "$folder, $what, can be renamed by every user of the machine " +
                "($(Get-GroupNames $wide)), who could put another in its place"
        if (Set-ReadOnlyFolder $folder $says $names $narrow $wide) {
            Write-Output "$folder, $what, can be renamed no more by every user of the machine$more."
        }
    }
}

function Protect-DataFolder([string]$Folder, [string]$Who, [string[]]$Own) {
    # The tapes, the users and the API token are for the system, the
    # administrators, who installs and the account.  A folder that every user
    # can read takes only those, with nothing inherited; unless it has
    # somebody else's files, who would lose them: that is only said.
    try { $wide = @(Get-WideAccess $Folder) } catch {
        Write-Warning "Who can read $Folder is not known: $($_.Exception.Message)"
        return
    }
    $says = "$Folder, with the tapes, the users and the API token,"
    $narrowed = $false
    $elsewhere = ''
    if (Test-FileServer $Folder) {
        $why = 'Who reads it is left as it is: it is on a file server'
        $elsewhere = 'To narrow it, narrow it there.'
    } elseif (Test-Disk $Folder) {
        $why = 'Who reads it is left as it is: it is a whole disk'
        $elsewhere = 'Give them a folder of their own in it.'
    }
    if ($wide.Count -gt 0) {
        $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $grants = @('*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', "*${me}:(OI)(CI)F",
                    "${Who}:(OI)(CI)M")
        if (-not $elsewhere) {
            $others = @(Get-ChildItem -LiteralPath $Folder -Force |
                        Where-Object { $_.Name -notmatch $DataNames -and $_.FullName -notin $Own })
            if ($others.Count -gt 0) {
                $why = "Who reads it is left as it is: it holds other files than ETAPE's ($($others[0].Name))"
            } else {
                if (-not $PSCmdlet.ShouldProcess($Folder,
                        "icacls /inheritance:r /grant:r $($grants -join ' ')")) { return }
                & icacls.exe $Folder /inheritance:r /grant:r @grants /Q | Out-Null
                if ($LASTEXITCODE -ne 0) { throw "icacls could not narrow the access of $Folder" }
                Set-Owner $Folder
                $wide = @(Get-WideAccess $Folder)
                $narrowed = $true
                $why = 'It takes nothing more from the folder it is in, but they were given it by name'
            }
        }
        if ($wide.Count -gt 0) {
            $says = "$says can be read by every user of the machine ($(Get-GroupNames $wide)).  $why."
            if ($elsewhere) {
                Write-Warning "$says  $elsewhere"
                return
            }
            Write-Orders "$says  To narrow it, as an administrator:" @(
                "icacls `"$Folder`" /inheritance:r /grant:r $(Join-Quoted $grants) /remove:g " +
                (Join-Quoted @($wide | ForEach-Object { "*$_" })) + ' /Q')
            return
        }
    }
    if ($elsewhere) { return }
    # A tape or a file with an entry of its own is not closed by its folder.
    try {
        $open = @(Get-OpenItems @(Get-ChildItem -LiteralPath $Folder -Recurse -Force) $ReadBits)
    } catch {
        Write-Warning "Who can read what is in $Folder is not known: $($_.Exception.Message)"
        return
    }
    if ($open.Count -gt 0) {
        $more = ''
        if ($open.Count -gt 1) { $more = " (and $($open.Count - 1) more)" }
        Write-Orders ("$($open[0])$more can be read by every user of the machine: they were given it by " +
                      'name.  To leave it as the folder it is in, as an administrator:') @(
            "icacls `"$Folder\*`" /reset /T /Q")
        return
    }
    if ($narrowed) {
        Write-Output ("$Folder can be read no more by every user of the machine: only by the system, the " +
                      "administrators, $env:USERNAME, $Who and whoever was given it by name.")
    }
}

function Get-TaskLine($Task) {
    # What -Install would need to make it again, whole: a table is cut at the
    # width of the window.
    return "account $($Task.Principal.UserId); $($Task.Actions[0].Execute) $($Task.Actions[0].Arguments)"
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
    $task = Get-AskedTask
    if (-not $task) { Write-Output "The task $TaskName is not installed."; return }
    if ($task.State -ne 'Running') { Write-Output "The task $TaskName is not running."; return }
    $stopFile = Get-StopFile $task
    if ($PSCmdlet.ShouldProcess($stopFile, 'write the stop file (the orderly stop)')) {
        Set-Content -LiteralPath $stopFile -Value 'stop' -Encoding ASCII
        Write-Output "Orderly stop asked; waiting up to $StopWaitSeconds s..."
        if (Wait-TaskEnd $StopWaitSeconds) {
            # The runner ends well too when it had to end the server at once.
            $console = Get-ConsoleFile $task
            $last = ''
            if ($console -and (Test-Path -LiteralPath $console)) {
                $last = @(Get-Content -LiteralPath $console -Tail 3) -join ' '
            }
            if ($last -match 'ENDED AT ONCE') {
                Write-Warning ('The server did not stop in order and was ended at once: its volumes are ' +
                               "recovered at the next start ($console).")
            } else { Write-Output 'The ETAPE tape server stopped.' }
            return
        }
        Write-Warning ("The server did not stop in $StopWaitSeconds s: the task is ended at once " +
                       '(its volumes are recovered at the next start).')
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction Stop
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
        $givenLogs = Get-FullFolder $LogDirectory
        $LogDirectory = Get-RealFolder $givenLogs
        if (-not $LogDirectory) { throw "The log folder $givenLogs is a disk: give a folder in it (-LogDirectory)" }
        if (Test-Path -LiteralPath $LogDirectory) {
            try {
                $others = @(Get-ChildItem -LiteralPath $LogDirectory -Force |
                            Where-Object { $_.Name -notmatch $LogNames })
            } catch {
                if (-not $WhatIfPreference) { throw }
                Write-Warning "What the log folder holds is not seen from here: $($_.Exception.Message)"
                $others = @()
            }
            if ($others.Count -gt 0) {
                throw ("The log folder $LogDirectory holds other files than ETAPE's (" +
                       $others[0].Name + '): give a folder of its own (-LogDirectory); its ' +
                       'access is narrowed to the system, the administrators and the account.')
            }
        }

        # The account.
        $user = $Account
        $password = $null
        $isLocalService = Test-LocalService $Account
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

        if (-not $isLocalService -and
            $PSCmdlet.ShouldProcess($user, 'see that it can log on as a batch job, and give it that right')) {
            Set-BatchLogon $user $password
        }

        # Its folders and rights.
        $grant = $user
        if ($isLocalService) { $grant = "*$LocalServiceSid" }
        if (-not (Test-Path -LiteralPath $LogDirectory)) {
            if ($PSCmdlet.ShouldProcess($LogDirectory, 'create the log folder')) {
                New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
            }
        }
        $given = @(Split-Path -Parent $Configuration) + @(Get-LibraryFolders $Configuration)
        foreach ($folder in $given) {
            if (-not (Test-Path -LiteralPath $folder -PathType Container)) {
                throw "Library folder not found: $folder (the server does not create it)"
            }
        }
        # Each as it was given and where its files are, if a link leads to it;
        # and where that link is, if another one leads there.
        $installation = Get-RealFolder $Root
        $dataFolders = @($given | ForEach-Object { Get-RealFolder $_ } | Select-Object -Unique)
        $asGiven = @($Root, $givenLogs) + $given
        $between = @($asGiven | Where-Object { -not (Test-Disk $_) } | ForEach-Object {
            $up = Get-RealFolder (Split-Path -Parent $_) 3>$null
            if ($up) { [IO.Path]::Combine($up, (Split-Path -Leaf $_)) } })
        $folders = @($asGiven + $between + @($installation, $LogDirectory) + $dataFolders |
                     Where-Object { $_ } | Select-Object -Unique)
        $name = Split-Path -Leaf $Configuration
        $own = $folders + @(@($given[0], (Get-RealFolder $given[0] 3>$null)) | Where-Object { $_ } |
                            Select-Object -Unique | ForEach-Object { "$_\$name"; "$_\$name.prev" })
        foreach ($folder in $dataFolders) {
            Grant-Folder $folder $grant 'M'
            Protect-DataFolder $folder $grant $own
        }
        Protect-LogFolder $LogDirectory $grant
        if ($installation) {
            # Read first: with it, a folder that was moved here takes what the
            # one it is in gives, and that is what has to be looked at.
            # A folder of the programs is not closed as the data, even with the
            # configuration in it.
            $programs = @($ProgramParts.Values | ForEach-Object { $_ } |
                          ForEach-Object { Join-Path $installation $_ })
            $apart = @($own | Where-Object { $_ -notin $programs })
            Protect-Inside $installation $apart
            Grant-Folder $installation $grant 'RX'
            Protect-ProgramFolder $installation 'with the programs of ETAPE' $ProgramNames $apart
        }
        $pythonFolder = Split-Path -Parent $pythonPath
        Protect-ProgramFolder $pythonFolder 'with the Python of the task' '' @()
        Protect-FoldersAbove @($folders + $pythonFolder) $folders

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
                $principal = New-ScheduledTaskPrincipal -UserId $LocalServiceSid -LogonType ServiceAccount `
                    -RunLevel Limited
                Register-ScheduledTask -TaskName $TaskName -Description $description -Action $action `
                    -Trigger $trigger -Settings $settings -Principal $principal `
                    -ErrorAction Stop | Out-Null
            } else {
                Register-ScheduledTask -TaskName $TaskName -Description $description -Action $action `
                    -Trigger $trigger -Settings $settings -User $user -Password $password `
                    -RunLevel Limited -ErrorAction Stop | Out-Null
            }
            $password = $null
            Write-Output "Task '$TaskName' registered: at boot, as $user."
            Write-Output "  Console (events, start errors): $consoleLog"
            Write-Output "  Log: $serverLog (rotated at $LogMaxBytes bytes, $LogBackups kept)"
            if (-not $NoStart) {
                Start-EtapeTask
                Write-Output "The task was started.  Check that it serves: $(Get-HealthOrder $ServerArguments)"
            }
        }
    }
    'Start' {
        if (-not (Get-AskedTask)) { throw "The task $TaskName is not installed" }
        Start-EtapeTask
        Write-Output "Task '$TaskName' started."
    }
    'Stop' {
        Stop-EtapeTask
    }
    'Uninstall' {
        $task = Get-AskedTask
        if (-not $task) { Write-Output "The task $TaskName is not installed."; return }
        Stop-EtapeTask
        Write-Output "It was registered with: $(Get-TaskLine $task)"
        if ($PSCmdlet.ShouldProcess($TaskName, 'remove the task')) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
            Write-Output ("Task '$TaskName' removed.  The account, the logs, the configuration " +
                          'and the tapes stay.  To remove the account (if no other ' +
                          "installation uses it): Remove-LocalUser -Name etape (or its name).")
        }
    }
    default {
        $task = Get-AskedTask
        if (-not $task) { Write-Output "The task $TaskName is not installed."; return }
        $info = Get-ScheduledTaskInfo -TaskName $TaskName
        Write-Output ("Task '{0}': {1}; last run {2}, last result {3}" -f $TaskName, $task.State,
                      $info.LastRunTime, $info.LastTaskResult)
        Write-Output "It is registered with: $(Get-TaskLine $task)"
        $console = Get-ConsoleFile $task
        if ($console -and (Test-Path -LiteralPath $console)) {
            Write-Output "End of $console :"
            Get-Content -LiteralPath $console -Tail 10
        }
    }
}
