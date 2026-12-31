# Local Windows OCR and face rectangles only. The input consists of bounded
# grayscale thumbnails on stdin. No paths, recognised words or images are logged.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$bridge = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Receive-WinRTResult($Operation, [type]$ResultType) {
    $task = $bridge.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}

$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$gray = [Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Graphics.Imaging, ContentType=WindowsRuntime]::Gray8
$detector = $null
$ocr = $null
try {
    $faceType = [Windows.Media.FaceAnalysis.FaceDetector, Windows.Media.FaceAnalysis, ContentType=WindowsRuntime]
    if ($faceType::IsBitmapPixelFormatSupported($gray)) {
        $faceList = ($faceType.GetMethods() | Where-Object {
            $_.Name -eq 'DetectFacesAsync' -and $_.GetParameters().Count -eq 1
        }).ReturnType.GetGenericArguments()[0]
        $detector = Receive-WinRTResult ($faceType::CreateAsync()) $faceType
    }
} catch { $detector = $null }
try {
    $ocrType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
    $ocr = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]::TryCreateFromUserProfileLanguages()
} catch { $ocr = $null }

$reader = [System.IO.BinaryReader]::new([Console]::OpenStandardInput())
$count = $reader.ReadInt32()
if ($count -lt 1 -or $count -gt 6) { throw 'COVER_COUNT' }
for ($i = 0; $i -lt $count; $i++) {
    $w = $reader.ReadInt32()
    $h = $reader.ReadInt32()
    if ($w -lt 1 -or $h -lt 1 -or $w -gt 1280 -or $h -gt 1280) { throw 'COVER_SIZE' }
    $bytes = $reader.ReadBytes($w*$h)
    if ($bytes.Length -ne $w*$h) { throw 'COVER_INPUT' }
    $buffer = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($bytes)
    $image = $bitmapType::CreateCopyFromBuffer($buffer, $gray, $w, $h)
    $row = @{ face = $null; text = $null }
    try {
        if ($detector) {
            $boxes = [System.Collections.Generic.List[object]]::new()
            foreach ($face in (Receive-WinRTResult ($detector.DetectFacesAsync($image)) $faceList)) {
                $b = $face.FaceBox
                $boxes.Add(@($b.X, $b.Y, $b.Width, $b.Height))
            }
            $row.face = $boxes.ToArray()
        }
    } catch { $row.face = $null }
    try {
        if ($ocr) {
            $result = Receive-WinRTResult ($ocr.RecognizeAsync($image)) $ocrType
            $boxes = [System.Collections.Generic.List[object]]::new()
            foreach ($line in $result.Lines) {
                foreach ($word in $line.Words) {
                    $b = $word.BoundingRect
                    $boxes.Add(@($b.X, $b.Y, $b.Width, $b.Height))
                }
            }
            $row.text = $boxes.ToArray()
        }
    } catch { $row.text = $null }
    finally { $image.Dispose() }
    [Console]::WriteLine((ConvertTo-Json -InputObject $row -Depth 4 -Compress))
}
