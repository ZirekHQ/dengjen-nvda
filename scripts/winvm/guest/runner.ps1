# Runs \\host.lan\Data\job.cmd once per new ID in job.id; the exit file is written last.
$ErrorActionPreference = 'Stop'
$share = '\\host.lan\Data'
$runnerFailed = 93

function Invoke-Job($id) {
  New-Item -ItemType Directory -Force C:\work | Out-Null
  Copy-Item "$share\job.cmd" C:\work\job.cmd -Force
  $job = Start-Process cmd.exe -ArgumentList '/d /c C:\work\job.cmd > C:\work\job.log 2>&1' -WorkingDirectory C:\work -PassThru -WindowStyle Hidden
  # Without this read, ExitCode stays empty after the process ends.
  $null = $job.Handle
  $job.WaitForExit()
  Copy-Item C:\work\job.log "$share\job.$id.log" -Force
  $job.ExitCode
}

$last = ''
while ($true) {
  try {
    $id = (Get-Content "$share\job.id" | Select-Object -First 1).Trim()
    if ($id -and $id -ne $last) {
      $last = $id
      try {
        $code = Invoke-Job $id
      } catch {
        $code = $runnerFailed
        "The job runner failed: $_" | Set-Content "$share\job.$id.log"
      }
      Set-Content "$share\exit.$id.tmp" $code
      Rename-Item "$share\exit.$id.tmp" "exit.$id"
    }
  } catch {
    # No job yet, or no usable share to report to; the host's time limit covers both.
  }
  Start-Sleep 1
}
