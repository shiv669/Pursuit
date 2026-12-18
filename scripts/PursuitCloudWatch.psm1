function New-PursuitLogsQueryRequest {
    param([string]$EventId, [long]$StartTime, [long]$EndTime)
    if ($EventId -notmatch '^pursuit-live-[a-f0-9]{12}$') {
        throw 'EventId must match the sanitized synthetic pursuit-live identifier format.'
    }
    if ($StartTime -le 0 -or $EndTime -le $StartTime) { throw 'Query time range is invalid.' }
    $query = 'fields @timestamp, request_id, component, http_status, outcome, reason_code, revision, required_approval_count, valid_approval_count, reconsideration_count, changed_commitment_count, command_key_hash, workflow_status, duration_ms | filter event_id = "' + $EventId + '" | sort @timestamp asc'
    return @{logGroupName='/aws/lambda/pursuit-dev-api'; startTime=$StartTime; endTime=$EndTime; queryString=$query}
}

function Write-PursuitCliInputFile {
    param([hashtable]$InputObject, [string]$Path)
    $json = ConvertTo-Json -InputObject $InputObject -Depth 8 -Compress
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $json, $utf8)
}

function Get-PursuitCliFailureCategory {
    param([string]$OutputText)
    if ($OutputText -match 'MalformedQueryException') { return 'CloudWatch rejected the Logs Insights query syntax.' }
    if ($OutputText -match 'AccessDenied|AccessDeniedException|UnauthorizedOperation') { return 'AWS identity lacks permission for this CloudWatch operation.' }
    if ($OutputText -match 'ExpiredToken|InvalidClientTokenId|UnrecognizedClientException') { return 'AWS CLI session credentials are expired or invalid.' }
    if ($OutputText -match 'ProxyConnectionError|Could not connect to the endpoint|Connect timeout|Read timeout|Name or service not known') { return 'AWS CLI could not reach the configured AWS endpoint.' }
    return 'AWS CLI operation failed; response details are withheld.'
}

function Wait-PursuitLogsQuery {
    param([scriptblock]$Poll, [scriptblock]$Delay, [ValidateRange(1,120)][int]$MaxPolls=20)
    for ($attempt=0; $attempt -lt $MaxPolls; $attempt++) {
        & $Delay
        $result = & $Poll
        if ($result.status -eq 'Complete') { return $result }
        if ($result.status -in @('Failed','Cancelled','Timeout','Unknown')) {
            throw "CloudWatch query stopped with status $($result.status)."
        }
    }
    throw 'CloudWatch query did not complete within its bounded polling window.'
}

Export-ModuleMember -Function New-PursuitLogsQueryRequest,Write-PursuitCliInputFile,Get-PursuitCliFailureCategory,Wait-PursuitLogsQuery
