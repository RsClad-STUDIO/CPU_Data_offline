#requires -Version 5.1
<#
.SYNOPSIS
    Read-only V5 review suggestions for the V4 manual-review CSV.
.DESCRIPTION
    Preserves source fields, adds conservative dispositions, and leaves unmapped
    entries unverified. Does not access SQLite, modify source files, or use network.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$InputPath,
    [Parameter()]
    [ValidateNotNullOrEmpty()]
    [string]$OutputDirectory = [System.IO.Path]::GetTempPath()
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

function Add-Review {
    param(
        [int]$Row, [string]$Name, [string]$Disposition,
        [string]$NormalizedName, [string]$Eligible,
        [string]$EvidenceLevel, [string]$EvidenceUrl, [string]$Reason
    )
    $key = [string]$Row
    if ($script:ReviewMap.ContainsKey($key)) { throw "Duplicate V5 mapping: $key" }
    $script:ReviewMap[$key] = [PSCustomObject]@{
        cpu_name = $Name
        review_disposition = $Disposition
        normalized_candidate_name = $NormalizedName
        cpu_catalog_eligible = $Eligible
        evidence_level = $EvidenceLevel
        evidence_url = $EvidenceUrl
        review_reason = $Reason
    }
}
$script:ReviewMap = @{}

