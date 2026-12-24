#requires -Version 5.1
[CmdletBinding(DefaultParameterSetName='Release')]
param(
    [Parameter(ParameterSetName='Offline',Mandatory=$true)][string]$ArchivePath,
    [Parameter(ParameterSetName='Offline',Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256,
    [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA 'Programs\BackdropCraft'),
    [string]$ShortcutDirectory = [Environment]::GetFolderPath('DesktopDirectory'),
    [switch]$InstallRuntime,
    [switch]$NoLaunch
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (![Environment]::Is64BitProcess -or [Environment]::OSVersion.Version.Major -lt 10 -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw '请使用 Windows 10/11 x64 的 64 位 PowerShell。'
}
function Test-BackdropRuntime {
    $key = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    foreach ($base in @('HKCU:\SOFTWARE', 'HKLM:\SOFTWARE\WOW6432Node', 'HKLM:\SOFTWARE')) {
        $v = Get-ItemPropertyValue -LiteralPath (Join-Path $base $key) -Name pv -ErrorAction SilentlyContinue
        if ($v -and [version]$v -gt [version]'0.0.0.0') { return $true }
    }
    return $false
}
function Get-BackdropFile([string]$Url,[string]$Destination) {
    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing -TimeoutSec 600
}
function Confirm-BackdropDirectory([string]$Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Container)) { throw "找不到目录 $Path" }
    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "请使用本机普通目录 $Path"
    }
}
function Confirm-BackdropApp([string]$Dir) {
    Confirm-BackdropDirectory $Dir
    foreach ($file in @('BackdropCraft.exe','_internal\frontend\dist\index.html','_internal\desktop\BackdropCraft.Window.exe','_internal\desktop\WebView2Loader.dll')) {
        if (!(Test-Path -LiteralPath (Join-Path $Dir $file) -PathType Leaf)) { throw "缺少桌面版文件 $file" }
    }
    $build = Get-Content -LiteralPath (Join-Path $Dir 'BUILD-MANIFEST.json') -Encoding UTF8 -Raw | ConvertFrom-Json
    if ($build.target -ne 'windows-x64' -or !$build.desktop_host -or $build.app_version -notmatch '^\d+\.\d+\.\d+([.-][a-z0-9]+)*$') {
        throw '该发布包不支持 Windows x64 独立窗口。'
    }
    return $build.app_version
}

