[CmdletBinding()]
param(
    [string]$InputPath = (Join-Path $env:TEMP "cpu_candidate_audit_v3.csv"),
    [string]$OutputDirectory = $env:TEMP
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $InputPath -PathType Leaf)) {
    throw "Version 3 audit CSV not found: $InputPath"
}

$rows = @(Import-Csv -LiteralPath $InputPath -Encoding UTF8)
if ($rows.Count -eq 0) {
    throw "Input CSV has no data rows."
}

$sourceRows = @($rows | Where-Object { $_.classification -eq "needs_manual_review" })
if ($sourceRows.Count -eq 0) {
    throw "No needs_manual_review rows were found in the version 3 audit CSV."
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
        throw "Required column '$column' is missing."
    }
}

# Conservative suggestions only. No input, database, or output files are modified.
$rules = @(
    [PSCustomObject]@{ Bucket = "virtual_or_emulated"; Rule = "virtual_android"; Pattern = '^(?:Android virtual|AOSP ranchu|virt-\d|StratoVirt)(?:\s|$)'; Reason = "Virtual machine or Android emulator identifier" }
    [PSCustomObject]@{ Bucket = "architecture_or_generic"; Rule = "generic_identifier"; Pattern = '^(?:686 Gen|CentaurHauls(?:\s|$)|General Purpose$|High Performance Datacenter v|JMJWOA-Generic-|vendor Unknow$)'; Reason = "Generic or non-specific identifier" }
    [PSCustomObject]@{ Bucket = "core_design"; Rule = "arm_core_design"; Pattern = '^ARM\s+Cortex-(?:A|X)\d'; Reason = "ARM Cortex core design" }
    [PSCustomObject]@{ Bucket = "core_design"; Rule = "exynos_core_design"; Pattern = '^ARM\s+exynos-m\d'; Reason = "Exynos CPU core design" }

    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "mediatek_prefixed"; Pattern = '^(?:MediaTek|Mediatek)\s+(?:MT|MTK|DM)\d+[A-Z0-9]*(?:[-_][A-Z0-9]+)*(?:\s|$)'; Reason = "MediaTek model-number SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "mediatek_bare"; Pattern = '^(?:MTK?\d{4,}|MT\d{4,}[A-Z0-9]*(?:[-_][A-Z0-9]+)*)$'; Reason = "Bare MediaTek model-code candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "unisoc"; Pattern = '^(?:T\d{3,4}[A-Z]?(?:-[A-Za-z]+)?|UIS\d+[A-Z]?|SC9863A|SC8830)$'; Reason = "Unisoc model-code SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_model"; Pattern = '^(?:(?:Qualcomm(?: Technologies, Inc\.?)?|QTI|QCT|Dragonwing)\s+)?(?:APQ|MSM|QCM|QCS|SA|SC|SDM|SM|SDA|SXR|QM)\s*\d+[A-Z0-9]*(?:[-_][A-Z0-9]+)*(?:\s|$)'; Reason = "Qualcomm platform model-number SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_bare"; Pattern = '^(?:SM|MSM|APQ|SDM|QCM|QCS|SDA|SC)\d{4,}[A-Z0-9]*(?:[-_][A-Z0-9]+)*$'; Reason = "Bare Qualcomm model-code SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "apple_a_series"; Pattern = '^Apple\s+A\d+[XZ]?(?:\s+Bionic)?$'; Reason = "Apple A-series application processor candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_exynos"; Pattern = '^(?:Samsung\s+)?(?:EXYNOS|Exynos)\s*\d+[A-Z0-9]*$|^Samsung Technologies, Inc Exynos E\d+$'; Reason = "Samsung Exynos SoC model candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_s5e"; Pattern = '^(?:Samsung\s+)?s5e\d{4,}$'; Reason = "Samsung application processor code candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "kirin_hisilicon"; Pattern = '^(?:vendor\s+)?Kirin\d+[A-Z0-9]*$|^hi\d{4,}[A-Z0-9]*$'; Reason = "HiSilicon SoC model candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "google_tensor"; Pattern = '^Google\s+(?:GS\d+|Tensor(?:\s+G\d+)?)$'; Reason = "Google Tensor platform SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "broadcom"; Pattern = '^(?:BCM\d+|Broadcom STB)(?:\s|$)'; Reason = "Broadcom platform SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nxp_imx"; Pattern = '^(?:(?:nxp\s+)?i\.?MX|IMX)\d+[A-Z0-9]*$'; Reason = "NXP i.MX application processor candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nvidia_tegra"; Pattern = '^(?:Nvidia|NVIDIA)\s+Tegra\s+T\d+$'; Reason = "NVIDIA Tegra SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "other_soc_codes"; Pattern = '^(?:天玑\d+|sun\d+iw\w+|OMAP\d+|PXA\d+)$'; Reason = "Embedded or mobile platform model-code candidate" }

    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_turion"; Pattern = '^AMD\s+Turion'; Reason = "AMD Turion CPU product candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_pro_a"; Pattern = '^AMD\s+PRO\s+A\d+[-\w]*'; Reason = "AMD PRO A-series APU candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_legacy"; Pattern = '^(?:AMD-K6(?:-III)?|AMD\s+K6|Dual-Core AMD Opteron|\[Dual CPU\]\s+Dual-Core AMD Opteron)'; Reason = "AMD legacy CPU product-family candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_other_apu"; Pattern = '^AMD\s+(?:R-\d+[A-Z]?\s+APU|V\d{3}|Z-\d+\s+APU|QC-\d+|RX-\d+[A-Z]+)'; Reason = "AMD embedded or mobile APU candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_embedded_ryzen"; Pattern = '^Embedded Ryzen\s+'; Reason = "AMD Embedded Ryzen product candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_product_typo"; Pattern = '^Intel\s+CoreT\s+i\d+-\d+[A-Z]+$|^Intel\s+CoreTM\s+Ultra\s+\d+\s+\d+[A-Z]+$|^Intel\s+Ultra\s+\d+\s+\d+[A-Z]+$'; Reason = "Intel Core or Ultra product-name candidate with formatting variation" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_legacy_mobile"; Pattern = '^Intel\s+(?:T\d{4}|U4100)(?:\s|$)'; Reason = "Intel legacy mobile CPU candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "server_cpu_families"; Pattern = '^(?:Ampere Altra Max|Hygon\s+(?:Chengdu-v2|Dharma-v2|Dhyana)|Loongson-\d|(?:\[Dual CPU\]\s+)?Montage Jintide|Microsoft SQ[123]|Cobalt 100)$'; Reason = "Named server or ARM CPU family candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "phytium_kunpeng_xgene"; Pattern = '^ARM\s+(?:HUAWEI,)?(?:Kunpeng[- ]?920|Phytium[, -]?(?:D\d{4}-\d|FT-?\d|FTC\d+)|FT-?\d{4}[+-]?\d*|X-Gene)'; Reason = "Named ARM server CPU family candidate; identity needs later verification" }
)