# CPU / SoC product candidates. "pending" means not approved for ingestion.
Add-Review 6068 "[Dual CPU] Montage Jintide C6348" "cpu_product" "Montage Jintide C6348" "pending" "reputable_secondary" "https://www.cpubenchmark.net/cpu.php?cpu=Montage+Jintide+C6348&cpuCount=2&id=5907" "Server CPU candidate; separate the dual-CPU system count from the model name."
Add-Review 851 "[Quad CPU] AMD Instinct MI300A Accelerator" "soc_product" "AMD Instinct MI300A" "pending" "manufacturer_primary" "https://www.amd.com/en/products/accelerators/instinct/mi300/mi300a.html" "CPU-GPU APU/accelerator; catalog needs an APU/accelerator distinction."
Add-Review 1882 "AMD Z-01" "cpu_product" "AMD Z-01 APU" "pending" "name_inference_only" "" "Known Z-Series APU candidate; attach a stronger primary reference before acceptance."
Add-Review 1898 "Ampere ARM - 192 Core 3200 MHz" "cpu_product" "AmpereOne A192" "pending" "manufacturer_primary" "https://amperecomputing.com/products/processors" "192-core count is consistent with AmpereOne; source text is descriptive, not a formal SKU."
Add-Review 1978 "ARM Ampere-1a 192 Core 2600 MHz" "cpu_product" "AmpereOne A192" "pending" "manufacturer_primary" "https://amperecomputing.com/products/processors" "Ampere-1a is associated with the AmpereOne 192-core platform; exact SKU normalization needs corroboration."
Add-Review 2004 "ARM CIX P1 CD8180 7 Core 2500 MHz" "soc_product" "CIX P1 / CD8180" "pending" "reputable_secondary" "https://sbcwiki.com/docs/soc-manufacturers/cix/cd8180-p1/" "CIX P1/CD8180 SoC candidate; benchmark core/clock details are not part of model identity."
Add-Review 2293 "CIX P1 CD8180" "soc_product" "CIX P1 / CD8180" "pending" "reputable_secondary" "https://sbcwiki.com/docs/soc-manufacturers/cix/cd8180-p1/" "SoC candidate; source category is not proof of product class."
Add-Review 2294 "CIX P1 CP8180" "soc_product" "CIX P1 / CP8180" "pending" "reputable_secondary" "https://sbcwiki.com/docs/soc-manufacturers/cix/cd8180-p1/boards/minisforum-ms-r1/" "CIX P1-related designation; equivalence to CD8180 needs vendor confirmation."
Add-Review 2385 "Intel 300" "cpu_product" "Intel Processor 300" "yes" "manufacturer_primary" "https://www.intel.com/content/www/us/en/ark/products/series/231726/intel-processor.html" "Intel ARK product family."
Add-Review 2386 "Intel 300T" "cpu_product" "Intel Processor 300T" "yes" "manufacturer_primary" "https://www.intel.com/content/www/us/en/ark/products/series/231726/intel-processor.html" "Intel ARK product family; confirm exact suffix page during ingestion."
Add-Review 4323 "Intel U300" "cpu_product" "Intel Processor U300" "yes" "manufacturer_primary" "https://www.intel.com/content/www/us/en/ark/products/series/232165/intel-processor-u-series.html" "Intel U-series product."
Add-Review 4324 "Intel U300E" "cpu_product" "Intel Processor U300E" "yes" "manufacturer_primary" "https://www.intel.com/content/www/us/en/products/sku/233393/intel-processor-u300e-8m-cache-up-to-4-30-ghz/specifications.html" "Intel ARK exact product page."
Add-Review 4325 "Intel U300L" "cpu_product" "Intel Processor U300L" "yes" "manufacturer_primary" "https://www.intel.com/content/www/us/en/products/sku/239172/intel-processor-u300l-8m-cache-up-to-4-40-ghz/specifications.html" "Intel ARK exact product page."
Add-Review 5791 "JLQ JR510" "soc_product" "JLQ JR510" "yes" "manufacturer_primary" "https://www.jlq.com/en/images/products/ja310/jr510.pdf" "JLQ product brief identifies JR510 as a smartphone SoC."
Add-Review 5793 "KX-U6580@2.5GHz" "cpu_product" "Zhaoxin KaiXian KX-U6580" "pending" "reputable_secondary" "https://kmecsone.jp/product/kino-kx-u6580/" "KX-U6580 CPU candidate; confirm against vendor documentation."
Add-Review 5795 "Loongson-3A6000" "cpu_product" "Loongson 3A6000" "yes" "manufacturer_primary" "https://www.loongson.cn/EN/product/show?id=11" "Loongson official product page."
Add-Review 5978 "Microsoft SQ1 @ 3.0 GHz" "soc_product" "Microsoft SQ1" "pending" "name_inference_only" "" "Microsoft-branded ARM processor/SoC candidate; distinguish SoC from conventional desktop CPU."
Add-Review 5979 "Microsoft SQ2 @ 3.15 GHz" "soc_product" "Microsoft SQ2" "pending" "name_inference_only" "" "Microsoft-branded ARM processor/SoC candidate; distinguish SoC from conventional desktop CPU."
Add-Review 5980 "Microsoft SQ3 @ 3.0 GHz" "soc_product" "Microsoft SQ3" "pending" "name_inference_only" "" "Microsoft-branded ARM processor/SoC candidate; distinguish SoC from conventional desktop CPU."
Add-Review 6066 "Montage Jintide C4215R" "cpu_product" "Montage Jintide C4215R" "pending" "reputable_secondary" "https://www.cpubenchmark.net/cpu.php?cpu=Montage+Jintide+C4215R" "Server CPU candidate; obtain manufacturer datasheet before final acceptance."
Add-Review 6067 "Montage Jintide C5418Y" "cpu_product" "Montage Jintide C5418Y" "pending" "reputable_secondary" "https://www.cpubenchmark.net/cpu.php?id=6055" "Server CPU candidate; obtain manufacturer datasheet before final acceptance."
Add-Review 6532 'Samsung "Exynos 9610"' "soc_product" "Samsung Exynos 9610" "pending" "name_inference_only" "" "Explicit Exynos model designation; attach official product evidence before acceptance."
Add-Review 6639 "Snapdragon888" "soc_product" "Qualcomm Snapdragon 888" "pending" "name_inference_only" "" "Likely spacing/brand normalization; verify against Qualcomm documentation."
Add-Review 6678 "Synaptics VS640" "soc_product" "Synaptics VS640" "yes" "manufacturer_primary" "https://www.synaptics.com/assets/product-brief/vs640-ultra-hd-set-top-box-soc" "Synaptics product brief identifies VS640 as a set-top-box SoC."
Add-Review 6679 "Synaptics VS680" "soc_product" "Synaptics VS680" "yes" "manufacturer_primary" "https://www.synaptics.com/assets/product-brief/vs680-uhd-smart-display-soc" "Synaptics product brief identifies VS680 as a smart-display SoC."
Add-Review 6806 "Welcome SC9863A" "soc_product" "Unisoc SC9863A" "pending" "reputable_secondary" "https://www.deviceinfo.app/soc/unisoc/" "Vendor/device prefix precedes a Unisoc SoC designation; retain original source text."
Add-Review 6807 "XRing O1" "soc_product" "XRing O1" "pending" "name_inference_only" "" "SoC product-name candidate; attach manufacturer evidence before acceptance."