$root = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
if (!(Test-Path -LiteralPath $root)) { [void][IO.Directory]::CreateDirectory($root) }
Confirm-BackdropDirectory $root
if (!$ShortcutDirectory -or !(Test-Path -LiteralPath $ShortcutDirectory -PathType Container)) {
    throw '桌面不可用，请通过 -ShortcutDirectory 指定放置快捷方式的目录。'
}
$stage = Join-Path $root ('.staging-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $stage)
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    if ($PSCmdlet.ParameterSetName -eq 'Release') {
        $baseUrl = 'https://github.com/pengd215/BackdropCraft/releases/latest/download/BackdropCraft-windows-x64.zip'
        $ArchivePath = Join-Path $stage 'download.zip'
        $digest = Join-Path $stage 'download.sha256'
        Write-Host '正在读取 GitHub 最新稳定版…'
        try {
            Get-BackdropFile ($baseUrl + '.sha256') $digest
            $Sha256 = (Get-Content -LiteralPath $digest -Raw).Trim()
            if ($Sha256 -notmatch '^[a-fA-F0-9]{64}$') { throw '无效的 SHA256 文件。' }
            Get-BackdropFile $baseUrl $ArchivePath
        } catch {
            throw "未能取得独立窗口版，请检查 GitHub 连接和最新 Release 的两个附件。$($_.Exception.Message)"
        }
    }
    $ArchivePath = (Resolve-Path -LiteralPath $ArchivePath).Path
    if ((Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash -ne $Sha256) {
        throw '安装包校验失败，已停止。请重新下载同一版本的 ZIP 和校验文件。'
    }
    if (!(Test-BackdropRuntime)) {
        if (!$InstallRuntime) { throw '缺少 WebView2 Runtime。允许安装此依赖后，添加 -InstallRuntime 重试。' }
        $setup = Join-Path $stage 'MicrosoftEdgeWebview2Setup.exe'
        Get-BackdropFile 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' $setup
        $sig = Get-AuthenticodeSignature -LiteralPath $setup
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '(^|, )CN=Microsoft Corporation(,|$)') { throw 'Microsoft 安装程序签名验证失败。' }
        $proc = Start-Process -FilePath $setup -ArgumentList '/silent','/install' -Wait -PassThru -WindowStyle Hidden
        if ($proc.ExitCode -ne 0 -or !(Test-BackdropRuntime)) { throw 'WebView2 安装未完成。' }
    }
    Write-Host '正在解压并检查 BackdropCraft 桌面版…'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $unpack = Join-Path $stage 'expanded'
    [IO.Compression.ZipFile]::ExtractToDirectory($ArchivePath,$unpack)
    $app = Join-Path $unpack 'BackdropCraft'
    $version = Confirm-BackdropApp $app
    $target = Join-Path $root ($version + '-' + $Sha256.Substring(0,12).ToLowerInvariant())
    if ((Split-Path -Parent $target) -ne $root -or !(Resolve-Path -LiteralPath $app).Path.StartsWith($stage + '\',[StringComparison]::OrdinalIgnoreCase)) {
        throw '安装目录异常。'
    }
    if (Test-Path -LiteralPath $target) {
        $installed = Confirm-BackdropApp $target
        if ($installed -ne $version) { throw '安装目录已有不同版本。' }
        foreach ($item in Get-ChildItem -LiteralPath $app -File -Recurse -Force) {
            $local = Join-Path $target $item.FullName.Substring($app.Length+1)
            if (!(Test-Path -LiteralPath $local -PathType Leaf) -or ((Get-FileHash -LiteralPath $local).Hash -ne (Get-FileHash -LiteralPath $item.FullName).Hash)) {
                throw "已安装文件与发布包不一致，请检查 $local"
            }
        }
    } else {
        Move-Item -LiteralPath $app -Destination $target
    }
    $exe = Join-Path $target 'BackdropCraft.exe'
    $link = Join-Path $ShortcutDirectory 'BackdropCraft.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($link)
    if ((Test-Path -LiteralPath $link) -and (!$shortcut.TargetPath.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase) -or (Split-Path -Leaf $shortcut.TargetPath) -ne 'BackdropCraft.exe')) {
        throw '已有其他同名快捷方式。请保留该文件并指定不同的 -ShortcutDirectory。'
    }
    $shortcut.TargetPath = $exe
    $shortcut.Arguments = ''
    $shortcut.Description = 'BackdropCraft'
    $shortcut.WorkingDirectory = $target
    $shortcut.IconLocation = "$exe,0"
    $shortcut.Save()
    Write-Host "BackdropCraft $version 已就绪。快捷方式位于 $link"
    if (!$NoLaunch) {
        $others = @(Get-Process -Name BackdropCraft -ErrorAction SilentlyContinue | Where-Object { $_.Path -ne $exe })
        if ($others.Count) {
            Write-Warning '旧版正在运行。请完成任务并退出旧版后，双击桌面「BackdropCraft」。'
        } else {
            Start-Process -FilePath $exe -WorkingDirectory $target -WindowStyle Hidden
        }
    }
    [pscustomobject]@{Version=$version; Executable=$exe; Shortcut=$link}
} finally {
    # Only our own GUID directory is disposable. Keep installed versions and user data.
    if (Test-Path -LiteralPath $stage) {
        $absolute = (Resolve-Path -LiteralPath $stage).Path
        if ((Split-Path -Parent $absolute) -eq $root -and (Split-Path -Leaf $absolute) -match '^\.staging-[0-9a-f]{32}$' -and !((Get-Item -LiteralPath $absolute -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Remove-Item -LiteralPath $absolute -Force -Recurse
        }
    }
}
