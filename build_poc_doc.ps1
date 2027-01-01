$ErrorActionPreference = 'Stop'
$out = "C:\Users\Debashish Dey\opencode\aladdin\Mini-Aladdin-POC.docx"
$tmp = Join-Path $env:TEMP "mini_aladdin_docx"
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
New-Item -ItemType Directory -Force -Path "$tmp\_rels","$tmp\word","$tmp\word\_rels","$tmp\word\theme","$tmp\docProps" | Out-Null

$contentTypes = @'
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/opspackage/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/fontTable.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.fontTable+xml"/>
<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
<Override PartName="/word/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties"/>
<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties"/>
</Types>
'@

$rels = @'
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships" Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
'@

$docRels = @'
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/fontTable" Target="fontTable.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>
<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>
<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>
</Relationships>
'@

$fontTableXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:fonts xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:font w:name="Calibri"><w:panose w:val="020B0503020202010201"/><w:family w:val="swiss"/><w:pitch w:val="variable"/><w:spacing w:val="0"/></w:font></w:fonts>'
$settingsXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:zoom w:percent="100"/><w:defaultTabStop w:val="720"/><w:compat><w:compatRange w:type="22" w:val="1"/></w:compat></w:settings>'
$numberingXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0" w:ilvlJc="left"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum></w:numbering>'
$themeXml = '<?xml version="1.0" encoding="UTF-8"?><a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Office Theme"><a:themeElements><a:clrScheme name="Office"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1><a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1><a:dk2><a:sysClr val="000000" lastClr="1F497D"/></a:dk2><a:lt2><a:sysClr val="000000" lastClr="EEE0C9"/></a:lt2><a:accent1><a:sysClr val="000000" lastClr="4F81BD"/></a:accent1><a:accent2><a:sysClr val="000000" lastClr="C0504D"/></a:accent2><a:accent3><a:sysClr val="000000" lastClr="9BBB59"/></a:accent3><a:accent4><a:sysClr val="000000" lastClr="4F81BD"/></a:accent4><a:accent5><a:sysClr val="000000" lastClr="9537B0"/></a:accent5><a:accent6><a:sysClr val="000000" lastClr="70AD47"/></a:accent6></a:clrScheme><a:fontScheme><a:majorFont><a:latin typeface="Calibri Light"/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/></a:minorFont></a:fontScheme></a:themeElements></a:theme>'
$coreXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>Mini Aladdin - Proof of Concept</dc:title><dc:creator>Debashish Dey</dc:creator></cp:coreProperties>'
$appXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/docProps"><Application>Microsoft Office Word</Application></Properties>'

