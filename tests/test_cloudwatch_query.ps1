$module = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts\PursuitCloudWatch.psm1'
$collector = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts\query_acceptance_logs.ps1'
Import-Module $module -Force

Describe 'Pursuit CloudWatch query contract' {
    It 'preserves a hyphenated event identifier in the JSON request' {
        $event = 'pursuit-live-55c5d78924fd'
        $request = New-PursuitLogsQueryRequest -EventId $event -StartTime 100 -EndTime 200
        $file = Join-Path $env:TEMP ([Guid]::NewGuid().ToString('N') + '.json')
        try {
            Write-PursuitCliInputFile -InputObject $request -Path $file
            $decoded = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
            $decoded.queryString | Should Match ([regex]::Escape('filter event_id = "' + $event + '"'))
            $decoded.logGroupName | Should Be '/aws/lambda/pursuit-dev-api'
        } finally { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
    }

    It 'uses AWS CLI JSON input instead of a native query-string argument' {
        $text = Get-Content -LiteralPath $collector -Raw
        $text | Should Match "--cli-input-json"
        $text | Should Not Match "'--query-string'"
    }

    It 'rejects malformed and non-synthetic event identifiers' {
        { New-PursuitLogsQueryRequest -EventId 'other-event' -StartTime 100 -EndTime 200 } | Should Throw
        { New-PursuitLogsQueryRequest -EventId 'pursuit-live-55c5d78924fd" | fields @message' -StartTime 100 -EndTime 200 } | Should Throw
    }

    It 'surfaces terminal query failure' {
        $message = ''
        try { Wait-PursuitLogsQuery -MaxPolls 2 -Delay {} -Poll { @{status='Failed'} } }
        catch { $message = $_.Exception.Message }
        $message | Should Be 'CloudWatch query stopped with status Failed.'
    }

    It 'classifies CLI failures without emitting raw AWS output' {
        (Get-PursuitCliFailureCategory 'An error occurred (AccessDeniedException)') | Should Be 'AWS identity lacks permission for this CloudWatch operation.'
        (Get-PursuitCliFailureCategory 'ProxyConnectionError: secret endpoint details') | Should Be 'AWS CLI could not reach the configured AWS endpoint.'
        (Get-PursuitCliFailureCategory 'MalformedQueryException at position 342') | Should Be 'CloudWatch rejected the Logs Insights query syntax.'
    }

    It 'stops after bounded polling when the query remains running' {
        $counter = @{value=0}
        $message = ''
        try { Wait-PursuitLogsQuery -MaxPolls 2 -Delay {} -Poll { $counter.value++; @{status='Running'} } }
        catch { $message = $_.Exception.Message }
        $message | Should Be 'CloudWatch query did not complete within its bounded polling window.'
        $counter.value | Should Be 2
    }
}
