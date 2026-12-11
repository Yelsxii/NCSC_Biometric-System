# Install the original NCSC Excel print template once, using desktop Excel.
param([string]$Source)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Source) {
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object System.Windows.Forms.OpenFileDialog
    $picker.Title = "Select the original NCSC Leave Form Blank.xlsx"
    $picker.Filter = "Excel workbook (*.xlsx)|*.xlsx"
    if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { throw "No template selected." }
    $Source = $picker.FileName
}
$Source = (Resolve-Path -LiteralPath $Source).Path
$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("ncsc-leave-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage | Out-Null
$excel = $null
$book = $null
$installed = $false
$python = Join-Path $root ".venv\Scripts\python.exe"
function Rect($obj) { return @([double]$obj.Left,[double]$obj.Top,[double]$obj.Width,[double]$obj.Height) }
try {
    if (-not (Test-Path -LiteralPath $python)) { throw "Website .venv not found." }
    $clean = Join-Path $stage "leave-normal.xlsx"
    & $python (Join-Path $PSScriptRoot "prepare_leave_workbook.py") $Source $clean
    if ($LASTEXITCODE -ne 0) { throw "Original workbook validation failed." }
    # Excel still requires a functioning default printer driver. Do not
    # change Windows printer settings silently, or fall back to a different size.
    Write-Host "Opening temporary workbook. Make sure the default printer supports Folio." 
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.AutomationSecurity = 3
    $excel.EnableEvents = $false
    $excel.ScreenUpdating = $false
    $book = $excel.Workbooks.Open($clean,0,$true)
    if ($book.Worksheets.Count -ne 2) { throw "Expected the original two-sheet Form No. 6 workbook." }
    $front = $book.Worksheets.Item(1)
    $back = $book.Worksheets.Item(2)
    Write-Host ("Excel active printer: " + $excel.ActivePrinter)
    Write-Host ("Live settings before restore: front paper={0}, zoom={1}, area={2}; back paper={3}, area={4}" -f $front.PageSetup.PaperSize,$front.PageSetup.Zoom,$front.PageSetup.PrintArea,$back.PageSetup.PaperSize,$back.PageSetup.PrintArea)
    $front.DisplayPageBreaks = $false
    $back.DisplayPageBreaks = $false
    # Restore the original saved settings, not values substituted by the
    # current printer. The back sheet retains its original fit settings.
    try {
        $excel.PrintCommunication = $false
        $front.PageSetup.PrintArea = '$A$1:$J$71'
        $back.PageSetup.PrintArea = '$A$1:$K$62'
        $front.PageSetup.PaperSize = 14
        $back.PageSetup.PaperSize = 14
        $front.PageSetup.Orientation = 1
        $back.PageSetup.Orientation = 1
        $front.PageSetup.Zoom = 81
        $front.PageSetup.LeftMargin = 0
        $front.PageSetup.RightMargin = 0
        $front.PageSetup.TopMargin = 0
        $front.PageSetup.BottomMargin = 0
        $front.PageSetup.HeaderMargin = 0
        $front.PageSetup.FooterMargin = 0
        $back.PageSetup.LeftMargin = 17.007874
        $back.PageSetup.RightMargin = 17.007874
        $back.PageSetup.TopMargin = 53.858268
        $back.PageSetup.BottomMargin = 53.858268
        $back.PageSetup.HeaderMargin = 22.677165
        $back.PageSetup.FooterMargin = 22.677165
        $front.PageSetup.CenterHorizontally = $true
        $front.PageSetup.CenterVertically = $true
        $back.PageSetup.CenterHorizontally = $true
        $back.PageSetup.CenterVertically = $true
        $excel.PrintCommunication = $true
    } catch {
        try { $excel.PrintCommunication = $true } catch {}
        throw "Excel could not restore Folio using the active printer. Set a working Folio-capable printer as Windows default and retry. Excel error: $_"
    }
    $frontArea = ([string]$front.PageSetup.PrintArea -split '!')[-1]
    $backArea = ([string]$back.PageSetup.PrintArea -split '!')[-1]
    if ($front.PageSetup.PaperSize -ne 14 -or $back.PageSetup.PaperSize -ne 14 -or $front.PageSetup.Zoom -ne 81 -or $frontArea -ne '$A$1:$J$71' -or $backArea -ne '$A$1:$K$62') {
        throw ("The workbook is correct, but Excel did not retain its original settings with printer '{0}'. Front paper={1}, zoom={2}, area={3}; back paper={4}, area={5}. Select an available Folio-capable printer in Windows and retry." -f $excel.ActivePrinter,$front.PageSetup.PaperSize,$front.PageSetup.Zoom,$frontArea,$back.PageSetup.PaperSize,$backArea)
    }
    Write-Host "Original Folio settings restored. Exporting PDF templates..."
    $slots = @{
        name = @(Rect ($front.Range("E6:J6")))
        dates = @(Rect ($front.Range("B49:G49")))
    }
    foreach ($n in @(33,34,35,36,38,40,44,53)) {
        $slots[[string]$n] = @(Rect ($front.Shapes.Item("TextBox $n")))
    }
    $checks = @{}
    for ($n=1; $n -le 25; $n++) {
        $box = $front.Shapes.Item("Check Box $n")
        # Native Excel form-control glyph is at the left of the control.
        # Limit the clipped native artwork to this control's own row.
        $checks[[string]$n] = @([double]$box.Left,[double]$box.Top,[Math]::Min(18.0,[double]$box.Width),[double]$box.Height)
        $box.ControlFormat.Value = -4146
    }
    # Preserve both original print areas, margins, logos, fonts and back image.
    $book.ExportAsFixedFormat(0,(Join-Path $stage "blank.pdf"),0,$true,$false)
    for ($n=1; $n -le 25; $n++) {
        $front.Shapes.Item("Check Box $n").ControlFormat.Value = 1
    }
    $book.ExportAsFixedFormat(0,(Join-Path $stage "checked.pdf"),0,$true,$false)
    # Measure every field in the actual printed PDF instead of assuming
    # Excel COM geometry is uniformly scaled by 81% on every printer driver.
    # These colored shapes exist only in the disposable probe export.
    $geometry = @{slots=@{};checks=@{}}
    $index = 0
    foreach ($group in @("slots","checks")) {
        $sourceMap = if ($group -eq "slots") { $slots } else { $checks }
        foreach ($key in ($sourceMap.Keys | Sort-Object)) {
            $rect = $sourceMap[$key]
            $red = 221
            $green = 23 + 29 * ($index % 8)
            $blue = 17 + 43 * [int][Math]::Floor($index / 8)
            $rgb = [int]($red + 256*$green + 65536*$blue)
            $mark = $front.Shapes.AddShape(1,$rect[0],$rect[1],$rect[2],$rect[3])
            $mark.Placement = 3
            $mark.Fill.Solid()
            $mark.Fill.ForeColor.RGB = $rgb
            $mark.Line.Visible = 0
            $geometry[$group][$key] = @{rgb=@($red,$green,$blue)}
            $index++
        }
    }
    $book.ExportAsFixedFormat(0,(Join-Path $stage "probe.pdf"),0,$true,$false)
    $geometry | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $stage "geometry.json") -Encoding UTF8
    $book.Close($false); $book=$null
    $excel.Quit()
    Push-Location $root
    try {
        & $python -m app.leave_print --calibrate $stage
        if ($LASTEXITCODE -ne 0) { throw "Template validation failed. Existing template has not been replaced." }
    } finally { Pop-Location }
    $dest=Join-Path $root "data\leave-print-template"
    New-Item -ItemType Directory -Path $dest -Force | Out-Null
    foreach ($file in @("blank.pdf","checked.pdf","layout.json")) { Copy-Item -LiteralPath (Join-Path $stage $file) -Destination (Join-Path $dest $file) -Force }
    $installed = $true
    Write-Host "Installed original two-page Folio leave template: $dest" -ForegroundColor Green
} finally {
    if ($null -ne $book) { $book.Close($false) }
    if ($null -ne $excel) {
        try { $excel.Quit() } catch {}
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel)
    }
    if ($installed) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Write-Host "Diagnostic exports retained locally at: $stage" -ForegroundColor Yellow
    }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
}
