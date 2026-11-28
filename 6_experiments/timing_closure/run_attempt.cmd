@echo off
rem run_attempt.cmd <attempt_name> [flow.tcl options...]
rem Launches one Vivado batch run of flow.tcl; console output and exit code are kept in the attempt folder.
rem Vivado 2025.2: VIVADO, CF_VIVADO or HWAXI_VIVADO (install directory, vivado.bat or its bin folder), else vivado.bat on PATH.
rem Relative -optdcp / -startdcp / -refdcp / -resdir paths and Vivado variables are taken from the calling directory.
rem Output root: RGBRN_TC_OUT, else work\timing_closure of the repository.
rem Exit code: that of Vivado; 2 for a usage or setup error; 1 when Vivado ends with 0 but flow.tcl wrote no result.json.
rem Example:
rem   6_experiments\timing_closure\run_attempt.cmd att1 -optdcp <mixed build>\zcu102_jtag.runs\impl_1\system_wrapper_opt.dcp
setlocal
if "%~1"=="" (echo usage: run_attempt.cmd ^<attempt_name^> -optdcp ^<system_wrapper_opt.dcp^> [flow.tcl options] & exit /b 2)
set "VIVADO_BAT="
call :find_vivado VIVADO
call :find_vivado CF_VIVADO
call :find_vivado HWAXI_VIVADO
if not defined VIVADO_BAT for %%I in (vivado.bat) do set "VIVADO_BAT=%%~$PATH:I"
if not defined VIVADO_BAT goto no_vivado
set "HERE=%~dp0"
set "TCOUT=%RGBRN_TC_OUT%"
if not defined TCOUT set "TCOUT=%HERE%..\..\work\timing_closure"
for %%I in ("%TCOUT%") do set "TCOUT=%%~fI"
set "OUT=%TCOUT%\%~1"
if exist "%OUT%\flow.log" goto used
if not exist "%OUT%" mkdir "%OUT%"
echo start %DATE% %TIME% args: %* > "%OUT%\wrapper.txt"
set "RGBRN_TC_CWD=%CD%"
pushd "%OUT%"
if errorlevel 1 goto no_out
call "%VIVADO_BAT%" -mode batch -notrace -log "%OUT%\vivado.log" -journal "%OUT%\vivado.jou" -source "%HERE%flow.tcl" -tclargs -name %* -outroot "%TCOUT:\=/%" > "%OUT%\vivado.console.log" 2>&1
set "RC=%ERRORLEVEL%"
echo exit=%RC% end %DATE% %TIME% >> "%OUT%\wrapper.txt"
popd
if not "%RC%"=="0" goto failed
if not exist "%OUT%\result.json" goto no_result
exit /b 0

:failed
echo ERROR: Vivado ended with exit code %RC%; see "%OUT%\vivado.console.log"
exit /b %RC%

:no_result
echo ERROR: Vivado ended with exit code 0 but flow.tcl wrote no result.json; see "%OUT%\vivado.console.log"
exit /b 1

:no_vivado
echo ERROR: Vivado not found: set VIVADO to the Vivado 2025.2 install directory or put vivado.bat on PATH
exit /b 2

:used
echo attempt directory already used: "%OUT%"
exit /b 2

:no_out
echo ERROR: cannot use the attempt folder "%OUT%"
exit /b 2

:find_vivado
if defined VIVADO_BAT exit /b 0
if not defined %1 exit /b 0
call set "VALUE=%%%1%%"
set "VALUE=%VALUE:"=%"
if not defined VALUE exit /b 0
set "GIVEN=%VALUE%"
rem a relative value is meant from the calling directory (Vivado is started in the attempt folder)
for %%F in ("%VALUE%") do set "VALUE=%%~fF"
if "%VALUE:~-1%"=="\" set "VALUE=%VALUE:~0,-1%"
for %%F in ("%VALUE%") do set "LEAF=%%~nxF"
if /i "%LEAF%"=="vivado.bat" if exist "%VALUE%" set "VIVADO_BAT=%VALUE%"
if not defined VIVADO_BAT if exist "%VALUE%\bin\vivado.bat" set "VIVADO_BAT=%VALUE%\bin\vivado.bat"
if not defined VIVADO_BAT if /i "%LEAF%"=="bin" if exist "%VALUE%\vivado.bat" set "VIVADO_BAT=%VALUE%\vivado.bat"
if not defined VIVADO_BAT if /i "%LEAF%"=="vivado" if exist "%VALUE%.bat" set "VIVADO_BAT=%VALUE%.bat"
if not defined VIVADO_BAT if /i "%LEAF%"=="vivado.exe" for %%F in ("%VALUE%") do if exist "%%~dpFvivado.bat" set "VIVADO_BAT=%%~dpFvivado.bat"
if not defined VIVADO_BAT echo WARNING: %1 is set to "%GIVEN%", which is neither vivado.bat nor a Vivado install directory; it is ignored
exit /b 0
