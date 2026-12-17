# Packs the code for the server into Downloads\ipo-copilot.tar.gz: what git tracks plus new files it does not ignore,
# so .env, data/private and the PDFs can never be in it. Guide: infra/aws/README.md.
# Usage, from the repo root: powershell -ExecutionPolicy Bypass -File infra\aws\package.ps1
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$out  = Join-Path $env:USERPROFILE 'Downloads\ipo-copilot.tar.gz'
$list = Join-Path $env:TEMP 'ipo-copilot-files.txt'
$files = git -C $repo ls-files --cached --others --exclude-standard | Where-Object { Test-Path -LiteralPath (Join-Path $repo $_) }
$bad = $files | Where-Object { $_ -match '(^|/)\.env$' -or ($_ -match '^data/(private|raw)/' -and $_ -notmatch '\.gitkeep$') }
if ($bad) { throw "Refusing to pack: $($bad -join ', ')" }
[IO.File]::WriteAllLines($list, [string[]]$files)      # no BOM: tar reads this list
& "$env:SystemRoot\System32\tar.exe" -czf $out -C $repo -T $list
if ($LASTEXITCODE -ne 0) { throw 'tar failed' }
Remove-Item $list
"{0} files -> {1} ({2:N1} MB)" -f $files.Count, $out, ((Get-Item $out).Length / 1MB)
