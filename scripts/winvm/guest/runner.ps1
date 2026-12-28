# Runs \\host.lan\Data\job.cmd once per new ID in job.id; the exit file is written last.
$share = '\\host.lan\Data'
$last = ''
while ($true) {
  try {
    $id = (Get-Content "$share\job.id" -ErrorAction Stop | Select-Object -First 1).Trim()
    if ($id -and $id -ne $last) {
      New-Item -ItemType Directory -Force C:\work | Out-Null
      Copy-Item "$share\job.cmd" C:\work\job.cmd -Force -ErrorAction Stop
      $last = $id
      $job = Start-Process cmd.exe -ArgumentList '/d /c C:\work\job.cmd > C:\work\job.log 2>&1' -WorkingDirectory C:\work -PassThru -WindowStyle Hidden
      # Without this read, ExitCode stays empty after the process ends.
      $null = $job.Handle
      $job.WaitForExit()
      Copy-Item C:\work\job.log "$share\job.$id.log" -Force
      Set-Content "$share\exit.$id.tmp" $job.ExitCode
      Rename-Item "$share\exit.$id.tmp" "exit.$id"
    }
  } catch {}
  Start-Sleep 1
}
