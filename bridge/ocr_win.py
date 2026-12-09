"""Zero-dependency Windows 11 native WinRT OCR (Windows.Media.Ocr) helper."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def run_windows_ocr(image_path: Path, *, timeout: int = 25) -> str:
    """Recognize Chinese/English text from a local image using native Windows.Media.Ocr."""
    if os.name != "nt":
        raise RuntimeError("Native WinRT OCR is only available on Windows.")
    if not image_path.is_file():
        raise FileNotFoundError(f"Image not found: {image_path}")

    ps = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not ps:
        raise RuntimeError("PowerShell not found for WinRT OCR.")

    escaped = str(image_path.resolve()).replace("'", "''")
    script = f"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}})[0]

function Await($WinRtTask, $ResultType) {{
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}}

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{escaped}')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {{
    throw 'Windows OCR engine unavailable (no recognizer language installed).'
}}
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach ($line in $result.Lines) {{
    Write-Output $line.Text
}}
$stream.Dispose()
"""
    proc = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Windows OCR failed: {err[:600]}")
    text = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    return text or "(No text recognized in image)"