$reviewRows = New-Object System.Collections.Generic.List[object]
foreach ($row in $sourceRows) {
    $name = [string]$row.cpu_name_normalized
    $bucket = "needs_manual_review"
    $ruleName = "no_safe_rule"
    $reason = "No conservative name-pattern rule matched"

    foreach ($rule in $rules) {
        if ($name -match $rule.Pattern) {
            $bucket = $rule.Bucket
            $ruleName = $rule.Rule
            $reason = $rule.Reason
            break
        }
    }

    $reviewRows.Add([PSCustomObject]@{
        row_number = $row.row_number
        cpu_name = $row.cpu_name_original
        source_category = $row.source_category
        suggested_bucket = $bucket
        matched_rule = $ruleName
        suggestion_reason = $reason
    })
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    throw "OutputDirectory cannot be empty."
}
if (-not (Test-Path -LiteralPath $OutputDirectory -PathType Container)) {
    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
}

$baseName = "cpu_candidate_audit_v4_{0}" -f $timestamp
$allCsvPath = Join-Path $OutputDirectory ($baseName + "_all_suggestions.csv")
$manualCsvPath = Join-Path $OutputDirectory ($baseName + "_manual_review.csv")
$reportPath = Join-Path $OutputDirectory ($baseName + "_report.txt")

$reviewRows |
    Sort-Object suggested_bucket, cpu_name |
    Export-Csv -LiteralPath $allCsvPath -NoTypeInformation -Encoding UTF8

$manualRows = @(
    $reviewRows |
        Where-Object { $_.suggested_bucket -eq "needs_manual_review" } |
        Sort-Object cpu_name
)
$manualRows |
    Export-Csv -LiteralPath $manualCsvPath -NoTypeInformation -Encoding UTF8

