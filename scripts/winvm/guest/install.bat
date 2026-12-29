@echo off
set LOG=C:\OEM\provision.log
set SHARE=\\host.lan\Data
set POLICY=HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System

set STEP=edition
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v EditionID >> %LOG% 2>&1
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v EditionID | findstr Eval >nul || goto fail

set STEP=python
start "" /wait C:\OEM\python-setup.exe /quiet InstallAllUsers=1 TargetDir=C:\Python313 PrependPath=0 Include_test=0
if not exist C:\Python313\python.exe goto fail

set STEP=vcredist
start "" /wait C:\OEM\vc_redist.x64.exe /install /quiet /norestart
if not exist %SystemRoot%\System32\vcruntime140_1.dll goto fail

rem Windows fetches a root certificate only when its own TLS client first needs it; Python never triggers that.
for %%h in (www.nvaccess.org github.com huggingface.co pypi.org files.pythonhosted.org) do powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing https://%%h -TimeoutSec 30 | Out-Null; 'contacted %%h' } catch { if ($_.Exception.Response) { 'contacted %%h' } else { 'NO CONTACT %%h ' + $_ } }" >> %LOG% 2>&1

set STEP=venv
C:\Python313\python.exe -m venv C:\venv >> %LOG% 2>&1 || goto fail

set STEP=packages
C:\venv\Scripts\python.exe -m pip install --no-index --require-hashes --find-links C:\OEM\wheels -r C:\OEM\requirements.lock >> %LOG% 2>&1 || goto fail

set STEP=uac
reg add %POLICY% /v EnableLUA /t REG_DWORD /d 1 /f >> %LOG% 2>&1 || goto fail
reg add %POLICY% /v ConsentPromptBehaviorAdmin /t REG_DWORD /d 0 /f >> %LOG% 2>&1 || goto fail

set STEP=runner
rem NVDA monitors a focused console from another thread, which breaks the test kit's configuration snapshot.
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v WinvmRunner /t REG_SZ /d "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\OEM\runner.ps1" /f >> %LOG% 2>&1 || goto fail

set RESULT=OK
rem The delay lets Windows finish its first-start work before the base is closed.
shutdown /s /t 120
goto report

:fail
set RESULT=FAIL %STEP%

:report
copy /y %LOG% %SHARE%\provision.log
>%SHARE%\provision.result.tmp echo %RESULT%
ren %SHARE%\provision.result.tmp provision.result