# Architecture / generic / virtual labels.
Add-Review 852 "AMD K7" "core_design" "AMD K7 architecture" "no" "name_inference_only" "" "Architecture/family designation, not a unique CPU SKU."
Add-Review 1886 "AMD-K7" "core_design" "AMD K7 architecture" "no" "name_inference_only" "" "Architecture/family designation, not a unique CPU SKU."
Add-Review 1977 "ARM Ampere-1 4 Core 0 MHz" "unverified" "" "pending" "name_inference_only" "" "Core count/clock do not establish a matching AmpereOne SKU."
Add-Review 1981 "ARM Apple M5 Ultra 30 Core 0 MHz" "unverified" "" "pending" "none" "" "No corroborating Apple product evidence attached."
Add-Review 1982 "ARM Apple M5 Ultra 36 Core 0 MHz" "unverified" "" "pending" "none" "" "No corroborating Apple product evidence attached."
Add-Review 1983 "ARM Apple M6 12 Core 0 MHz" "unverified" "" "pending" "none" "" "No corroborating Apple product evidence attached."
Add-Review 2284 "C-QuadCore C4600@2.0GHz" "unverified" "" "pending" "none" "" "Generic core-count/clock string; no vendor/model identity."
Add-Review 2355 "HP Hexa-Core 2.0GHz" "unverified" "" "pending" "none" "" "Generic core-count/clock string; no unique CPU model."
Add-Review 2381 "Intel 1300 @ 1.66GHz" "unverified" "" "pending" "name_inference_only" "" "Incomplete Intel model label; no unique official SKU identified."
Add-Review 2382 "Intel 1400 @ 1.83GHz" "unverified" "" "pending" "name_inference_only" "" "Incomplete Intel model label; no unique official SKU identified."
Add-Review 2383 "Intel 1500 @ 2.00GHz" "unverified" "" "pending" "name_inference_only" "" "Incomplete Intel model label; no unique official SKU identified."
Add-Review 2384 "Intel 2.80GHz" "unverified" "" "pending" "none" "" "Clock-only label; no CPU model identity."
Add-Review 2387 "Intel Arc G3 Extreme" "unverified" "" "pending" "none" "" "Graphics/platform designation possible; CPU identity not established."
Add-Review 4038 "Intel E3000 @ 3.40GHz" "unverified" "" "pending" "name_inference_only" "" "Incomplete Intel model label; no unique official SKU identified."
Add-Review 6772 "virt-10.0" "virtual_cpu" "virt-10.0" "no" "name_inference_only" "" "Virtual CPU identity, not a physical CPU product."
Add-Review 6773 "virt-10.1" "virtual_cpu" "virt-10.1" "no" "name_inference_only" "" "Virtual CPU identity, not a physical CPU product."
Add-Review 6774 "virt-10.2" "virtual_cpu" "virt-10.2" "no" "name_inference_only" "" "Virtual CPU identity, not a physical CPU product."
Add-Review 6775 "virt-8.2" "virtual_cpu" "virt-8.2" "no" "name_inference_only" "" "Virtual CPU identity, not a physical CPU product."
Add-Review 6776 "virt-9.1" "virtual_cpu" "virt-9.1" "no" "name_inference_only" "" "Virtual CPU identity, not a physical CPU product."
Add-Review 6777 "virt-9.2" "virtual_cpu" "virt-9.2" "no" "name_inference_only" "" "Virtual CPU identity, not a physical CPU product."
Add-Review 1812 "AmD Syzen 5 5500" "typo_candidate" "AMD Ryzen 5 5500" "pending" "name_inference_only" "" "Likely misspelling; preserve original and verify before normalization."

