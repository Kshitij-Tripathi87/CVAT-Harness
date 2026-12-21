# Run as the identity authorized to use the publisher's code-signing key.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$Thumbprint,
    [Parameter(Mandatory)][uri]$TimestampUrl
)
$ErrorActionPreference = 'Stop'
if ($TimestampUrl.Scheme -ne 'https') { throw 'Use the publisher-approved HTTPS timestamp service.' }
$signTool = (Get-Command signtool.exe -ErrorAction Stop).Source
$iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'
$csc = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
function Sign-AndCheck([string]$File) {
    & $signTool sign /s My /sha1 $Thumbprint /fd SHA256 /tr $TimestampUrl.AbsoluteUri /td SHA256 $File
    if ($LASTEXITCODE -ne 0) { throw "Signing failed for $File" }
    & $signTool verify /pa /tw $File
    if ($LASTEXITCODE -ne 0) { throw "Verification failed for $File" }
    $sig = Get-AuthenticodeSignature -LiteralPath $File
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Thumbprint -ne $Thumbprint -or !$sig.TimeStamperCertificate) {
        throw "Unexpected publisher, signature or timestamp for $File"
    }
}
Push-Location $PSScriptRoot
try {
    & $csc /nologo /target:winexe /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll "/reference:$env:WINDIR/Microsoft.NET/assembly/GAC_MSIL/System.Speech/v4.0_4.0.0.0__31bf3856ad364e35/System.Speech.dll" Companion.cs ReviewDialog.cs
    if ($LASTEXITCODE) { throw 'Tray compilation failed' }
    Sign-AndCheck '.\Companion.exe'
    # A fresh staging directory prevents an old artifact being reported on failure.
    $stage = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
    New-Item -Type Directory $stage | Out-Null
    & $iscc "/O$stage" companion.iss
    if ($LASTEXITCODE) { throw 'Installer compilation failed' }
    $installer = Join-Path $stage 'CVAT-Harness-Inspection-Setup.exe'
    Sign-AndCheck $installer
    Get-FileHash -Algorithm SHA256 -LiteralPath $installer | Format-List Path,Hash
} finally {
    Pop-Location
}
