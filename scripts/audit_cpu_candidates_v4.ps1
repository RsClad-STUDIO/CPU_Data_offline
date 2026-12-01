[CmdletBinding()]
param(
    [string]$InputPath = (Join-Path $env:TEMP "cpu_candidate_audit_v3.csv")
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $InputPath -PathType Leaf)) {
    throw "Version 3 audit CSV not found: $InputPath"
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
        throw "Required column '$column' is missing. Specify the Version 3 audit CSV."
    }
}

# This script creates review suggestions only. It never changes the input CSV or a database.
$rules = @(
    [PSCustomObject]@{ Bucket = "virtual_or_emulated"; Rule = "virtual_android"; Pattern = '^(?:Android virtual|AOSP ranchu|virt-\d|StratoVirt)(?:\s|$)' ; Reason = "Explicit virtual machine or Android emulator identifier" },
    [PSCustomObject]@{ Bucket = "architecture_or_generic"; Rule = "generic_identifier"; Pattern = '^(?:686 Gen|CentaurHauls(?:\s|$)|General Purpose$|High Performance Datacenter v|JMJWOA-Generic-|vendor Unknow$)' ; Reason = "Generic, CPUID-vendor, or non-specific identifier" },
    [PSCustomObject]@{ Bucket = "core_design"; Rule = "arm_core_design"; Pattern = '^ARM\s+Cortex-(?:A|X)\d' ; Reason = "ARM Cortex core-design name rather than a complete CPU product name" },
    [PSCustomObject]@{ Bucket = "core_design"; Rule = "exynos_core_design"; Pattern = '^ARM\s+exynos-m\d' ; Reason = "Exynos CPU core-design identifier" },

    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "mediatek_prefixed"; Pattern = '^(?:MediaTek|Mediatek)\s+(?:MT|MTK|DM)\d+[A-Z0-9]*(?:[-_][A-Z0-9]+)*(?:\s|$)' ; Reason = "MediaTek model-number SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "mediatek_bare"; Pattern = '^(?:MTK?\d{4,}|MT\d{4,}[A-Z0-9]*(?:[-_][A-Z0-9]+)*)$' ; Reason = "Bare MediaTek MT/MTK model-code candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "unisoc"; Pattern = '^(?:T\d{3,4}[A-Z]?(?:-[A-Za-z]+)?|UIS\d+[A-Z]?|SC9863A)
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_sm_bare"; Pattern = '^(?:SM|MSM|APQ|SDM|QCM|QCS|SDA|SC)\d{4,}[A-Z0-9]*(?:[-_][A-Z0-9]+)*$' ; Reason = "Bare Qualcomm-platform model-code candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "apple_a_series"; Pattern = '^Apple\s+A\d+[XZ]?(?:\s+Bionic)?$' ; Reason = "Apple A-series application-processor candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_exynos"; Pattern = '^(?:Samsung\s+)?(?:EXYNOS|Exynos)\s*\d+[A-Z0-9]*$|^Samsung Technologies, Inc Exynos E\d+$' ; Reason = "Samsung Exynos SoC model candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_s5e"; Pattern = '^(?:Samsung\s+)?s5e\d{4,}$' ; Reason = "Samsung application-processor platform code candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "kirin_hisilicon"; Pattern = '^(?:vendor\s+)?Kirin\d+[A-Z0-9]*$|^hi\d{4,}[A-Z0-9]*$' ; Reason = "HiSilicon Kirin or HiSilicon platform SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "google_tensor"; Pattern = '^Google\s+(?:GS\d+|Tensor(?:\s+G\d+)?)$' ; Reason = "Google Tensor platform SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "broadcom"; Pattern = '^(?:BCM\d+|Broadcom STB)(?:\s|$)' ; Reason = "Broadcom platform SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nxp_imx"; Pattern = '^(?:(?:nxp\s+)?i\.?MX|IMX)\d+[A-Z0-9]*$' ; Reason = "NXP i.MX application-processor candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nvidia_tegra"; Pattern = '^(?:Nvidia|NVIDIA)\s+Tegra\s+T\d+$' ; Reason = "NVIDIA Tegra SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "other_soc_codes"; Pattern = '^(?:天玑\d+|sun\d+iw\w+|OMAP\d+|PXA\d+)$' ; Reason = "Embedded/mobile platform model-code candidate" },

    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_turion"; Pattern = '^AMD\s+Turion' ; Reason = "AMD Turion named CPU product candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_pro_a"; Pattern = '^AMD\s+PRO\s+A\d+[-\w]*' ; Reason = "AMD PRO A-series named APU product candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_legacy"; Pattern = '^(?:AMD-K6(?:-III)?|AMD\s+K6|Dual-Core AMD Opteron|\[Dual CPU\]\s+Dual-Core AMD Opteron)' ; Reason = "AMD legacy CPU product-family candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_other_apu"; Pattern = '^AMD\s+(?:R-\d+[A-Z]?\s+APU|V\d{3}|Z-\d+\s+APU|QC-\d+|RX-\d+[A-Z]+)' ; Reason = "AMD embedded/mobile APU or CPU model candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_embedded_ryzen"; Pattern = '^Embedded Ryzen\s+' ; Reason = "AMD Embedded Ryzen product candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_product_typo"; Pattern = '^Intel\s+CoreT\s+i\d+-\d+[A-Z]+$|^Intel\s+CoreTM\s+Ultra\s+\d+\s+\d+[A-Z]+$|^Intel\s+Ultra\s+\d+\s+\d+[A-Z]+$' ; Reason = "Intel Core/Ultra product-name candidate with benchmark text formatting variation" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_legacy_mobile"; Pattern = '^Intel\s+(?:T\d{4}|U4100)(?:\s|$)' ; Reason = "Intel legacy mobile CPU model candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "server_cpu_families"; Pattern = '^(?:Ampere Altra Max|Hygon\s+(?:Chengdu-v2|Dharma-v2|Dhyana)|Loongson-\d|(?:\[Dual CPU\]\s+)?Montage Jintide|Microsoft SQ[123]|Cobalt 100)$' ; Reason = "Named server or ARM CPU product-family candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "phytium_kunpeng_xgene"; Pattern = '^ARM\s+(?:HUAWEI,)?(?:Kunpeng[- ]?920|Phytium[, -]?(?:D\d{4}-\d|FT-?\d|FTC\d+)|FT-?\d{4}[+-]?\d*|X-Gene)' ; Reason = "Named ARM server CPU family candidate; product-vs-SoC identity needs later verification" }
)