# Devices / boards / platform identifiers.
Add-Review 463 "AMD BC-250" "device_or_board" "" "no" "name_inference_only" "" "Board/system name; identify underlying silicon separately."
Add-Review 469 "AMD Custom 1772" "platform_code" "" "no" "name_inference_only" "" "Custom silicon identifier, not a general retail CPU model."
Add-Review 470 "AMD Custom APU 0932" "platform_code" "" "no" "name_inference_only" "" "Custom APU identifier; associated device/model is not established."
Add-Review 2267 "ASUS Tinker Board 2-2S" "device_or_board" "" "no" "name_inference_only" "" "Single-board computer name; extract installed SoC separately."
Add-Review 2315 "Game Console R35S-R36S" "device_or_board" "" "no" "reputable_secondary" "https://rocknix.org/devices/unbranded/game-console-r35s-r36s/" "Console product family; installed SoC/CPU is a separate entity."
Add-Review 2318 "Giada JHS558 (Android)" "device_or_board" "" "no" "name_inference_only" "" "Android device/board model, not CPU model."
Add-Review 2320 "Google R11 BtWifi Evt1.1" "device_or_board" "" "no" "name_inference_only" "" "Development/engineering board identifier."
Add-Review 2326 "Grandstream GXV3480 Video Phone" "device_or_board" "" "no" "manufacturer_primary" "https://www.grandstream.com/products/ip-video-telephony/ip-video-phones-android/product/gxv3480" "IP video phone product; installed SoC is a separate entity."
Add-Review 2327 "Hardkernel ODROID-N2Plus" "device_or_board" "" "no" "name_inference_only" "" "Single-board computer product name; extract Amlogic SoC separately."
Add-Review 6227 "OMAP4 Espresso board" "device_or_board" "" "no" "name_inference_only" "" "Board/platform label; OMAP4 SoC is a separate product family."
Add-Review 6471 "RK30board" "device_or_board" "" "no" "name_inference_only" "" "Board/platform identifier, not a CPU model."
Add-Review 6475 "ROC-RK3568-PC HDMI (Android)" "device_or_board" "" "no" "name_inference_only" "" "Rockchip-based board name; extract RK3568 SoC separately."
Add-Review 6686 "TES-RK3568 EDP+HDMI (Android)" "device_or_board" "" "no" "name_inference_only" "" "Rockchip-based board/platform string; extract SoC separately."
Add-Review 6689 "UGOOS UT8 Board" "device_or_board" "" "no" "name_inference_only" "" "Board product name; installed SoC is a separate entity."
Add-Review 6808 "XTRONS_IX" "device_or_board" "" "no" "name_inference_only" "" "In-vehicle Android product identifier, not CPU model."
Add-Review 1901 "ap201" "unverified" "" "pending" "none" "" "Ambiguous short identifier; hardware role cannot be established."
Add-Review 2268 "ATC Inc. AC802x" "unverified" "" "pending" "none" "" "Vendor/model string not sufficiently identified."
Add-Review 2278 "ayn CQ8725S" "unverified" "" "pending" "none" "" "Device/vendor identifier; CPU/SoC identity not established."
Add-Review 2329 "Haydn based on Qualcomm Technologies, Inc SM8350" "platform_code" "Qualcomm SM8350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation; preserve SoC separately."
Add-Review 5794 "lisa based Qualcomm Technologies, Inc. SM7325" "platform_code" "Qualcomm SM7325" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 5798 "Mars based on Qualcomm Technologies, Inc SM8350" "platform_code" "Qualcomm SM8350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 5818 "Mediatek Google Hylia unprovisioned design and sku" "platform_code" "" "no" "name_inference_only" "" "Unprovisioned design/SKU label, not a confirmed retail CPU model."
Add-Review 6226 "Odin based on Qualcomm Technologies, Inc SM8350" "platform_code" "Qualcomm SM8350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 6240 "QTI" "vendor_only" "" "no" "none" "" "Vendor abbreviation only; no model identifier."
Add-Review 6309 "Qualcomm" "vendor_only" "" "no" "none" "" "Vendor name only; no model identifier."
Add-Review 6376 "Qualcomm Technologies, Inc" "vendor_only" "" "no" "none" "" "Vendor name only; no model identifier."
Add-Review 6386 "Qualcomm Technologies, Inc ATOLL-AB" "platform_code" "Qualcomm ATOLL-AB" "no" "name_inference_only" "" "Qualcomm platform code; not a confirmed retail CPU model."
Add-Review 6387 "Qualcomm Technologies, Inc BENGAL" "platform_code" "Qualcomm BENGAL" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6388 "Qualcomm Technologies, Inc BENGAL-IOT" "platform_code" "Qualcomm BENGAL-IOT" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6389 "Qualcomm Technologies, Inc BENGALP" "platform_code" "Qualcomm BENGALP" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6390 "Qualcomm Technologies, Inc BENGALP-IOT" "platform_code" "Qualcomm BENGALP-IOT" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6391 "Qualcomm Technologies, Inc KHAJE" "platform_code" "Qualcomm KHAJE" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6392 "Qualcomm Technologies, Inc KONA" "platform_code" "Qualcomm KONA" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6393 "Qualcomm Technologies, Inc KONA-IOT" "platform_code" "Qualcomm KONA-IOT" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6394 "Qualcomm Technologies, Inc LAGOON" "platform_code" "Qualcomm LAGOON" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6395 "Qualcomm Technologies, Inc LITO" "platform_code" "Qualcomm LITO" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6420 "Qualcomm Technologies, Inc SCUBAIIOT" "platform_code" "Qualcomm SCUBAIIOT" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6421 "Qualcomm Technologies, Inc SCUBAPIIOT" "platform_code" "Qualcomm SCUBAPIIOT" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6445 "Qualcomm Technologies, Inc SDMMAGPIE" "platform_code" "Qualcomm SDMMAGPIE" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6446 "Qualcomm Technologies, Inc SDMMAGPIEP" "platform_code" "Qualcomm SDMMAGPIEP" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6465 "Qualcomm Technologies, Inc TRINKET" "platform_code" "Qualcomm TRINKET" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6466 "Qualcomm Technologies, Inc TRINKET-IOT" "platform_code" "Qualcomm TRINKET-IOT" "no" "name_inference_only" "" "Qualcomm platform code; retain as platform metadata."
Add-Review 6469 "redwood based Qualcomm Technologies, Inc. SM7325" "platform_code" "Qualcomm SM7325" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 6470 "Renoir based on Qualcomm Technologies, Inc SM7350" "platform_code" "Qualcomm SM7350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 6533 "Samsung A04S EUR OPEN REV03C board based on EXYNOS" "device_or_board" "" "no" "name_inference_only" "" "Samsung device/build string; chipset suffix incomplete."
Add-Review 6534 "Samsung A13 EUR OPEN REV02B board based on EXYNOS8" "device_or_board" "" "no" "name_inference_only" "" "Samsung device/build string; chipset designation truncated."
Add-Review 6535 "Samsung A13 USA SINGLE REV02B board based on EXYNO" "device_or_board" "" "no" "name_inference_only" "" "Samsung device/build string; chipset designation truncated."
Add-Review 6536 "Samsung C1S EUR OPEN 22 based on EXYNOS990" "device_or_board" "Samsung Exynos 990" "no" "name_inference_only" "" "Device/build identifier with Exynos 990 embedded; separate SoC from board metadata."
Add-Review 6537 "SAMSUNG EXPRESS2" "platform_code" "" "no" "name_inference_only" "" "Samsung platform/device codename, not CPU model."
Add-Review 6538 "Samsung Exynos" "vendor_only" "" "no" "none" "" "SoC family name without a model number."
Add-Review 6565 "Samsung F13 SWA OPEN 00 board based on EXYNOS850" "device_or_board" "Samsung Exynos 850" "no" "name_inference_only" "" "Device/build identifier with Exynos 850 embedded; separate SoC."
Add-Review 6566 "Samsung GrandPrimePlus LTE CIS rev04 board based o" "device_or_board" "" "no" "name_inference_only" "" "Truncated board/build string; chipset cannot safely be recovered."
Add-Review 6567 "Samsung GrandPrimePlus LTE LTN DTV rev04 board bas" "device_or_board" "" "no" "name_inference_only" "" "Truncated board/build string; chipset cannot safely be recovered."
Add-Review 6568 "Samsung GrandPrimePlus LTE LTN OPEN rev04 board ba" "device_or_board" "" "no" "name_inference_only" "" "Truncated board/build string; chipset cannot safely be recovered."
Add-Review 6569 "Samsung J7 Max LTE SWA board based on MT6757V-WL" "device_or_board" "MediaTek MT6757V-WL" "no" "name_inference_only" "" "Samsung device/build identifier with embedded MediaTek SoC model."
Add-Review 6570 "SAMSUNG JF" "platform_code" "" "no" "name_inference_only" "" "Samsung platform/device codename, not CPU model."
Add-Review 6571 "Samsung M13 EUR OPEN REV02 board based on EXYNOS85" "device_or_board" "Samsung Exynos 850" "no" "name_inference_only" "" "Likely truncated Exynos 850 designation; retain as candidate only."
Add-Review 6572 "Samsung M13 SWA INS 00 board based on EXYNOS850" "device_or_board" "Samsung Exynos 850" "no" "name_inference_only" "" "Device/build identifier with Exynos 850 embedded; separate SoC."
Add-Review 6583 "SAMSUNG SERRANO" "platform_code" "" "no" "name_inference_only" "" "Samsung device/platform codename, not CPU model."
Add-Review 6585 "Samsung X1S EUR OPEN 21 based on EXYNOS990" "device_or_board" "Samsung Exynos 990" "no" "name_inference_only" "" "Device/build identifier with Exynos 990 embedded; separate SoC."
Add-Review 6596 "SMDK4x12" "device_or_board" "" "no" "name_inference_only" "" "Samsung development platform/board identifier, not CPU model."
Add-Review 6640 "Sony Mobile fusion3" "platform_code" "" "no" "name_inference_only" "" "Sony device/platform codename, not CPU model."
Add-Review 6672 "Star based on Qualcomm Technologies, Inc SM8350" "platform_code" "Qualcomm SM8350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 6685 "taoyao based Qualcomm Technologies, Inc. Yupik IDP" "platform_code" "Qualcomm Yupik IDP" "no" "name_inference_only" "" "Internal platform/development identifier, not confirmed retail CPU model."
Add-Review 6731 "Venus based on Qualcomm Technologies, Inc SM8350" "platform_code" "Qualcomm SM8350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 6771 "Vili based on Qualcomm Technologies, Inc SM8350" "platform_code" "Qualcomm SM8350" "no" "official_platform_documentation" "https://source.android.com/docs/setup/reference/build-numbers" "Device/platform codename plus SoC designation."
Add-Review 6719 "UNIVERSAL3470" "platform_code" "" "no" "name_inference_only" "" "Likely platform identifier; no model-specific vendor documentation attached."
Add-Review 6720 "UNIVERSAL3475" "platform_code" "" "no" "name_inference_only" "" "Likely platform identifier; no model-specific vendor documentation attached."

