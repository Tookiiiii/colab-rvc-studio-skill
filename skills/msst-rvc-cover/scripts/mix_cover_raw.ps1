param(
    [Parameter(Mandatory = $true)]
    [string]$LeadVocal,

    [Parameter(Mandatory = $true)]
    [string]$Instrumental,

    [Parameter(Mandatory = $true)]
    [string]$Harmony,

    [Parameter(Mandatory = $true)]
    [string]$Output,

    [string]$Ffmpeg = "ffmpeg",

    [string]$Ffprobe = "ffprobe"
)

$ErrorActionPreference = "Stop"

foreach ($path in @($LeadVocal, $Instrumental, $Harmony)) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Input not found: $path"
    }
}

$outDir = Split-Path -Parent $Output
if ($outDir) {
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
}

& $Ffmpeg -y -hide_banner `
    -i $LeadVocal `
    -i $Instrumental `
    -i $Harmony `
    -filter_complex "[0:a]aresample=44100,pan=stereo|c0=c0|c1=c0[v];[1:a]aresample=44100[i];[2:a]aresample=44100[h];[v][i][h]amix=inputs=3:duration=longest:normalize=0" `
    -ar 44100 `
    -ac 2 `
    -c:a pcm_f32le `
    $Output

if ($LASTEXITCODE -ne 0) {
    throw "ffmpeg raw aggregation failed."
}

if (Get-Command $Ffprobe -ErrorAction SilentlyContinue) {
    & $Ffprobe -v error -show_entries format=duration,size:stream=codec_name,sample_rate,channels -of default=nw=1 $Output
}
else {
    Get-Item -LiteralPath $Output
}