$report = New-Object System.Collections.Generic.List[string]
$report.Add("CPU candidate audit v4 - review suggestions only")
$report.Add(("Generated: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss")))
$report.Add(("Input CSV: {0}" -f (Resolve-Path -LiteralPath $InputPath).Path))
$report.Add(("Input rows: {0}" -f $rows.Count))
$report.Add(("Rows selected for v4 review (needs_manual_review): {0}" -f $sourceRows.Count))
$report.Add("")
$report.Add("Suggested bucket counts:")
$bucketTable = @(
    $reviewRows |
        Group-Object suggested_bucket |
        Sort-Object Name |
        Select-Object @{N="Bucket";E={$_.Name}}, @{N="Count";E={$_.Count}}
)
$report.Add(($bucketTable | Format-Table -AutoSize | Out-String).TrimEnd())
$report.Add("")
$report.Add("Rule counts:")
$ruleTable = @(
    $reviewRows |
        Where-Object { $_.matched_rule -ne "no_safe_rule" } |
        Group-Object matched_rule |
        Sort-Object Name |
        Select-Object @{N="Rule";E={$_.Name}}, @{N="Count";E={$_.Count}}
)
$report.Add(($ruleTable | Format-Table -AutoSize | Out-String).TrimEnd())
$report.Add("")
$report.Add("Source category counts by suggested bucket:")
$categoryTable = @(
    $reviewRows |
        Group-Object suggested_bucket, source_category |
        Sort-Object Name |
        Select-Object @{N="BucketAndCategory";E={$_.Name}}, @{N="Count";E={$_.Count}}
)
$report.Add(($categoryTable | Format-Table -AutoSize | Out-String).TrimEnd())
$report.Add("")
$report.Add(("Unresolved names (manual review): {0}" -f $manualRows.Count))
foreach ($row in $manualRows) {
    $report.Add(("[{0}] {1} <{2}>" -f $row.row_number, $row.cpu_name, $row.source_category))
}
$report.Add("")
$report.Add("Candidate names by suggested bucket:")
foreach ($group in ($reviewRows | Where-Object { $_.suggested_bucket -ne "needs_manual_review" } | Group-Object suggested_bucket | Sort-Object Name)) {
    $report.Add("")
    $report.Add(("--- {0} ({1}) ---" -f $group.Name, $group.Count))
    foreach ($row in ($group.Group | Sort-Object cpu_name)) {
        $report.Add(("[{0}] {1} | {2} | {3}" -f $row.row_number, $row.cpu_name, $row.source_category, $row.matched_rule))
    }
}
$report.Add("")
$report.Add("Suggestions are heuristic triage, not verified product identities or DB-import approval.")
$report.Add("The input CSV and databases are not modified.")
$report | Set-Content -LiteralPath $reportPath -Encoding UTF8