# Explicitly ambiguous identifiers remain pending.
Add-Review 2 "100-000000575" "unverified" "" "pending" "none" "" "AMD OPN-like identifier; exact retail CPU mapping is not verified."
Add-Review 3 "100-000001020" "unverified" "" "pending" "none" "" "AMD OPN-like identifier; exact retail CPU mapping is not verified."
Add-Review 8 "AC8257V-WAB" "unverified" "" "pending" "none" "" "Exact silicon vendor/model mapping not verified."
Add-Review 9 "AC8259V-WAB" "unverified" "" "pending" "none" "" "Exact silicon vendor/model mapping not verified."
Add-Review 1222 "AMD RX-8120" "unverified" "" "pending" "none" "" "No authoritative product identification established."
Add-Review 1901 "ap201" "unverified" "" "pending" "none" "" "Ambiguous short identifier; hardware role cannot be established."
Add-Review 2268 "ATC Inc. AC802x" "unverified" "" "pending" "none" "" "Vendor/model string not sufficiently identified."
Add-Review 2278 "ayn CQ8725S" "unverified" "" "pending" "none" "" "Device/vendor identifier; CPU/SoC identity not established."
Add-Review 2187 "ARM FTC662 64 Core 0 MHz" "unverified" "" "pending" "none" "" "Phytium-related identifier possible; exact CPU product identity not verified."
Add-Review 2188 "ARM FTC663 8 Core 0 MHz" "unverified" "" "pending" "none" "" "Phytium-related identifier possible; exact CPU product identity not verified."
Add-Review 2176 "ARM D2000-8 8 Core 2300 MHz" "unverified" "" "pending" "name_inference_only" "" "Phytium D2000 family candidate; exact D2000-8 designation needs vendor confirmation."
Add-Review 2254 "ARM Phytium D3000 8 Core 2500 MHz" "unverified" "" "pending" "name_inference_only" "" "D3000 family candidate; exact CPU product naming requires vendor confirmation."
Add-Review 2262 "ARM Phytium,FT-D3000 8 Core 2500 MHz" "unverified" "" "pending" "name_inference_only" "" "FT-D3000 designation requires vendor confirmation."
Add-Review 2263 "ARM Phytium-D3000M 8-C 8 Core 1800 MHz" "unverified" "" "pending" "name_inference_only" "" "D3000M designation is not sufficiently corroborated."
Add-Review 2298 "DG1000FGF84HT" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2299 "DG1101SKF84HV" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2300 "DG1201SLF87HW" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2301 "DG1301SML87HY" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2302 "DG1307SML87IB" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2303 "DG1401SNF87ID" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2304 "DG1701SNF87IG" "unverified" "" "pending" "none" "" "Unidentified part code; no reliable manufacturer match."
Add-Review 2305 "DO-Regular" "unverified" "" "pending" "none" "" "Unidentified benchmark label."
Add-Review 2312 "Essgoo" "unverified" "" "pending" "none" "" "Brand/device label without a CPU model."
Add-Review 2313 "Fabrikams XY9 @ 3.15 GHz" "unverified" "" "pending" "none" "" "Unverified model string; clock alone does not establish CPU identity."
Add-Review 2328 "Haudio" "unverified" "" "pending" "none" "" "Ambiguous vendor/device label without a CPU model."
Add-Review 2355 "HP Hexa-Core 2.0GHz" "unverified" "" "pending" "none" "" "Generic core-count/clock string; no unique CPU model."
Add-Review 2387 "Intel Arc G3 Extreme" "unverified" "" "pending" "none" "" "Graphics/platform designation possible; CPU identity not established."
Add-Review 4038 "Intel E3000 @ 3.40GHz" "unverified" "" "pending" "name_inference_only" "" "Incomplete Intel model label; no unique official SKU identified."
Add-Review 5796 "M7221" "unverified" "" "pending" "none" "" "Short model token is ambiguous."
Add-Review 5797 "Manta" "unverified" "" "pending" "none" "" "Codename/brand ambiguity; no unique CPU identity."
Add-Review 5818 "Mediatek Google Hylia unprovisioned design and sku" "platform_code" "" "no" "name_inference_only" "" "Unprovisioned design/SKU label, not a confirmed retail CPU model."
Add-Review 5977 "Mediatek t50" "unverified" "" "pending" "name_inference_only" "" "Possible MediaTek platform/SoC name; exact model and product status not verified."
Add-Review 6065 "mocha" "unverified" "" "pending" "none" "" "Ambiguous short codename."
Add-Review 6217 "Nakamichi" "unverified" "" "pending" "none" "" "Brand name only; no CPU model."
Add-Review 6228 "P22" "unverified" "" "pending" "none" "" "Ambiguous model token; multiple unrelated products may use it."
Add-Review 6377 "Qualcomm Technologies, Inc 450" "unverified" "" "pending" "name_inference_only" "" "May refer to Snapdragon 450, but source label is insufficient for unambiguous matching."
Add-Review 6518 "rtd288o" "unverified" "" "pending" "name_inference_only" "" "Possible Realtek identifier; exact CPU/SoC model not confirmed."
Add-Review 6687 "Thor" "unverified" "" "pending" "none" "" "Ambiguous codename."
Add-Review 6688 "tn8" "unverified" "" "pending" "none" "" "Ambiguous platform string."
Add-Review 6809 "Z3-6540M@2.1GHz" "unverified" "" "pending" "none" "" "No reliable manufacturer/model mapping."

