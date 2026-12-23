# Reads one PNG from stdin and writes one JSON line per OCR line with word bounds. Nothing is logged or saved.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
[void][Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Await-Op($operation, [Type]$resultType) {
    $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($operation))
    if (-not $task.Wait(6000)) { throw 'OCR step timed out' }
    return $task.Result
}

$stdin = [Console]::OpenStandardInput()
$buffer = [System.IO.MemoryStream]::new()
$stdin.CopyTo($buffer)
$bytes = $buffer.ToArray()

$stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
$writer = [Windows.Storage.Streams.DataWriter]::new($stream)
$writer.WriteBytes($bytes)
$written = Await-Op ($writer.StoreAsync()) ([uint32])
$flushed = Await-Op ($writer.FlushAsync()) ([bool])
$writer.DetachStream() | Out-Null
$stream.Seek(0) | Out-Null

$decoder = Await-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await-Op ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans'))
if ($null -eq $engine) { exit 3 }
$result = Await-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$lines = foreach ($line in $result.Lines) {
    $items = foreach ($word in $line.Words) {
        $r = $word.BoundingRect
        ConvertTo-Json -Compress -InputObject @{ text = $word.Text; x = [int][math]::Floor($r.X); y = [int][math]::Floor($r.Y);
                                                  w = [int][math]::Ceiling($r.Width); h = [int][math]::Ceiling($r.Height) }
    }
    '{"words":[' + (@($items) -join ',') + ']}'
}
$encoded = [System.Text.UTF8Encoding]::new($false).GetBytes((@($lines) | ForEach-Object { $_ + "`n" }) -join '')
$stdout = [Console]::OpenStandardOutput()
$stdout.Write($encoded, 0, $encoded.Length)
$stdout.Flush()
