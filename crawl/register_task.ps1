# BuyOrWait (살까말까) - 매일 자동 수집을 Windows 작업 스케줄러에 등록한다. 한 번만 실행하면 된다.
#
# 실행 (PyCharm 터미널이나 PowerShell 에서, Salka 폴더 기준):
#   powershell -ExecutionPolicy Bypass -File crawl\register_task.ps1
# 시간을 바꾸려면 (기본 오전 5시), 다시 실행하면 덮어쓴다:
#   powershell -ExecutionPolicy Bypass -File crawl\register_task.ps1 -At 13:00
# 지우려면:
#   Unregister-ScheduledTask -TaskName "BuyOrWait daily crawl" -Confirm:$false
param([string]$At = "05:00")

$TaskName = "BuyOrWait daily crawl"
$Bat = Join-Path $PSScriptRoot "daily.bat"
$Project = Split-Path $PSScriptRoot -Parent

$action = New-ScheduledTaskAction -Execute $Bat -WorkingDirectory $Project
$trigger = New-ScheduledTaskTrigger -Daily -At $At
# StartWhenAvailable: PC 가 꺼져 있어서 시간을 놓치면, 켜졌을 때 바로 실행
# IgnoreNew: 지난번 수집이 아직 돌고 있으면 새로 시작하지 않음
# 8시간이 넘으면 멈춤 (리뷰까지 새로고침하는 날도 보통 5~6시간)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 8) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "살까말까 자동 수집: 새 게임과 가격은 매일, 리뷰는 수요일과 일요일. 기록은 Salka\logs 폴더" `
    -Force | Out-Null

$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host "등록했어요: '$TaskName', 매일 $At (다음 실행: $($info.NextRunTime))"
Write-Host "지금 바로 한 번 돌려 보려면: Start-ScheduledTask -TaskName '$TaskName'"