if (-not (Test-Path -LiteralPath $InputPath -PathType Leaf)) { throw "Input CSV not found: $InputPath" }
if (-not (Test-Path -LiteralPath $OutputDirectory -PathType Container)) {
    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
}
$rows = @(Import-Csv -LiteralPath $InputPath -Encoding UTF8)
if ($rows.Count -ne 151) { throw "Expected exactly 151 V4 manual-review rows; found $($rows.Count)." }
$requiredColumns = @("row_number", "cpu_name", "source_category", "suggested_bucket")
foreach ($column in $requiredColumns) {
    if (-not ($rows[0].PSObject.Properties.Name -contains $column)) { throw "Required input column missing: $column" }
}
$seenRows = @{}
$output = @()
foreach ($row in $rows) {
    $key = [string]$row.row_number
    if ($seenRows.ContainsKey($key)) { throw "Duplicate row_number in input: $key" }
    $seenRows[$key] = $true
    if ($script:ReviewMap.ContainsKey($key)) {
        $decision = $script:ReviewMap[$key]
        if ($row.cpu_name -cne $decision.cpu_name) {
            throw "Source name mismatch for row $key. Expected '$($decision.cpu_name)', found '$($row.cpu_name)'."
        }
    }
    else {
        $decision = [PSCustomObject]@{
            review_disposition = "unverified"
            normalized_candidate_name = ""
            cpu_catalog_eligible = "pending"
            evidence_level = "none"
            evidence_url = ""
            review_reason = "No row-specific V5 evidence mapping is available. Keep pending; do not infer product identity."
        }
    }
    $output += [PSCustomObject]@{
        row_number = $row.row_number
        cpu_name = $row.cpu_name
        source_category = $row.source_category
        v4_suggested_bucket = $row.suggested_bucket
        v4_matched_rule = $row.matched_rule
        review_disposition = $decision.review_disposition
        normalized_candidate_name = $decision.normalized_candidate_name
        cpu_catalog_eligible = $decision.cpu_catalog_eligible
        evidence_level = $decision.evidence_level
        evidence_url = $decision.evidence_url
        review_reason = $decision.review_reason
    }
}
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$csvPath = Join-Path $OutputDirectory ("cpu_candidate_audit_v5_{0}.csv" -f $stamp)
$reportPath = Join-Path $OutputDirectory ("cpu_candidate_audit_v5_{0}_report.txt" -f $stamp)
$output | Export-Csv -LiteralPath $csvPath -NoTypeInformation -Encoding UTF8
$lines = New-Object System.Collections.Generic.List[string]
$lines.Add("CPU candidate audit v5 - review suggestions only")
$lines.Add("Generated: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")
$lines.Add("Input: $((Resolve-Path -LiteralPath $InputPath).Path)")
$lines.Add("Input rows: $($rows.Count)")
$lines.Add("Mapped row decisions: $($script:ReviewMap.Count)")
$lines.Add("Unmapped / unverified: $(($output | Where-Object { $_.review_disposition -eq 'unverified' }).Count)")
$lines.Add("")
$lines.Add("Review disposition counts:")
$output | Group-Object review_disposition | Sort-Object Name | ForEach-Object { $lines.Add(("{0,-28} {1,5}" -f $_.Name, $_.Count)) }
$lines.Add("")
$lines.Add("CPU catalog eligibility counts:")
$output | Group-Object cpu_catalog_eligible | Sort-Object Name | ForEach-Object { $lines.Add(("{0,-28} {1,5}" -f $_.Name, $_.Count)) }
$lines.Add("")
$lines.Add("Evidence level counts:")
$output | Group-Object evidence_level | Sort-Object Name | ForEach-Object { $lines.Add(("{0,-28} {1,5}" -f $_.Name, $_.Count)) }
$lines.Add("")
$lines.Add("Safety: V5 is review suggestions only. It does not modify input CSVs, original benchmark CSV, SQLite database, or network resources.")
$lines.Add("PassMark licensing remains unresolved; do not import or redistribute source data until permitted.")
$lines | Set-Content -LiteralPath $reportPath -Encoding UTF8
Write-Host "Audit v5 completed."
Write-Host "Input rows : $($rows.Count)"
Write-Host "Mapped     : $($script:ReviewMap.Count)"
Write-Host "CSV        : $csvPath"
Write-Host "Report     : $reportPath"