Write-Host ""
Write-Host "CPU candidate audit v4 - review suggestions only" -ForegroundColor Green
Write-Host ("Input rows: {0}" -f $rows.Count)
Write-Host ("Rows selected for v4 review: {0}" -f $sourceRows.Count)
Write-Host ("Suggested bucket counts:")
$bucketTable | Format-Table -AutoSize
Write-Host ("Unresolved names: {0}" -f $manualRows.Count)
Write-Host ""
Write-Host "Output files:"
Write-Host ("All suggestions : {0}" -f $allCsvPath)
Write-Host ("Manual review   : {0}" -f $manualCsvPath)
Write-Host ("Full report     : {0}" -f $reportPath)
Write-Host ""
Write-Host "Input CSV and databases were not modified."
Write-Host "Suggestions are heuristic triage, not verified product identities or DB-import approval."
; Reason = "Unisoc model-code SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_model"; Pattern = '^(?:(?:Qualcomm(?: Technologies, Inc\.?)?|QTI|QCT|Dragonwing)\s+)?(?:APQ|MSM|QCM|QCS|SA|SC|SDM|SM|SDA|SXR|QM)\s*\d+[A-Z0-9]*(?:[-_][A-Z0-9]+)*(?:\s|$)'; Reason = "Qualcomm platform model-number SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_bare"; Pattern = '^(?:SM|MSM|APQ|SDM|QCM|QCS|SDA|SC)\d{4,}[A-Z0-9]*(?:[-_][A-Z0-9]+)*$'; Reason = "Bare Qualcomm model-code SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "apple_a_series"; Pattern = '^Apple\s+A\d+[XZ]?(?:\s+Bionic)?$'; Reason = "Apple A-series application processor candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_exynos"; Pattern = '^(?:Samsung\s+)?(?:EXYNOS|Exynos)\s*\d+[A-Z0-9]*$|^Samsung Technologies, Inc Exynos E\d+$'; Reason = "Samsung Exynos SoC model candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_s5e"; Pattern = '^(?:Samsung\s+)?s5e\d{4,}$'; Reason = "Samsung application processor code candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "kirin_hisilicon"; Pattern = '^(?:vendor\s+)?Kirin\d+[A-Z0-9]*$|^hi\d{4,}[A-Z0-9]*$'; Reason = "HiSilicon SoC model candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "google_tensor"; Pattern = '^Google\s+(?:GS\d+|Tensor(?:\s+G\d+)?)$'; Reason = "Google Tensor platform SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "broadcom"; Pattern = '^(?:BCM\d+|Broadcom STB)(?:\s|$)'; Reason = "Broadcom platform SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nxp_imx"; Pattern = '^(?:(?:nxp\s+)?i\.?MX|IMX)\d+[A-Z0-9]*$'; Reason = "NXP i.MX application processor candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nvidia_tegra"; Pattern = '^(?:Nvidia|NVIDIA)\s+Tegra\s+T\d+$'; Reason = "NVIDIA Tegra SoC candidate" }
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "other_soc_codes"; Pattern = '^(?:天玑\d+|sun\d+iw\w+|OMAP\d+|PXA\d+)$'; Reason = "Embedded or mobile platform model-code candidate" }

    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_turion"; Pattern = '^AMD\s+Turion'; Reason = "AMD Turion CPU product candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_pro_a"; Pattern = '^AMD\s+PRO\s+A\d+[-\w]*'; Reason = "AMD PRO A-series APU candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_legacy"; Pattern = '^(?:AMD-K6(?:-III)?|AMD\s+K6|Dual-Core AMD Opteron|\[Dual CPU\]\s+Dual-Core AMD Opteron)'; Reason = "AMD legacy CPU product-family candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_other_apu"; Pattern = '^AMD\s+(?:R-\d+[A-Z]?\s+APU|V\d{3}|Z-\d+\s+APU|QC-\d+|RX-\d+[A-Z]+)'; Reason = "AMD embedded or mobile APU candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_embedded_ryzen"; Pattern = '^Embedded Ryzen\s+'; Reason = "AMD Embedded Ryzen product candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_product_typo"; Pattern = '^Intel\s+CoreT\s+i\d+-\d+[A-Z]+$|^Intel\s+CoreTM\s+Ultra\s+\d+\s+\d+[A-Z]+$|^Intel\s+Ultra\s+\d+\s+\d+[A-Z]+$'; Reason = "Intel Core or Ultra product-name candidate with formatting variation" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_legacy_mobile"; Pattern = '^Intel\s+(?:T\d{4}|U4100)(?:\s|$)'; Reason = "Intel legacy mobile CPU candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "server_cpu_families"; Pattern = '^(?:Ampere Altra Max|Hygon\s+(?:Chengdu-v2|Dharma-v2|Dhyana)|Loongson-\d|(?:\[Dual CPU\]\s+)?Montage Jintide|Microsoft SQ[123]|Cobalt 100)$'; Reason = "Named server or ARM CPU family candidate" }
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "phytium_kunpeng_xgene"; Pattern = '^ARM\s+(?:HUAWEI,)?(?:Kunpeng[- ]?920|Phytium[, -]?(?:D\d{4}-\d|FT-?\d|FTC\d+)|FT-?\d{4}[+-]?\d*|X-Gene)'; Reason = "Named ARM server CPU family candidate; identity needs later verification" }
)

$reviewRows = New-Object System.Collections.Generic.List[object]
foreach ($row in $sourceRows) {
    $name = [string]$row.cpu_name_normalized
    $bucket = "needs_manual_review"
    $ruleName = "no_safe_rule"
    $reason = "No conservative name-pattern rule matched"

    foreach ($rule in $rules) {
        if ($name -match $rule.Pattern) {
            $bucket = $rule.Bucket
            $ruleName = $rule.Rule
            $reason = $rule.Reason
            break
        }
    }

    $reviewRows.Add([PSCustomObject]@{
        row_number = $row.row_number
        cpu_name = $row.cpu_name_original
        source_category = $row.source_category
        suggested_bucket = $bucket
        matched_rule = $ruleName
        suggestion_reason = $reason
    })
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    throw "OutputDirectory cannot be empty."
}
if (-not (Test-Path -LiteralPath $OutputDirectory -PathType Container)) {
    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
}