function P($text, $style) {
    $esc = [System.Security.SecurityElement]::Escape($text)
    if ($style -eq 'Title') { return "<w:p><w:pPr><w:pStyle w:val=`"Title`"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val=`"36`"/></w:rPr><w:t xml:space=`"preserve`">$esc</w:t></w:r></w:p>" }
    if ($style -eq 'Heading1') { return "<w:p><w:pPr><w:pStyle w:val=`"Heading1`"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val=`"28`"/></w:rPr><w:t xml:space=`"preserve`">$esc</w:t></w:r></w:p>" }
    return "<w:p><w:r><w:t xml:space=`"preserve`">$esc</w:t></w:r></w:p>"
}

$body = ""
$body += P 'Mini Aladdin - Proof of Concept' 'Title'
$body += P 'Open-source, from-scratch Aladdin (BlackRock) - Event-sourced IBOR + Factor Risk Engine' 'Normal'
$body += P 'Working directory: C:\Users\Debashish Dey\opencode\aladdin' 'Normal'
$body += P 'Date: 1 January 2027' 'Normal'
$body += P '' 'Normal'
$body += P '1. Executive Summary' 'Heading1'
$body += P 'Mini Aladdin rebuilds the core of BlackRock Aladdin from scratch - not a portfolio tracker, but a unified operating platform for the whole investment process: research, portfolio construction, risk, trading, compliance, operations and accounting, speaking one common data language across asset classes. The POC proves the core in weeks: one append-only event log as the single source of truth, with positions and factor exposures derived from it.' 'Normal'
$body += P '2. What Aladdin Actually Is' 'Heading1'
$body += P 'Aladdin began as a single-workstation risk tool and became a centralized operating platform serving the end-to-end investment process across public and private markets. Its killer feature is risk-factor decomposition: breaking portfolio risk into 1000+ factors (equity beta, rates, FX, credit, sector) so a bond shock that hits equities is visible. Its second killer feature is the IBOR - a unified data model (Investment Book of Record) giving every module one definition of a position.' 'Normal'
$body += P '3. Research Findings' 'Heading1'
$body += P '- IBOR is data-first: define the canonical position before any platform. All modules use the same definition.' 'Normal'
$body += P '- BlackRock Domain-Driven Design: domains own their entities and publish their own events - Portfolio Services, Reference Data, Risk Analytics, Trade Capture. No domain reaches into another domain tables.' 'Normal'
$body += P '- Event sourcing (AWS / fintech ledger): append-only log, hash chain, bitemporal (trade date + booked date). Positions are derived, never mutated.' 'Normal'
$body += P '- Factor models (Barra / RiskHub): portfolio variance = beta^2 x market variance + sum(sector^2 x sector variance) + sum(wi^2 x specific variance).' 'Normal'
$body += P '- Open-source patterns (Ghostfolio, pfm, portfolio_rs, OpenFolio): self-hosted, local-first, data-sovereign, MIT licence.' 'Normal'
$body += P '4. Architecture' 'Heading1'
$body += P 'One append-only, hash-chained event log is the single source of truth. Everything else - holdings, cash, PnL, factor exposures - is a projection (derived view). A wrong projection is rebuilt by replaying the log. There is one writer. Nothing is created or destroyed inside the system except by an event.' 'Normal'
$body += P 'Data flow: Ingest -> Validate -> Ledger (append-only, hash-chained, idempotent) -> Projections -> Risk Engine (pure, deterministic) -> API -> UI. Prices are external facts recorded in the ledger; they never mutate positions.' 'Normal'
$body += P '5. Fool-proofing Rules' 'Heading1'
$body += P '1. Single writer - only the ledger appends. Projections only read.' 'Normal'
$body += P '2. Idempotent - re-appending the same event_id is a no-op. Run twice safely.' 'Normal'
$body += P '3. Hash chain - hash = sha256(prev_hash + payload). Tamper-evident audit.' 'Normal'
$body += P '4. Decimal money - never float.' 'Normal'
$body += P '5. Transactional outbox - event + outbox row in one transaction. No event lost, no double-publish.' 'Normal'
$body += P '6. Quarantine, do not crash - bad input goes to a quarantine table; valid events still land.' 'Normal'
$body += P '7. No silent zeros - missing/stale price is an explicit STALE flag; risk engine refuses to publish on stale data.' 'Normal'
$body += P '6. Risk Engine (Tier 1 POC)' 'Heading1'
$body += P 'Pure functions over projections + price history - deterministic, no side effects, testable. Equity beta (OLS vs benchmark), sector weights, currency weights, specific residual. Stress: shift beta by -10% and recompute - stress never mutates history.' 'Normal'
$body += P '7. Evolution' 'Heading1'
$body += P 'Modular monolith first, then services when a domain needs independent scaling. Log, canonical model and domain boundaries stay identical throughout - mirroring BlackRock layered-to-services migration.' 'Normal'
$body += P '8. POC Scope (v0.1)' 'Heading1'
$body += P 'One portfolio, stocks / ETFs / bonds / cash. Python 3.13, SQLite (single-file, portable - Postgres later, same schema), FastAPI, Docker. MIT licence.' 'Normal'
$body += P '9. Milestones' 'Heading1'
$body += P '1. IBOR schema + CSV ingest + price fetch (Yahoo Finance).' 'Normal'
$body += P '2. Risk-factor engine (beta, sector, currency).' 'Normal'
$body += P '3. Dashboard + stress-test UI.' 'Normal'
$body += P '10. Next Steps' 'Heading1'
$body += P 'Install Python 3.13 and run pytest to verify the ledger and risk tests. Then wire the FastAPI dashboard on top of this architecture.' 'Normal'

$sectPr = '<w:sectPr><w:pgSz w:w="11906" w:h="16838" w:orient="portrait"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/><w:cols w:space="720"/></w:sectPr>'
$doc = @"
<?xml version=`"1.0`" encoding=`"UTF-8`" standalone=`"yes`"?><w:document xmlns:w=`"http://schemas.openxmlformats.org/wordprocessingml/2006/main`"><w:body>$body$sectPr</w:body></w:document>
"@

[System.IO.File]::WriteAllText((Join-Path $tmp '[Content_Types].xml'), $contentTypes)
[System.IO.File]::WriteAllText((Join-Path $tmp '_rels\.rels'), $rels)
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\document.xml'), $doc)
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\_rels\document.xml.rels'), $docRels)
$stylesXml = '<?xml version="1.0" encoding="UTF-8"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:rPr><w:b/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="Heading1"/><w:rPr><w:b/></w:rPr></w:style></w:styles>'
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\styles.xml'), $stylesXml)
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\fontTable.xml'), $fontTableXml)
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\settings.xml'), $settingsXml)
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\numbering.xml'), $numberingXml)
[System.IO.File]::WriteAllText((Join-Path $tmp 'word\theme\theme1.xml'), $themeXml)
[System.IO.File]::WriteAllText((Join-Path $tmp 'docProps\core.xml'), $coreXml)
[System.IO.File]::WriteAllText((Join-Path $tmp 'docProps\app.xml'), $appXml)

if (Test-Path $out) { Remove-Item -Force $out }
Add-Type -Assembly System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($tmp, $out)
Write-Host "Created: $out"