$reviewRows = New-Object System.Collections.Generic.List[object]
foreach ($row in $rows) {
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

Write-Host ""
Write-Host "CPU candidate audit v4 - review suggestions only" -ForegroundColor Green
Write-Host ("Input rows: {0}" -f $rows.Count)
Write-Host "No files are created. The input CSV and databases are not modified."
Write-Host ""
Write-Host "Suggested bucket counts:"
$reviewRows |
    Group-Object suggested_bucket |
    Sort-Object Name |
    Select-Object @{N="Bucket";E={$_.Name}}, @{N="Count";E={$_.Count}} |
    Format-Table -AutoSize

Write-Host "Rule counts:"
$reviewRows |
    Where-Object { $_.matched_rule -ne "no_safe_rule" } |
    Group-Object matched_rule |
    Sort-Object Name |
    Select-Object @{N="Rule";E={$_.Name}}, @{N="Count";E={$_.Count}} |
    Format-Table -AutoSize

Write-Host "Source category counts by suggested bucket:"
$reviewRows |
    Group-Object suggested_bucket, source_category |
    Sort-Object Name |
    Select-Object @{N="BucketAndCategory";E={$_.Name}}, @{N="Count";E={$_.Count}} |
    Format-Table -AutoSize

Write-Host "Unresolved names (manual review):"
$reviewRows |
    Where-Object { $_.suggested_bucket -eq "needs_manual_review" } |
    Sort-Object cpu_name |
    ForEach-Object {
        Write-Host ("[{0}] {1} <{2}>" -f $_.row_number, $_.cpu_name, $_.source_category)
    }

Write-Host ""
Write-Host "Candidate names by suggested bucket:"
$reviewRows |
    Where-Object { $_.suggested_bucket -ne "needs_manual_review" } |
    Group-Object suggested_bucket |
    Sort-Object Name |
    ForEach-Object {
        Write-Host ""
        Write-Host ("--- {0} ({1}) ---" -f $_.Name, $_.Count)
        $_.Group |
            Sort-Object cpu_name |
            ForEach-Object {
                Write-Host ("[{0}] {1} | {2}" -f $_.row_number, $_.cpu_name, $_.matched_rule)
            }
    }

Write-Host ""
Write-Host "Important: suggestions are heuristic triage, not verified product identities or DB-import approval."
Write-Host "Review the proposed buckets before changing any classification rules."
 ; Reason = "Unisoc model-code SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_model"; Pattern = '^(?:(?:Qualcomm(?: Technologies, Inc\.?)?|QTI|QCT|Dragonwing)\s+)?(?:APQ|MSM|QCM|QCS|SA|SC|SDM|SM|SDA|SXR|QM)\s*\d+[A-Z0-9]*(?:[-_][A-Z0-9]+)*(?:\s|$)' ; Reason = "Qualcomm-platform model-number SoC candidate; device suffix may be present" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "qualcomm_sm_bare"; Pattern = '^(?:SM|MSM|APQ|SDM|QCM|QCS|SDA|SC)\d{4,}[A-Z0-9]*(?:[-_][A-Z0-9]+)*$' ; Reason = "Bare Qualcomm-platform model-code candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "apple_a_series"; Pattern = '^Apple\s+A\d+[XZ]?(?:\s+Bionic)?$' ; Reason = "Apple A-series application-processor candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_exynos"; Pattern = '^(?:Samsung\s+)?(?:EXYNOS|Exynos)\s*\d+[A-Z0-9]*$|^Samsung Technologies, Inc Exynos E\d+$' ; Reason = "Samsung Exynos SoC model candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "samsung_s5e"; Pattern = '^(?:Samsung\s+)?s5e\d{4,}$' ; Reason = "Samsung application-processor platform code candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "kirin_hisilicon"; Pattern = '^(?:vendor\s+)?Kirin\d+[A-Z0-9]*$|^hi\d{4,}[A-Z0-9]*$' ; Reason = "HiSilicon Kirin or HiSilicon platform SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "google_tensor"; Pattern = '^Google\s+(?:GS\d+|Tensor(?:\s+G\d+)?)$' ; Reason = "Google Tensor platform SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "unisoc"; Pattern = '^(?:T\d{3,4}(?:-[A-Za-z]+)?|UIS\d+[A-Z]?|SC9863A)$' ; Reason = "Unisoc model-code SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "broadcom"; Pattern = '^(?:BCM\d+|Broadcom STB)(?:\s|$)' ; Reason = "Broadcom platform SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nxp_imx"; Pattern = '^(?:(?:nxp\s+)?i\.?MX|IMX)\d+[A-Z0-9]*$' ; Reason = "NXP i.MX application-processor candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "nvidia_tegra"; Pattern = '^(?:Nvidia|NVIDIA)\s+Tegra\s+T\d+$' ; Reason = "NVIDIA Tegra SoC candidate" },
    [PSCustomObject]@{ Bucket = "soc_embedded_product"; Rule = "other_soc_codes"; Pattern = '^(?:天玑\d+|sun\d+iw\w+|OMAP\d+|PXA\d+)$' ; Reason = "Embedded/mobile platform model-code candidate" },

    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_turion"; Pattern = '^AMD\s+Turion' ; Reason = "AMD Turion named CPU product candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_pro_a"; Pattern = '^AMD\s+PRO\s+A\d+[-\w]*' ; Reason = "AMD PRO A-series named APU product candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_legacy"; Pattern = '^(?:AMD-K6(?:-III)?|AMD\s+K6|Dual-Core AMD Opteron|\[Dual CPU\]\s+Dual-Core AMD Opteron)' ; Reason = "AMD legacy CPU product-family candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_other_apu"; Pattern = '^AMD\s+(?:R-\d+[A-Z]?\s+APU|V\d{3}|Z-\d+\s+APU|QC-\d+|RX-\d+[A-Z]+)' ; Reason = "AMD embedded/mobile APU or CPU model candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "amd_embedded_ryzen"; Pattern = '^Embedded Ryzen\s+' ; Reason = "AMD Embedded Ryzen product candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_product_typo"; Pattern = '^Intel\s+CoreT\s+i\d+-\d+[A-Z]+$|^Intel\s+CoreTM\s+Ultra\s+\d+\s+\d+[A-Z]+$|^Intel\s+Ultra\s+\d+\s+\d+[A-Z]+$' ; Reason = "Intel Core/Ultra product-name candidate with benchmark text formatting variation" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "intel_legacy_mobile"; Pattern = '^Intel\s+(?:T\d{4}|U4100)(?:\s|$)' ; Reason = "Intel legacy mobile CPU model candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "server_cpu_families"; Pattern = '^(?:Ampere Altra Max|Hygon\s+(?:Chengdu-v2|Dharma-v2|Dhyana)|Loongson-\d|(?:\[Dual CPU\]\s+)?Montage Jintide|Microsoft SQ[123]|Cobalt 100)$' ; Reason = "Named server or ARM CPU product-family candidate" },
    [PSCustomObject]@{ Bucket = "named_cpu_product"; Rule = "phytium_kunpeng_xgene"; Pattern = '^ARM\s+(?:HUAWEI,)?(?:Kunpeng[- ]?920|Phytium[, -]?(?:D\d{4}-\d|FT-?\d|FTC\d+)|FT-?\d{4}[+-]?\d*|X-Gene)' ; Reason = "Named ARM server CPU family candidate; product-vs-SoC identity needs later verification" }
)

