@echo off
setlocal
cd /d "%~dp0"
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "vs=%%i"
if not defined vs exit /b 2
call "%vs%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 3
if not exist "..\Unity\Assets\Plugins\x86_64" mkdir "..\Unity\Assets\Plugins\x86_64"
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /W3 /LD mountain.cpp /Fe:Mountain.dll 
if errorlevel 1 exit /b 4
cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /W3 mountaintest.cpp /Fe:mountaintest.exe
if errorlevel 1 exit /b 5
mountaintest.exe
if not "%ERRORLEVEL%"=="0" exit /b 6
copy /y "Mountain.dll" "..\Unity\Assets\Plugins\x86_64\Mountain.dll"
exit /b %errorlevel%
