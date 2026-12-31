param([ValidateSet("Install","Upgrade","Uninstall","Verify")][string]$Action="Verify")
$ErrorActionPreference="Stop"
$tool=Join-Path $HOME ".codex\tools\dsh-team"
$skill=Join-Path $HOME ".codex\skills\dsh-team"
$startup=Join-Path ([Environment]::GetFolderPath("Startup")) "DSH Team Recovery.lnk"
$backup=Join-Path $HOME (".dsh-team\deployment-"+(Get-Date -Format "yyyyMMddHHmmss"))
function Assert-LocalFolder([string]$Path){
    if(Test-Path -LiteralPath $Path){
        $item=Get-Item -LiteralPath $Path -Force
        if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){throw "Unexpected link: $Path"}
    }
}
foreach($path in @($tool,$skill,(Split-Path $tool),(Split-Path $skill),"$HOME\.codex","$HOME\.dsh-team")){
    Assert-LocalFolder $path
}
if($Action -eq 'Uninstall'){
    if(!(Test-Path -LiteralPath "$tool\maintain.py")){throw "Tool not installed"}
    $status='{}' | & "$tool\.venv\Scripts\python.exe" "$tool\team.py" team_health | ConvertFrom-Json
    if(!$status -or @($status.active.PSObject.Properties).Count -gt 0){throw "Check running batches first"}
    New-Item -ItemType Directory -Path $backup | Out-Null
    & codex.cmd mcp remove dsh-team
    if($LASTEXITCODE){throw "MCP removal failed"}
    if(Test-Path -LiteralPath $startup){
        $shortcut=(New-Object -ComObject WScript.Shell).CreateShortcut($startup)
        if($shortcut.TargetPath -eq "$tool\.venv\Scripts\pythonw.exe"){
            Move-Item -LiteralPath $startup -Destination "$backup\recovery.lnk"
        }
    }
    if(Test-Path -LiteralPath $skill){Move-Item -LiteralPath $skill -Destination "$backup\skill"}
    Move-Item -LiteralPath $tool -Destination "$backup\tool"
    Write-Output "Removed registration and archived installation to $backup. Project data retained."
    exit 0
}
$manifest=Get-Content -LiteralPath "$PSScriptRoot\bundle.json" -Raw | ConvertFrom-Json
foreach($file in $manifest.PSObject.Properties){
    if($file.Name -notmatch '^((models|src|tests|assets|docs)/)?[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+$'){throw "Unexpected path"}
    if((Get-FileHash -LiteralPath "$PSScriptRoot\$($file.Name)").Hash -ne $file.Value){throw "Invalid file hash"}
}
if($Action -eq "Verify"){Write-Output "Verified bundle";exit 0}
if($Action -eq "Install" -and ((Test-Path $tool) -or (Test-Path $skill))){throw "Use Upgrade for existing installations"}
if($Action -eq "Upgrade"){
    & "$tool\.venv\Scripts\python.exe" "$tool\maintain.py" backup $backup
    if($LASTEXITCODE){throw "Backup failed"}
}
New-Item -ItemType Directory -Path $tool,$skill,"$tool\models" -Force | Out-Null
Assert-LocalFolder "$tool\models"
foreach($file in $manifest.PSObject.Properties){
    $dest=if($file.Name -eq "SKILL.md"){"$skill\SKILL.md"}elseif($file.Name -like "models/*"){"$tool\$($file.Name)"}else{Join-Path $tool ([IO.Path]::GetFileName($file.Name))}
    Assert-LocalFolder $dest
    Copy-Item -LiteralPath "$PSScriptRoot\$($file.Name)" -Destination $dest
}
& py -3.14 "$tool\maintain.py" install
if($LASTEXITCODE){throw "Install failed"}
& "$tool\.venv\Scripts\python.exe" "$tool\maintain.py" doctor
if($LASTEXITCODE){throw "Health check failed"}