$reviewRows = New-Object System.Collections.Generic.List[object]
foreach ($row in $rows) {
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

Write-Host ""
Write-Host "CPU candidate audit v4 - review suggestions only" -ForegroundColor Green
Write-Host ("Input rows: {0}" -f $rows.Count)
Write-Host "No files are created. The input CSV and databases are not modified."
Write-Host ""
Write-Host "Suggested bucket counts:"
$reviewRows |
    Group-Object suggested_bucket |
    Sort-Object Name |
    Select-Object @{N="Bucket";E={$_.Name}}, @{N="Count";E={$_.Count}} |
    Format-Table -AutoSize

Write-Host "Rule counts:"
$reviewRows |
    Where-Object { $_.matched_rule -ne "no_safe_rule" } |
    Group-Object matched_rule |
    Sort-Object Name |
    Select-Object @{N="Rule";E={$_.Name}}, @{N="Count";E={$_.Count}} |
    Format-Table -AutoSize

Write-Host "Source category counts by suggested bucket:"
$reviewRows |
    Group-Object suggested_bucket, source_category |
    Sort-Object Name |
    Select-Object @{N="BucketAndCategory";E={$_.Name}}, @{N="Count";E={$_.Count}} |
    Format-Table -AutoSize

Write-Host "Unresolved names (manual review):"
$reviewRows |
    Where-Object { $_.suggested_bucket -eq "needs_manual_review" } |
    Sort-Object cpu_name |
    ForEach-Object {
        Write-Host ("[{0}] {1} <{2}>" -f $_.row_number, $_.cpu_name, $_.source_category)
    }

Write-Host ""
Write-Host "Candidate names by suggested bucket:"
$reviewRows |
    Where-Object { $_.suggested_bucket -ne "needs_manual_review" } |
    Group-Object suggested_bucket |
    Sort-Object Name |
    ForEach-Object {
        Write-Host ""
        Write-Host ("--- {0} ({1}) ---" -f $_.Name, $_.Count)
        $_.Group |
            Sort-Object cpu_name |
            ForEach-Object {
                Write-Host ("[{0}] {1} | {2}" -f $_.row_number, $_.cpu_name, $_.matched_rule)
            }
    }

Write-Host ""
Write-Host "Important: suggestions are heuristic triage, not verified product identities or DB-import approval."
Write-Host "Review the proposed buckets before changing any classification rules."
