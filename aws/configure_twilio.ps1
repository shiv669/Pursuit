param(
    [string]$Region = 'ap-southeast-2',
    [string]$ParameterName = '/pursuit/dev/twilio'
)
$ErrorActionPreference = 'Stop'
if ($Region -ne 'ap-southeast-2') { throw 'Pursuit Twilio configuration is restricted to ap-southeast-2.' }
if ($ParameterName -notmatch '^/pursuit/[A-Za-z0-9/_-]{1,100}$') { throw 'ParameterName must remain under the /pursuit/ namespace.' }
$aws = (Get-Command aws -ErrorAction Stop).Source
$accountSid = Read-Host 'Twilio Account SID'
$tokenSecure = Read-Host 'Twilio Auth Token' -AsSecureString
$from = Read-Host 'Twilio WhatsApp sender (example: whatsapp:+14155238886)'
if ($accountSid -notmatch '^AC[0-9a-fA-F]{32}$' -or $from -notmatch '^whatsapp:\+[1-9][0-9]{7,14}$') {
    throw 'Twilio Account SID or WhatsApp sender format is invalid.'
}
$pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($tokenSecure)
$directory = Join-Path $env:TEMP ('pursuit-twilio-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $directory | Out-Null
$file = Join-Path $directory 'parameter.json'
try {
    $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
    if ([string]::IsNullOrWhiteSpace($token)) { throw 'Twilio Auth Token is required.' }
    $lookupKey = $null
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $existingRaw = & $aws ssm get-parameter --name $ParameterName --with-decryption --region $Region --no-cli-pager --output json --cli-connect-timeout 5 --cli-read-timeout 15 2>&1
        $lookupExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($lookupExit -eq 0) {
        try {
            $storedConfig = ($existingRaw | ConvertFrom-Json).Parameter.Value | ConvertFrom-Json
            $lookupKey = $storedConfig.phone_lookup_key
            if ([string]::IsNullOrWhiteSpace($lookupKey)) { throw 'The existing parameter has no lookup key.' }
        } catch {
            throw 'Existing Twilio configuration could not be read safely; refusing to replace its phone lookup key.'
        }
    } elseif (($existingRaw | Out-String) -notmatch 'ParameterNotFound') {
        throw 'Could not establish whether the existing secure parameter can be reused.'
    }
    if (-not $lookupKey) {
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        $bytes = New-Object byte[] 32; $rng.GetBytes($bytes); $rng.Dispose()
        $lookupKey = [Convert]::ToBase64String($bytes)
    }
    $value = @{ account_sid=$accountSid; auth_token=$token; whatsapp_from=$from; phone_lookup_key=$lookupKey } | ConvertTo-Json -Compress
    $request = @{ Name=$ParameterName; Type='SecureString'; Value=$value; Overwrite=$true; Tier='Standard' } | ConvertTo-Json -Compress
    $acl = Get-Acl -LiteralPath $directory
    $acl.SetAccessRuleProtection($true, $false)
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $rule = New-Object Security.AccessControl.FileSystemAccessRule($identity,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
    $acl.SetAccessRule($rule); Set-Acl -LiteralPath $directory -AclObject $acl
    [IO.File]::WriteAllText($file, $request, (New-Object Text.UTF8Encoding($false)))
    $result = & $aws ssm put-parameter --cli-input-json "file://$file" --region $Region --no-cli-pager --output json --cli-connect-timeout 5 --cli-read-timeout 20 2>&1
    if ($LASTEXITCODE -ne 0) { throw "SSM write failed (exit $LASTEXITCODE); inspect the AWS CLI error without exposing secure parameter contents." }
    Write-Output "Twilio credentials stored as SecureString parameter $ParameterName in $Region."
} finally {
    if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
    Remove-Item -LiteralPath $directory -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Variable token,value,request,result -ErrorAction SilentlyContinue
}

