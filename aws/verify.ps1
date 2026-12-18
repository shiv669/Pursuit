param(
    [string]$Region = 'ap-southeast-2',
    [string]$TableName = 'pursuit-dev-state',
    [string]$FunctionName = 'pursuit-dev-command',
    [int]$TimeoutSeconds = 20,
    [switch]$RequireExpiryWorkflow
)
$ErrorActionPreference = 'Stop'
$aws = (Get-Command aws -ErrorAction Stop).Source
$runId = [Guid]::NewGuid().ToString('N').Substring(0, 12)
$eventId = "pursuit-verify-$runId"
$root = Split-Path -Parent $PSScriptRoot
$work = Join-Path $env:TEMP "pursuit-verify-$runId"
New-Item -ItemType Directory -Path $work | Out-Null
$results = [System.Collections.Generic.List[object]]::new()
$script:currentCommand = 'AWS verifier initialization'
$script:lastCliExitCode = $null

function Write-Utf8NoBom([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, [System.Text.UTF8Encoding]::new($false))
}
function Assert($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}
function Invoke-Lambda([string]$CallEventId, [string]$CommandId, $Command, [switch]$ReadOnly, [switch]$AllowFunctionError) {
    $request = if ($ReadOnly) { @{ event_id = $CallEventId; type = 'read_event' } }
        else { @{ event_id = $CallEventId; command_id = $CommandId; command = $Command } }
    $tag = [Guid]::NewGuid().ToString('N')
    $inFile = Join-Path $work "$tag.request.json"
    $outFile = Join-Path $work "$tag.response.json"
    Write-Utf8NoBom $inFile ($request | ConvertTo-Json -Depth 40 -Compress)
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $attempt = 0
    do {
        $script:currentCommand = "aws lambda invoke - event_id=$CallEventId command_id=$CommandId"
        $cliOutput = & $aws lambda invoke --function-name $FunctionName --region $Region --no-cli-pager `
            --cli-connect-timeout 5 --cli-read-timeout $TimeoutSeconds --cli-binary-format raw-in-base64-out `
            --payload "fileb://$inFile" $outFile 2>&1
        $exitCode = $LASTEXITCODE
        $script:lastCliExitCode = $exitCode
        $cliMessage = $cliOutput | Out-String
        if ($exitCode -eq 0 -or $attempt -ge 2 -or $cliMessage -notmatch 'Throttl|TooManyRequests|ServiceUnavailable|Could not connect|ConnectTimeout|ReadTimeout|EndpointConnectionError|ECONNRESET') { break }
        $attempt++
        Start-Sleep -Seconds 1
    } while ($true)
    $timer.Stop()
    Assert ($exitCode -eq 0) "Lambda CLI failed ($exitCode) after $($attempt + 1) attempt(s): $cliMessage"
    $metadata = (($cliOutput | Out-String) | ConvertFrom-Json)
    Assert ([int]$metadata.StatusCode -eq 200) "Lambda Invoke API returned HTTP status $($metadata.StatusCode)."
    $body = if (Test-Path -LiteralPath $outFile) { Get-Content -LiteralPath $outFile -Raw | ConvertFrom-Json } else { $null }
    $row = [pscustomobject]@{ event_id = $CallEventId; command_id = $CommandId; function_error = [bool]$metadata.FunctionError; status = $body.status; elapsed_ms = $timer.ElapsedMilliseconds }
    $results.Add($row)
    if ($metadata.FunctionError -and -not $AllowFunctionError) {
        throw "Lambda handler failed: $($body.errorMessage) ($($body.errorType))"
    }
    return [pscustomobject]@{ metadata = $metadata; body = $body; output = $cliOutput; elapsed_ms = $timer.ElapsedMilliseconds }
}
function TupleValues($Value) {
    if ($null -eq $Value) { return @() }
    $tuple = $Value.PSObject.Properties['$tuple']
    if ($tuple) { return @($tuple.Value) }
    return @($Value)
}
function MakeActivity([string]$Name, [int]$Duration, [int]$Start, [int]$End, [string]$State = 'ACCEPTED', [string[]]$Deps = @(), [string[]]$Resources = @()) {
    $depValue = @{ '$tuple' = @($Deps) }
    $resourceValue = @{ '$tuple' = @($Resources) }
    return @{ '$type'='Activity'; name=$Name; duration=$Duration; start=$Start; window=@{'$tuple'=@($Start,$End)};
        state=@{'$enum'='State';value=$State}; deps=$depValue; resources=$resourceValue; alternatives=@{'$tuple'=@()};
        consent_to_move=$true; change_prohibited=$false }
}
function MakeEvent {
    return @{ '$type'='Event'; name='Synthetic winter wedding verification';
        activities=@{'$tuple'=@(
            (MakeActivity 'arrival' 10 0 60),
            (MakeActivity 'portraits' 10 10 70 'ACCEPTED' @('arrival') @('photographer')),
            (MakeActivity 'ceremony' 10 20 80 'ACCEPTED' @('portraits')),
            (MakeActivity 'dinner' 20 40 60 'STARTED' @() @('kitchen'))
        )}; resource_windows=@{'$tuple'=@(
            @{ '$tuple'=@('photographer',0,70) },
            @{ '$tuple'=@('kitchen',40,60) }
        )}; disruption=$null; observed_starts=@{'$tuple'=@()}; affected_activities=@{'$tuple'=@()} }
}

