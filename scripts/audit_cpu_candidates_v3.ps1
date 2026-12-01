[CmdletBinding()]
param(
    [string]$InputPath = (Join-Path $env:TEMP "cpu_candidate_audit_v2.csv"),
    [string]$OutputPath = (Join-Path $env:TEMP "cpu_candidate_audit_v3.csv"),
    [string]$SummaryPath = (Join-Path $env:TEMP "cpu_candidate_audit_summary_v3.json")
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $InputPath -PathType Leaf)) {
    throw "Version 2 audit CSV not found: $InputPath"
}

$rows = @(Import-Csv -LiteralPath $InputPath -Encoding UTF8)
if ($rows.Count -eq 0) {
    throw "Input CSV has no data rows."
}

$requiredColumns = @(
    "row_number",
    "cpu_name_original",
    "cpu_name_normalized",
    "source_category",
    "classification",
    "classification_reason"
)
$headers = @($rows[0].PSObject.Properties.Name)
foreach ($column in $requiredColumns) {
    if ($headers -notcontains $column) {
        throw "Required column '$column' is missing. Specify the Version 2 audit CSV."
    }
}

$changes = New-Object System.Collections.Generic.List[object]

foreach ($row in $rows) {
    $name = [string]$row.cpu_name_normalized
    $oldClass = [string]$row.classification
    $oldReason = [string]$row.classification_reason
    $newClass = $oldClass
    $newReason = $oldReason
    $rule = $null

    # Explicit Virtual marker takes precedence over product-name rules.
    if ($name -match '^ARM\s+Apple\s+M\d+(?:\s+[A-Za-z0-9]+)*\s+\(Virtual\)(?:\s|$)') {
        $newClass = "virtual_or_emulated"
        $newReason = "Explicit Virtual marker in ARM Apple M-series name"
        $rule = "arm_apple_virtual"
    }
    # MediaTek MT series, including alphanumeric and hyphenated suffixes.
    elseif ($name -match '^(?:MediaTek|Mediatek)\s+MT\d+[A-Z0-9]*(?:-[A-Z0-9]+)*(?:\s|$)') {
        $newClass = "soc_embedded_product"
        $newReason = "MediaTek MT-series SoC candidate; suffix accepted"
        $rule = "mediatek_mt"
    }
    # Qualcomm APQ/MSM/QCM/QCS/SA/SC series, with or without a space before digits.
    elseif ($name -match '^Qualcomm\s+(?:APQ|MSM|QCM|QCS|SA|SC)\s*\d+[A-Z0-9]*(?:-[A-Z0-9]+)*(?:\s|$)') {
        $newClass = "soc_embedded_product"
        $newReason = "Qualcomm APQ/MSM/QCM/QCS/SA/SC-series SoC candidate"
        $rule = "qualcomm_soc"
    }
    # QTI series with a model number only; bare QTI is not reclassified.
    elseif ($name -match '^QTI\s+(?:MSM|APQ|QCM|QCS|SDM|SM|SG)\s*\d+[A-Z0-9]*(?:-[A-Z0-9]+)*(?:_[A-Z0-9]+)?(?:\s|$)') {
        $newClass = "soc_embedded_product"
        $newReason = "QTI Qualcomm-platform series with model number"
        $rule = "qti_soc"
    }
    # AMD GX series; SOC suffix is optional.
    elseif ($name -match '^AMD\s+GX-\d+[A-Z]{2,3}\s*(?:SOC)?(?:\s|$)') {
        $newClass = "soc_embedded_product"
        $newReason = "AMD GX-series embedded SoC candidate"
        $rule = "amd_gx_soc"
    }
    # AMD G-T series.
    elseif ($name -match '^AMD\s+G-T\d+[A-Z]?(?:\s|$)') {
        $newClass = "named_cpu_product"
        $newReason = "AMD G-T-series named CPU candidate"
        $rule = "amd_gt_cpu"
    }
    # AMD Geode NX series.
    elseif ($name -match '^AMD\s+Geode\s+NX(?:\s+\d+\+?)?(?:\s|$)') {
        $newClass = "named_cpu_product"
        $newReason = "AMD Geode NX-series named CPU candidate"
        $rule = "amd_geode_nx"
    }
    # AMD E-350D, missed by the Version 2 rule.
    elseif ($name -match '^AMD\s+E-350D(?:\s+APU)?(?:\s|$)') {
        $newClass = "named_cpu_product"
        $newReason = "AMD E-350D APU named product candidate"
        $rule = "amd_e350d"
    }
    # AMD FirePro A320 APU.
    elseif ($name -match '^AMD\s+FirePro\s+A320\s+APU(?:\s|$)') {
        $newClass = "named_cpu_product"
        $newReason = "AMD FirePro A320 APU named product candidate"
        $rule = "amd_firepro_a320_apu"
    }

    if ($newClass -ne $oldClass -or $newReason -ne $oldReason) {
        $row.classification = $newClass
        $row.classification_reason = $newReason
        $changes.Add([PSCustomObject]@{
            row_number = $row.row_number
            cpu_name = $name
            old_classification = $oldClass
            new_classification = $newClass
            rule = $rule
        })
    }
}

# Preserve all Version 2 columns and write to a separate output file.
$rows | Export-Csv -LiteralPath $OutputPath -NoTypeInformation -Encoding UTF8

$classNames = @(
    "named_cpu_product",
    "needs_manual_review",
    "soc_embedded_product",
    "core_design",
    "architecture_or_generic",
    "virtual_or_emulated"
)
$counts = [ordered]@{}
foreach ($className in $classNames) {
    $counts[$className] = @($rows | Where-Object { $_.classification -eq $className }).Count
}

$transitionGroups = @(
    $changes |
        Group-Object old_classification, new_classification |
        ForEach-Object {
            [PSCustomObject]@{
                transition = $_.Name
                count = $_.Count
            }
        }
)
$ruleGroups = @(
    $changes |
        Group-Object rule |
        ForEach-Object {
            [PSCustomObject]@{
                rule = $_.Name
                count = $_.Count
            }
        }
)

$summary = [ordered]@{
    audit_version = 3
    input_file = [System.IO.Path]::GetFullPath($InputPath)
    output_file = [System.IO.Path]::GetFullPath($OutputPath)
    total_rows = $rows.Count
    classification_counts = $counts
    changed_rows = $changes.Count
    transitions = $transitionGroups
    applied_rules = $ruleGroups
    changed_examples = @($changes | Select-Object -First 100)
    generated_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    note = "Heuristic triage only. No database was read or modified."
}

$summary |
    ConvertTo-Json -Depth 8 |
    Set-Content -LiteralPath $SummaryPath -Encoding UTF8

Write-Host ""
Write-Host "Audit v3 completed." -ForegroundColor Green
Write-Host "Input rows : $($rows.Count)"
Write-Host "Changed    : $($changes.Count)"
Write-Host ""
Write-Host "Classification counts:"
foreach ($key in $counts.Keys) {
    Write-Host ("{0,-26} {1,6}" -f $key, $counts[$key])
}
Write-Host ""
Write-Host "Changed rows by rule:"
$ruleGroups | Format-Table -AutoSize
Write-Host ""
Write-Host "Output CSV   : $OutputPath"
Write-Host "Summary JSON : $SummaryPath"
Write-Host ""
Write-Host "Input is Version 2 audit CSV. Production DB and source CSV were not modified."