$baseName = "cpu_candidate_audit_v4_{0}" -f $timestamp
$allCsvPath = Join-Path $OutputDirectory ($baseName + "_all_suggestions.csv")
$manualCsvPath = Join-Path $OutputDirectory ($baseName + "_manual_review.csv")
$reportPath = Join-Path $OutputDirectory ($baseName + "_report.txt")

$reviewRows |
    Sort-Object suggested_bucket, cpu_name |
    Export-Csv -LiteralPath $allCsvPath -NoTypeInformation -Encoding UTF8

$manualRows = @(
    $reviewRows |
        Where-Object { $_.suggested_bucket -eq "needs_manual_review" } |
        Sort-Object cpu_name
)
$manualRows |
    Export-Csv -LiteralPath $manualCsvPath -NoTypeInformation -Encoding UTF8

$report = New-Object System.Collections.Generic.List[string]
$report.Add("CPU candidate audit v4 - review suggestions only")
$report.Add(("Generated: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss")))
$report.Add(("Input CSV: {0}" -f (Resolve-Path -LiteralPath $InputPath).Path))
$report.Add(("Input rows: {0}" -f $rows.Count))
$report.Add(("Rows selected for v4 review (needs_manual_review): {0}" -f $sourceRows.Count))
$report.Add("")
$report.Add("Suggested bucket counts:")
$bucketTable = @(
    $reviewRows |
        Group-Object suggested_bucket |
        Sort-Object Name |
        Select-Object @{N="Bucket";E={$_.Name}}, @{N="Count";E={$_.Count}}
)
$report.Add(($bucketTable | Format-Table -AutoSize | Out-String).TrimEnd())
$report.Add("")
$report.Add("Rule counts:")
$ruleTable = @(
    $reviewRows |
        Where-Object { $_.matched_rule -ne "no_safe_rule" } |
        Group-Object matched_rule |
        Sort-Object Name |
        Select-Object @{N="Rule";E={$_.Name}}, @{N="Count";E={$_.Count}}
)
$report.Add(($ruleTable | Format-Table -AutoSize | Out-String).TrimEnd())
$report.Add("")
$report.Add("Source category counts by suggested bucket:")
$categoryTable = @(
    $reviewRows |
        Group-Object suggested_bucket, source_category |
        Sort-Object Name |
        Select-Object @{N="BucketAndCategory";E={$_.Name}}, @{N="Count";E={$_.Count}}
)
$report.Add(($categoryTable | Format-Table -AutoSize | Out-String).TrimEnd())
$report.Add("")
$report.Add(("Unresolved names (manual review): {0}" -f $manualRows.Count))
foreach ($row in $manualRows) {
    $report.Add(("[{0}] {1} <{2}>" -f $row.row_number, $row.cpu_name, $row.source_category))
}
$report.Add("")
$report.Add("Candidate names by suggested bucket:")
foreach ($group in ($reviewRows | Where-Object { $_.suggested_bucket -ne "needs_manual_review" } | Group-Object suggested_bucket | Sort-Object Name)) {
    $report.Add("")
    $report.Add(("--- {0} ({1}) ---" -f $group.Name, $group.Count))
    foreach ($row in ($group.Group | Sort-Object cpu_name)) {
        $report.Add(("[{0}] {1} | {2} | {3}" -f $row.row_number, $row.cpu_name, $row.source_category, $row.matched_rule))
    }
}
$report.Add("")
$report.Add("Suggestions are heuristic triage, not verified product identities or DB-import approval.")
$report.Add("The input CSV and databases are not modified.")
$report | Set-Content -LiteralPath $reportPath -Encoding UTF8

Write-Host ""
Write-Host "CPU candidate audit v4 - review suggestions only" -ForegroundColor Green
Write-Host ("Input rows: {0}" -f $rows.Count)
Write-Host ("Rows selected for v4 review: {0}" -f $sourceRows.Count)
Write-Host ("Suggested bucket counts:")
$bucketTable | Format-Table -AutoSize
Write-Host ("Unresolved names: {0}" -f $manualRows.Count)
Write-Host ""
Write-Host "Output files:"
Write-Host ("All suggestions : {0}" -f $allCsvPath)
Write-Host ("Manual review   : {0}" -f $manualCsvPath)
Write-Host ("Full report     : {0}" -f $reportPath)
Write-Host ""
Write-Host "Input CSV and databases were not modified."
Write-Host "Suggestions are heuristic triage, not verified product identities or DB-import approval."
