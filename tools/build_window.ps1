param(
    [Parameter(Mandatory=$true)][string]$Sdk,
    [Parameter(Mandatory=$true)][string]$Output
)
$ErrorActionPreference = 'Stop'
$env:PSModulePath = (Join-Path $PSHOME 'Modules') + ';' + $env:PSModulePath
$hash = 'EF128016DD1E51C59178C827ED5B8AA3322C57AFA8675D930F8109505542AD74'
if ((Get-FileHash -LiteralPath $Sdk -Algorithm SHA256).Hash -ne $hash) {
    throw 'Expected Microsoft.Web.WebView2 1.0.2903.40. Check the SDK checksum.'
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'Missing .NET Framework x64 compiler.' }
if (Test-Path -LiteralPath $Output) { throw 'Use a new output directory.' }
$target = (New-Item -ItemType Directory -Path $Output).FullName
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $Sdk).Path)
try {
    foreach ($file in @('lib/net462/Microsoft.Web.WebView2.Core.dll',
                         'lib/net462/Microsoft.Web.WebView2.WinForms.dll',
                         'build/native/x64/WebView2Loader.dll', 'LICENSE.txt', 'NOTICE.txt')) {
        $entry = $archive.GetEntry($file)
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $target $entry.Name))
    }
} finally { $archive.Dispose() }
$icon = Join-Path $PSScriptRoot '..\src\backdropcraft\assets\backdropcraft.ico'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /win32icon:"$icon" /out:"$target\BackdropCraft.Window.exe" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:"$target\Microsoft.Web.WebView2.Core.dll" /reference:"$target\Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\WorkbenchWindow.cs"
if ($LASTEXITCODE) { throw 'Could not build the desktop window.' }
