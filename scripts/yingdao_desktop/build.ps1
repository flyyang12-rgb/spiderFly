[CmdletBinding()]
param([switch]$TestOnly)

$ErrorActionPreference='Stop'
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { $compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
$root=Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$outDir=Join-Path $root 'release\yingdao-desktop'
[void][IO.Directory]::CreateDirectory($outDir)
$flags=@('/nologo','/platform:anycpu','/optimize+','/codepage:65001','/r:System.ServiceProcess.dll',
         '/r:System.Web.Extensions.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:Microsoft.CSharp.dll',
         (Join-Path $PSScriptRoot 'Network.cs'),(Join-Path $PSScriptRoot 'Setup.cs'))
if ($TestOnly) {
    $test=Join-Path $outDir 'CheckSetup.exe'
    & $compiler '/target:exe' '/main:SpiderFly.Yingdao.CheckSetup' "/out:$test" @flags (Join-Path $PSScriptRoot 'CheckSetup.cs')
    if($LASTEXITCODE -ne 0) {throw 'Test build failed'}
    & $test
    if($LASTEXITCODE -ne 0) {throw 'Setup test failed'}
    return
}
$file=Join-Path $outDir 'SpiderFly-Yingdao.exe'
& $compiler '/target:winexe' "/out:$file" "/win32manifest:$PSScriptRoot\Setup.manifest" @flags
if($LASTEXITCODE -ne 0) { throw 'Setup build failed' }
Get-FileHash -LiteralPath $file
