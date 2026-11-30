param([switch]$ShowRoute, [switch]$ShowResolver, [switch]$LiveTest, [string]$Endpoint = 'ws://127.0.0.1:8127')
$ErrorActionPreference = 'Stop'
$privateDir = Join-Path $PSScriptRoot '../../work'
New-Item -Force -ItemType Directory -Path $privateDir | Out-Null
$speechFile = Join-Path $privateDir 'sarvam-key.dpapi'
$routeFile = Join-Path $privateDir 'scheme-route.dpapi'
$twilioFile = Join-Path $privateDir 'twilio-token.dpapi'
$twilioAccount = Join-Path $privateDir 'twilio-account.txt'
$twilioSender = Join-Path $privateDir 'twilio-from.txt'
$verifyFile = Join-Path $privateDir 'twilio-verify-service.txt'
if (-not $env:TWILIO_VERIFY_SERVICE_SID -and (Test-Path -LiteralPath $verifyFile)) {
    $env:TWILIO_VERIFY_SERVICE_SID = (Get-Content -Raw -LiteralPath $verifyFile).Trim()
}
$trialRoutes = Join-Path $privateDir 'twilio-trial-routes.json'
if (-not $env:TWILIO_TRIAL_ROUTES_FILE -and (Test-Path -LiteralPath $trialRoutes)) {
    $env:TWILIO_TRIAL_ROUTES_FILE = (Resolve-Path -LiteralPath $trialRoutes).Path
}
function Read-PrivateValue($path) {
    $value = Get-Content -Raw -LiteralPath $path | ConvertTo-SecureString
    return [System.Net.NetworkCredential]::new('', $value).Password
}
if (-not $env:SARVAM_API_KEY) {
    if (-not (Test-Path -LiteralPath $speechFile)) {
        Read-Host 'Sarvam API key' -AsSecureString | ConvertFrom-SecureString | Set-Content -NoNewline -LiteralPath $speechFile
    }
    $env:SARVAM_API_KEY = Read-PrivateValue $speechFile
}
if (-not $env:SCHEME_LINE_TOKEN) {
    if (-not (Test-Path -LiteralPath $routeFile)) {
        $newToken = (python -c "import secrets; print(secrets.token_urlsafe(36))").Trim()
        ConvertTo-SecureString $newToken -AsPlainText -Force | ConvertFrom-SecureString | Set-Content -NoNewline -LiteralPath $routeFile
    }
    $env:SCHEME_LINE_TOKEN = Read-PrivateValue $routeFile
}
$publicEndpoint = [uri]$Endpoint
if (-not $env:TWILIO_FROM_NUMBER -and (Test-Path -LiteralPath $twilioSender)) {
    $env:TWILIO_FROM_NUMBER = (Get-Content -Raw -LiteralPath $twilioSender).Trim()
}
$env:SCHEME_CALLBACK_DB = Join-Path (Resolve-Path $privateDir).Path 'callbacks.sqlite3'
if (-not $env:CALLBACK_SITE_ORIGIN) {
    $env:CALLBACK_SITE_ORIGIN = 'https://saras-ai-india.netlify.app'
}
if (-not $env:TWILIO_AUTH_TOKEN -and (Test-Path -LiteralPath $twilioFile)) {
    $env:TWILIO_AUTH_TOKEN = Read-PrivateValue $twilioFile
}
if (-not $env:TWILIO_ACCOUNT_SID -and (Test-Path -LiteralPath $twilioAccount)) {
    $env:TWILIO_ACCOUNT_SID = (Get-Content -Raw -LiteralPath $twilioAccount).Trim()
}
if ($publicEndpoint.Scheme -eq 'wss') {
    $env:SCHEME_PUBLIC_WSS_ORIGIN = $publicEndpoint.GetLeftPart([UriPartial]::Authority)
}
if ($ShowResolver) {
    if ($publicEndpoint.Scheme -ne 'wss') { throw 'Specify the public wss:// endpoint.' }
    $signer = [Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($env:SCHEME_LINE_TOKEN))
    try {
        $digest = $signer.ComputeHash([Text.Encoding]::UTF8.GetBytes('exotel-resolver-v1'))
        $resolverKey = [BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
        $uri = [UriBuilder]::new($publicEndpoint)
        $uri.Scheme = 'https'
        $uri.Path = "/carrier/resolve/$resolverKey"
        Write-Output $uri.Uri.AbsoluteUri
    } finally { $signer.Dispose() }
    return
}
if ($ShowRoute) {
    $uri = [UriBuilder]::new($Endpoint)
    $uri.UserName = 'scheme'
    $uri.Password = $env:SCHEME_LINE_TOKEN
    $uri.Path = '/calls'
    Write-Output $uri.Uri.AbsoluteUri
    return
}
Push-Location -LiteralPath $PSScriptRoot
try {
    if ($LiveTest) {
        python smoke_phone.py $Endpoint
    } else {
        python -m uvicorn server:app --host 127.0.0.1 --port 8127 --no-access-log --ws-max-size 150000 --ws websockets
    }
    if ($LASTEXITCODE -ne 0) { throw "Saras AI process failed." }
} finally {
    Pop-Location
}

