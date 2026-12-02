param(
    [string]$Region = "ap-south-1",
    [string]$FunctionName = "tmview-bridge",
    [string]$RoleName = "tmview-bridge-lambda-role",
    [string]$ApiName = "tmview-bridge-api",
    [int]$ReservedConcurrency = 2
)
$ErrorActionPreference = "Stop"
$env:AWS_DEFAULT_REGION = $Region
$env:AWS_PAGER = ""

function Write-JsonFile($Path, $Object) {
    $json = $Object | ConvertTo-Json -Depth 5 -Compress
    [System.IO.File]::WriteAllText($Path, $json, (New-Object System.Text.UTF8Encoding($false)))
}

function Invoke-Probe([scriptblock]$Command) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "SilentlyContinue"
    try { $out = & $Command 2>$null } finally { $ErrorActionPreference = $previous }
    if ($LASTEXITCODE -ne 0) { return $null }
    return $out
}

function Read-DotEnv($Path) {
    $vars = @{}
    foreach ($line in Get-Content $Path) {
        $line = $line.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $vars[$parts[0]] = $parts[1]
        }
    }
    return $vars
}

if (-not (Test-Path ".env")) { throw ".env not found (copy .env.example and fill PROXY_LIST)" }

& .\build.ps1

function Invoke-Aws {
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args[0]) $($args[1]) failed (exit $LASTEXITCODE)" }
    return $out
}

$accountId = Invoke-Aws sts get-caller-identity --query Account --output text
$tmp = New-Item -ItemType Directory -Force -Path "package\deploy-tmp"

$roleArn = Invoke-Probe { aws iam get-role --role-name $RoleName --query Role.Arn --output text }
if (-not $roleArn) {
    Write-JsonFile "$tmp\trust.json" @{
        Version   = "2012-10-17"
        Statement = @(@{ Effect = "Allow"; Principal = @{ Service = "lambda.amazonaws.com" }; Action = "sts:AssumeRole" })
    }
    $roleArn = Invoke-Aws iam create-role --role-name $RoleName --assume-role-policy-document "file://$tmp\trust.json" --query Role.Arn --output text
    Invoke-Aws iam attach-role-policy --role-name $RoleName --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
    Start-Sleep -Seconds 10
}

Write-JsonFile "$tmp\env.json" @{ Variables = (Read-DotEnv ".env") }
try {

$exists = Invoke-Probe { aws lambda get-function --function-name $FunctionName --query Configuration.FunctionArn --output text }
if ($exists) {
    Invoke-Aws lambda update-function-code --function-name $FunctionName --zip-file fileb://function.zip | Out-Null
    Invoke-Aws lambda wait function-updated --function-name $FunctionName
    Invoke-Aws lambda update-function-configuration --function-name $FunctionName --environment "file://$tmp\env.json" --timeout 30 --memory-size 256 | Out-Null
} else {
    Invoke-Aws lambda create-function --function-name $FunctionName --runtime python3.12 --handler handler.lambda_handler `
        --role $roleArn --zip-file fileb://function.zip --timeout 30 --memory-size 256 `
        --environment "file://$tmp\env.json" | Out-Null
}
} finally {
    Remove-Item "$tmp\env.json" -Force -ErrorAction SilentlyContinue
}
Invoke-Aws lambda wait function-updated --function-name $FunctionName
$concurrency = Invoke-Probe { aws lambda put-function-concurrency --function-name $FunctionName --reserved-concurrent-executions $ReservedConcurrency }
if (-not $concurrency) { Write-Warning "Reserved concurrency not set (new accounts have a 10-execution quota); relying on API Gateway throttling" }
$functionArn = Invoke-Aws lambda get-function --function-name $FunctionName --query Configuration.FunctionArn --output text

$apiId = Invoke-Aws apigatewayv2 get-apis --query "Items[?Name=='$ApiName'].ApiId | [0]" --output text
if (-not $apiId -or $apiId -eq "None") {
    $apiId = Invoke-Aws apigatewayv2 create-api --name $ApiName --protocol-type HTTP --query ApiId --output text
    $integrationId = Invoke-Aws apigatewayv2 create-integration --api-id $apiId --integration-type AWS_PROXY `
        --integration-uri $functionArn --payload-format-version 2.0 --query IntegrationId --output text
    foreach ($route in @("GET /search", "GET /health")) {
        Invoke-Aws apigatewayv2 create-route --api-id $apiId --route-key $route --target "integrations/$integrationId" | Out-Null
    }
    Invoke-Aws apigatewayv2 create-stage --api-id $apiId --stage-name '$default' --auto-deploy `
        --default-route-settings 'ThrottlingBurstLimit=5,ThrottlingRateLimit=2' | Out-Null
    Invoke-Aws lambda add-permission --function-name $FunctionName --statement-id apigw-invoke `
        --action lambda:InvokeFunction --principal apigateway.amazonaws.com `
        --source-arn "arn:aws:execute-api:${Region}:${accountId}:${apiId}/*/*" | Out-Null
}

$base = "https://$apiId.execute-api.$Region.amazonaws.com"
Write-Host "Deployed."
Write-Host "  $base/health"
Write-Host "  $base/search?q=nike&page=1"