try {
    $script:currentCommand = 'aws sts get-caller-identity'
    $identityText = & $aws sts get-caller-identity --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 15 --output json 2>&1
    $identityExit = $LASTEXITCODE
    $script:lastCliExitCode = $identityExit
    Assert ($identityExit -eq 0) "AWS identity check failed ($identityExit): $($identityText | Out-String)"
    $identity = (($identityText | Out-String) | ConvertFrom-Json)
    Assert ([bool]$identity.Account) 'AWS CLI returned no account identity.'
    $script:currentCommand = "aws lambda get-function-configuration --function-name $FunctionName"
    $lambda = & $aws lambda get-function-configuration --function-name $FunctionName --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 15 --output json 2>&1
    $lambdaExit = $LASTEXITCODE
    $script:lastCliExitCode = $lambdaExit
    Assert ($lambdaExit -eq 0) "Cannot read configured Lambda ($lambdaExit): $($lambda | Out-String)"
    $lambdaState = (($lambda | Out-String) | ConvertFrom-Json)
    Assert ($lambdaState.State -eq 'Active' -and $lambdaState.LastUpdateStatus -eq 'Successful') 'Lambda is not Active with a successful update.'
    $expiryMachineArn = $lambdaState.Environment.Variables.PURSUIT_EXPIRY_STATE_MACHINE_ARN
    if ($RequireExpiryWorkflow) {
        Assert ([bool]$expiryMachineArn) 'Expiry workflow ARN is not configured on the Lambda.'
        $script:currentCommand = "aws stepfunctions describe-state-machine --state-machine-arn $expiryMachineArn"
        $machineText = & $aws stepfunctions describe-state-machine --state-machine-arn $expiryMachineArn --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 15 --output json 2>&1
        $machineExit = $LASTEXITCODE
        $script:lastCliExitCode = $machineExit
        Assert ($machineExit -eq 0) "Cannot read configured expiry workflow ($machineExit): $($machineText | Out-String)"
        $machineState = (($machineText | Out-String) | ConvertFrom-Json)
        Assert ($machineState.status -eq 'ACTIVE') 'Expiry state machine is not ACTIVE.'
    }
    $script:currentCommand = "aws dynamodb describe-table --table-name $TableName"
    $table = & $aws dynamodb describe-table --table-name $TableName --region $Region --no-cli-pager --cli-connect-timeout 5 --cli-read-timeout 15 --output json 2>&1
    $tableExit = $LASTEXITCODE
    $script:lastCliExitCode = $tableExit
    Assert ($tableExit -eq 0) "Cannot read configured DynamoDB table ($tableExit): $($table | Out-String)"
    $tableState = (($table | Out-String) | ConvertFrom-Json)
    Assert ($tableState.Table.TableStatus -eq 'ACTIVE') 'DynamoDB table is not ACTIVE.'

    $empty = Invoke-Lambda $eventId '' $null -ReadOnly
    Assert ($empty.body.status -eq 'NOT_FOUND') "Missing event was not returned as structured NOT_FOUND: $($empty.body | ConvertTo-Json -Compress)"
    $event = MakeEvent
    $participants = @{ arrival='shuttle'; portraits='photographer'; ceremony='coordinator'; dinner='catering' }
    $createCommand = @{ type='create_event'; event=$event; participants=$participants }
    $null = Invoke-Lambda $eventId 'create-main' $createCommand # Drop this response to model a client timeout.
    $create = Invoke-Lambda $eventId 'create-main' $createCommand
    Assert ($create.body.status -eq 'CREATED') "Event creation failed: $($create.body | ConvertTo-Json -Compress)"
    Assert ($create.body.revision -eq 1) 'Lost-response retry created a second revision.'
    $first = Invoke-Lambda $eventId 'disruption-one' @{ type='record_disruption'; disruption=@{
        '$type'='ObservedDisruption'; disruption_id='arrival-late'; assumption='observed:arrival'; version=2;
        affected_commitments=@{'$tuple'=@('arrival','portraits','ceremony')}; actual_start=15; window_updates=@{'$tuple'=@()};
        resource_windows=$null; commitment_id='arrival' } }
    Assert ($first.body.status -eq 'RECORDED') 'First observed disruption was not persisted.'
    $proposalOneResult = Invoke-Lambda $eventId 'proposal-one' @{ type='generate_proposal'; proposal_id='verify-p1'; search_bound=40000 }
    Assert ($proposalOneResult.body.status -eq 'PROPOSED') "First proposal failed: $($proposalOneResult.body | ConvertTo-Json -Compress)"
    if ($RequireExpiryWorkflow) { Assert ($proposalOneResult.body.workflow_status -in @('RUNNING','ALREADY_EXISTS')) "Proposal expiry workflow did not start: $($proposalOneResult.body.workflow_status)" }
    $stateOne = (Invoke-Lambda $eventId '' $null -ReadOnly).body
    $proposalOne = (TupleValues $stateOne.proposals | Where-Object { $_.proposal_id -eq 'verify-p1' } | Select-Object -First 1)
    Assert ($null -ne $proposalOne) 'First proposal missing from Lambda read model.'
    $requirementsOne = TupleValues $proposalOne.requirements
    Assert ($requirementsOne.Count -gt 0) 'Synthetic proposal unexpectedly requires no approvals.'
    foreach ($req in $requirementsOne) {
        $answer = Invoke-Lambda $eventId ("approve-one-" + $req.participant) @{ type='approve'; proposal_id='verify-p1';
            participant=$req.participant; content_hash=$req.content_hash; identity_mode='SIMULATED_PARTICIPANT' }
        Assert ($answer.body.status -eq 'APPROVED') "Approval rejected for $($req.participant)."
    }
    $second = Invoke-Lambda $eventId 'disruption-two' @{ type='record_disruption'; disruption=@{
        '$type'='ObservedDisruption'; disruption_id='vendor-departure'; assumption='resource:photographer'; version=2;
        affected_commitments=@{'$tuple'=@('portraits','ceremony')}; actual_start=$null; window_updates=@{'$tuple'=@()};
        resource_windows=@{'$tuple'=@(@{'$tuple'=@('photographer',0,35)},@{'$tuple'=@('kitchen',40,60)})}; commitment_id=$null } }
    Assert ($second.body.status -eq 'RECORDED') 'Second observed disruption was not persisted.'
    $staleApproval = Invoke-Lambda $eventId 'stale-approval' @{ type='approve'; proposal_id='verify-p1';
        participant=$requirementsOne[0].participant; content_hash=$requirementsOne[0].content_hash;
        identity_mode='SIMULATED_PARTICIPANT' }
    Assert ($staleApproval.body.status -eq 'REJECTED') 'Stale approval was not rejected.'
    $staleActivation = Invoke-Lambda $eventId 'stale-activation' @{ type='activate'; proposal_id='verify-p1' }
    Assert ($staleActivation.body.status -eq 'REJECTED') 'Superseded proposal activation was not rejected.'
    $proposalTwoResult = Invoke-Lambda $eventId 'proposal-two' @{ type='generate_proposal'; proposal_id='verify-p2'; search_bound=40000 }
    Assert ($proposalTwoResult.body.status -eq 'PROPOSED') "Replacement proposal failed: $($proposalTwoResult.body | ConvertTo-Json -Compress)"
    if ($RequireExpiryWorkflow) { Assert ($proposalTwoResult.body.workflow_status -in @('RUNNING','ALREADY_EXISTS')) "Replacement expiry workflow did not start: $($proposalTwoResult.body.workflow_status)" }
    $stateTwo = (Invoke-Lambda $eventId '' $null -ReadOnly).body
    $proposalTwo = (TupleValues $stateTwo.proposals | Where-Object { $_.proposal_id -eq 'verify-p2' } | Select-Object -First 1)
    $requirementsTwo = TupleValues $proposalTwo.requirements
    $retained = TupleValues $stateTwo.valid_approvals.'verify-p2'
    Assert ($retained.Count -gt 0 -and $retained.Count -lt $requirementsTwo.Count) "Expected selective approval retention; retained=$($retained.Count) required=$($requirementsTwo.Count)."
    $approvalRequests = [System.Collections.Generic.List[object]]::new()
    foreach ($req in $requirementsTwo) {
        if ($retained -contains $req.participant) { continue }
        $approvalRequests.Add(@{ type='approve'; proposal_id='verify-p2'; participant=$req.participant;
            content_hash=$req.content_hash; identity_mode='SIMULATED_PARTICIPANT' })
    }
    foreach ($req in $requirementsTwo) {
        if ($retained -contains $req.participant) { continue }
        $answer = Invoke-Lambda $eventId ("approve-two-" + $req.participant) @{ type='approve'; proposal_id='verify-p2';
            participant=$req.participant; content_hash=$req.content_hash; identity_mode='SIMULATED_PARTICIPANT' }
        Assert ($answer.body.status -eq 'APPROVED') "Replacement approval rejected for $($req.participant)."
    }

    # Same command replay returns its recorded receipt without another revision.
    $replayBefore = (Invoke-Lambda $eventId '' $null -ReadOnly).body.revision
    $replayFirst = Invoke-Lambda $eventId 'disruption-two' @{ type='record_disruption'; disruption=@{
        '$type'='ObservedDisruption'; disruption_id='vendor-departure'; assumption='resource:photographer'; version=2;
        affected_commitments=@{'$tuple'=@('portraits','ceremony')}; actual_start=$null; window_updates=@{'$tuple'=@()};
        resource_windows=@{'$tuple'=@(@{'$tuple'=@('photographer',0,35)},@{'$tuple'=@('kitchen',40,60)})}; commitment_id=$null } }
    $replayAfter = (Invoke-Lambda $eventId '' $null -ReadOnly).body.revision
    Assert ($replayFirst.body.status -eq 'RECORDED' -and $replayAfter -eq $replayBefore) 'Identical command replay changed state or outcome.'
    $conflict = Invoke-Lambda $eventId 'disruption-two' @{ type='activate'; proposal_id='verify-p2' } -AllowFunctionError
    Assert ($conflict.metadata.FunctionError) 'Conflicting command ID content was not rejected by Lambda.'

    # Competing activation requests run concurrently with distinct idempotency keys.
    $activationFiles = @()
    # Named objects keep PS 5.1 from flattening nested result arrays in pipelines.
    $script:currentCommand = 'aws lambda invoke concurrent activation race (race-a, race-b)'
    foreach ($suffix in @('race-a','race-b')) {
        $tag = [Guid]::NewGuid().ToString('N')
        $inPath = Join-Path $work "$tag.race-in.json"
        $outPath = Join-Path $work "$tag.race-out.json"
        Write-Utf8NoBom $inPath ((@{ event_id=$eventId; command_id=$suffix; command=@{ type='activate'; proposal_id='verify-p2' } } | ConvertTo-Json -Depth 20 -Compress))
        $activationFiles += [pscustomobject]@{ input_path=$inPath; output_path=$outPath; command_id=$suffix }
    }
    $jobs = @()
    foreach ($files in $activationFiles) {
        $jobs += Start-Job -ArgumentList $aws,$FunctionName,$Region,$TimeoutSeconds,$files.input_path,$files.output_path,$files.command_id -ScriptBlock {
            param($AwsPath,$Fn,$AwsRegion,$Limit,$InputFile,$OutputFile,$CommandTag)
            $text = & $AwsPath lambda invoke --function-name $Fn --region $AwsRegion --no-cli-pager --cli-connect-timeout 5 `
                --cli-read-timeout $Limit --cli-binary-format raw-in-base64-out --payload "fileb://$InputFile" $OutputFile 2>&1
            $code = $LASTEXITCODE
            if ($code -ne 0) { return [pscustomobject]@{ command_id=$CommandTag; output_path=$OutputFile; cli_exit_code=$code; cli_output=($text | Out-String); metadata=$null } }
            [pscustomobject]@{ command_id=$CommandTag; output_path=$OutputFile; cli_exit_code=0; cli_output=($text | Out-String); metadata=(($text | Out-String) | ConvertFrom-Json) }
        }
    }
    $finished = Wait-Job -Job $jobs
    Assert ($finished.Count -eq 2) 'Competing activation CLI jobs timed out.'
    $raceResults = @()
    foreach ($job in $jobs) {
        if ($job.State -ne 'Completed') { $null = Receive-Job $job; throw "Activation invocation $($job.Id) failed." }
        $jobInfo = Receive-Job $job
        $script:lastCliExitCode = [int]$jobInfo.cli_exit_code
        if ($script:lastCliExitCode -ne 0) { $script:currentCommand += " command_id=$($jobInfo.command_id)"; throw "AWS CLI exit $($jobInfo.cli_exit_code): $($jobInfo.cli_output)" }
        $body = Get-Content -LiteralPath $jobInfo.output_path -Raw | ConvertFrom-Json
        Assert (-not $jobInfo.metadata.FunctionError) "AWS Invoke API succeeded but Lambda application failed for $($jobInfo.command_id): $($body.errorMessage) ($($body.errorType))"
        $raceResults += $body.status
        $results.Add([pscustomobject]@{ event_id=$eventId; command_id=$jobInfo.command_id; function_error=[bool]$jobInfo.metadata.FunctionError; status=$body.status; elapsed_ms=$null })
    }
    Assert ((@($raceResults | Where-Object { $_ -eq 'ACTIVATED' }).Count) -eq 1 -and (@($raceResults | Where-Object { $_ -eq 'REJECTED' }).Count) -eq 1) "Competing activations did not yield one winner: $($raceResults -join ',')"

    # Competing initialization on a second unique event must create exactly once.
    $initEventId = "$eventId-init-race"
    $initRequests = @()
    foreach ($suffix in @('init-a','init-b')) {
        $tag = [Guid]::NewGuid().ToString('N'); $inPath = Join-Path $work "$tag.init-in.json"; $outPath = Join-Path $work "$tag.init-out.json"
        Write-Utf8NoBom $inPath ((@{ event_id=$initEventId; command_id=$suffix; command=@{ type='create_event'; event=$event; participants=$participants } } | ConvertTo-Json -Depth 40 -Compress))
        $initRequests += [pscustomobject]@{ input_path=$inPath; output_path=$outPath; command_id=$suffix }
    }
    $initJobs = @()
    $script:currentCommand = 'aws lambda invoke concurrent event initialization (init-a, init-b)'
    foreach ($files in $initRequests) {
        $initJobs += Start-Job -ArgumentList $aws,$FunctionName,$Region,$TimeoutSeconds,$files.input_path,$files.output_path,$files.command_id -ScriptBlock {
            param($AwsPath,$Fn,$AwsRegion,$Limit,$InputFile,$OutputFile,$CommandTag)
            $text = & $AwsPath lambda invoke --function-name $Fn --region $AwsRegion --no-cli-pager --cli-connect-timeout 5 `
                --cli-read-timeout $Limit --cli-binary-format raw-in-base64-out --payload "fileb://$InputFile" $OutputFile 2>&1
            $code = $LASTEXITCODE
            if ($code -ne 0) { return [pscustomobject]@{ command_id=$CommandTag; output_path=$OutputFile; cli_exit_code=$code; cli_output=($text | Out-String); metadata=$null } }
            [pscustomobject]@{ command_id=$CommandTag; output_path=$OutputFile; cli_exit_code=0; cli_output=($text | Out-String); metadata=(($text | Out-String) | ConvertFrom-Json) }
        }
    }
    $done = Wait-Job -Job $initJobs
    Assert ($done.Count -eq 2) 'Concurrent initialization jobs timed out.'
    $initStatuses = @()
    foreach ($job in $initJobs) {
        if ($job.State -ne 'Completed') { $null = Receive-Job $job; throw 'Concurrent initialization invocation failed.' }
        $jobInfo = Receive-Job $job
        $script:lastCliExitCode = [int]$jobInfo.cli_exit_code
        if ($script:lastCliExitCode -ne 0) { $script:currentCommand += " command_id=$($jobInfo.command_id)"; throw "AWS CLI exit $($jobInfo.cli_exit_code): $($jobInfo.cli_output)" }
        $body = Get-Content -LiteralPath $jobInfo.output_path -Raw | ConvertFrom-Json
        Assert (-not $jobInfo.metadata.FunctionError) "AWS Invoke API succeeded but Lambda application failed for $($jobInfo.command_id): $($body.errorMessage) ($($body.errorType))"
        $initStatuses += $body.status
    }
    Assert ((@($initStatuses | Where-Object { $_ -eq 'CREATED' }).Count) -eq 1 -and (@($initStatuses | Where-Object { $_ -eq 'REJECTED' }).Count) -eq 1) "Concurrent create outcomes were not serialized: $($initStatuses -join ',')"

    $revisionBeforeUpdates = (Invoke-Lambda $eventId '' $null -ReadOnly).body.revision
    $updateRequests = @()
    foreach ($entry in @(@('update-arrival','arrival',15),@('update-dinner','dinner',40))) {
        $tag = [Guid]::NewGuid().ToString('N'); $inPath = Join-Path $work "$tag.update-in.json"; $outPath = Join-Path $work "$tag.update-out.json"
        $disruption = @{ '$type'='ObservedDisruption'; disruption_id=$entry[0]; assumption="observed:$($entry[1])-verification";
            version=1; affected_commitments=@{'$tuple'=@($entry[1])}; actual_start=[int]$entry[2];
            window_updates=@{'$tuple'=@()}; resource_windows=$null; commitment_id=$entry[1] }
        $command = @{ type='record_disruption'; disruption=$disruption }
        Write-Utf8NoBom $inPath ((@{ event_id=$eventId; command_id=$entry[0]; command=$command } | ConvertTo-Json -Depth 30 -Compress))
        $updateRequests += [pscustomobject]@{ input_path=$inPath; output_path=$outPath; command_id=$entry[0] }
    }
    $updateJobs = @()
    $script:currentCommand = 'aws lambda invoke concurrent independent disruptions (update-arrival, update-dinner)'
    foreach ($files in $updateRequests) {
        $updateJobs += Start-Job -ArgumentList $aws,$FunctionName,$Region,$TimeoutSeconds,$files.input_path,$files.output_path,$files.command_id -ScriptBlock {
            param($AwsPath,$Fn,$AwsRegion,$Limit,$InputFile,$OutputFile,$CommandTag)
            $text = & $AwsPath lambda invoke --function-name $Fn --region $AwsRegion --no-cli-pager --cli-connect-timeout 5 `
                --cli-read-timeout $Limit --cli-binary-format raw-in-base64-out --payload "fileb://$InputFile" $OutputFile 2>&1
            $code = $LASTEXITCODE
            if ($code -ne 0) { return [pscustomobject]@{ command_id=$CommandTag; output_path=$OutputFile; cli_exit_code=$code; cli_output=($text | Out-String); metadata=$null } }
            [pscustomobject]@{ command_id=$CommandTag; output_path=$OutputFile; cli_exit_code=0; cli_output=($text | Out-String); metadata=(($text | Out-String) | ConvertFrom-Json) }
        }
    }
    $updatesDone = Wait-Job -Job $updateJobs
    Assert ($updatesDone.Count -eq 2) 'Concurrent independent update invocations timed out.'
    $updateStatuses = @()
    foreach ($job in $updateJobs) {
        if ($job.State -ne 'Completed') { $null = Receive-Job $job; throw 'Concurrent independent update failed.' }
        $jobInfo = Receive-Job $job
        $script:lastCliExitCode = [int]$jobInfo.cli_exit_code
        if ($script:lastCliExitCode -ne 0) { $script:currentCommand += " command_id=$($jobInfo.command_id)"; throw "AWS CLI exit $($jobInfo.cli_exit_code): $($jobInfo.cli_output)" }
        $body = Get-Content -LiteralPath $jobInfo.output_path -Raw | ConvertFrom-Json
        Assert (-not $jobInfo.metadata.FunctionError) "AWS Invoke API succeeded but Lambda application failed for $($jobInfo.command_id): $($body.errorMessage) ($($body.errorType))"
        $updateStatuses += $body.status
        $results.Add([pscustomobject]@{ event_id=$eventId; command_id=$jobInfo.command_id; function_error=[bool]$false; status=$body.status; elapsed_ms=$null })
    }
    Assert ((@($updateStatuses | Where-Object { $_ -eq 'RECORDED' }).Count) -eq 2) "Concurrent independent updates were lost or rejected: $($updateStatuses -join ',')"

    $readBack = (Invoke-Lambda $eventId '' $null -ReadOnly).body
    Assert ($readBack.accepted_plan.version -eq 2) 'Independent Lambda read did not observe activated version 2.'
    Assert ([int]$readBack.revision -eq ([int]$revisionBeforeUpdates + 2)) 'Concurrent updates did not produce two durable revisions.'
    $keyFile = Join-Path $work 'ddb-key.json'
    Write-Utf8NoBom $keyFile ((@{ PK=@{S="EVENT#$eventId"}; SK=@{S='STATE'} } | ConvertTo-Json -Compress))
    $script:currentCommand = "aws dynamodb get-item --table-name $TableName --consistent-read"
    $ddbText = & $aws dynamodb get-item --table-name $TableName --key "file://$keyFile" --consistent-read --region $Region --no-cli-pager `
        --cli-connect-timeout 5 --cli-read-timeout 15 --output json 2>&1
    $ddbExit = $LASTEXITCODE
    $script:lastCliExitCode = $ddbExit
    Assert ($ddbExit -eq 0) "DynamoDB consistent read failed ($ddbExit): $($ddbText | Out-String)"
    $ddb = (($ddbText | Out-String) | ConvertFrom-Json)
    Assert ([int]$ddb.Item.revision.N -eq [int]$readBack.revision) 'Persisted DynamoDB revision disagrees with separate Lambda read.'

    $summary = [pscustomobject]@{ mode='LIVE_AWS'; region=$Region; table_status=$tableState.Table.TableStatus;
        lambda_state=$lambdaState.State; lambda_update=$lambdaState.LastUpdateStatus; expiry_state_machine=$expiryMachineArn; event_id=$eventId;
        initial_revision=$create.body.revision; final_revision=$readBack.revision; active_plan_version=$readBack.accepted_plan.version;
        retained_approvals=$retained.Count; approval_requests_after_disruption=$requirementsTwo.Count-$retained.Count;
        stale_approval=$staleApproval.body.status; stale_activation=$staleActivation.body.status;
        duplicate_command_revision_unchanged=($replayBefore -eq $replayAfter); conflicting_command_rejected=[bool]$conflict.metadata.FunctionError;
        lost_response_retry_revision=1;
        competing_activations=$raceResults; concurrent_initialization=$initStatuses;
        concurrent_independent_updates=$updateStatuses;
        dynamodb_revision=[int]$ddb.Item.revision.N; operations=@($results) }
    $jsonPath = Join-Path $work 'summary.json'; $textPath = Join-Path $work 'summary.txt'
    Write-Utf8NoBom $jsonPath ($summary | ConvertTo-Json -Depth 12)
    $summary | Format-List | Out-String | Set-Content -LiteralPath $textPath -Encoding UTF8
    Write-Output "PASS: live Lambda and DynamoDB verification completed."
    Write-Output "Event: $eventId"
    Write-Output "Revision: $($readBack.revision), accepted plan v$($readBack.accepted_plan.version)"
    Write-Output "Approval retention: $($retained.Count) retained, $($requirementsTwo.Count - $retained.Count) requested again"
    Write-Output "Stale approval/activation: $($staleApproval.body.status) / $($staleActivation.body.status)"
    Write-Output "Concurrent activation: $($raceResults -join ', ')"
    Write-Output "Summary: $jsonPath and $textPath"
}
catch {
    $errorRecord = $_
    $failure = [pscustomobject]@{ mode='LIVE_AWS'; status='FAILED'; region=$Region; table=$TableName;
        lambda=$FunctionName; event_id=$eventId; failed_command=$script:currentCommand;
        cli_exit_code=$script:lastCliExitCode; error=$errorRecord.Exception.Message;
        exception_stack=$errorRecord.Exception.ToString(); script_stack=$errorRecord.ScriptStackTrace;
        position=$errorRecord.InvocationInfo.PositionMessage; operations=@($results) }
    if ($work -and (Test-Path -LiteralPath $work)) {
        Write-Utf8NoBom (Join-Path $work 'summary.json') ($failure | ConvertTo-Json -Depth 12)
        $failure | Format-List | Out-String | Set-Content -LiteralPath (Join-Path $work 'summary.txt') -Encoding UTF8
        Write-Output "Failure record: $(Join-Path $work 'summary.json') and $(Join-Path $work 'summary.txt')"
    }
    Write-Error ("AWS verification failed: " + $errorRecord.Exception.Message + "`n" + $errorRecord.ScriptStackTrace)
    exit 1
}
