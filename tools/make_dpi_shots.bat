@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
rem ============================================================================
rem  生成多分辨率 / 多缩放 界面渲染图（双击即可）
rem  产物：本脚本同目录下 dpi-shots\ui_<分辨率>_<缩放>pct.png + 同名 .txt（记录实际尺寸）
rem  说明：走的是程序自己的渲染代码（--screenshot），不弹窗、不改系统缩放设置，
rem        所以同一个屏幕上也能一次性生成 100%~250% 的对照图。
rem ============================================================================

set "HERE=%~dp0"
set "EXE=%HERE%FreeHomework.exe"
set "OUT=%HERE%dpi-shots"

if not exist "%EXE%" (
  echo [错误] 找不到 FreeHomework.exe，请把本 bat 放在 exe 同一个目录里。
  pause & exit /b 1
)
if not exist "%OUT%" mkdir "%OUT%"

echo 输出目录：%OUT%
echo.

set /a CNT=0
for %%R in (1920x1080 2560x1440 3840x2160) do (
  for %%P in (100 125 150 175 200 250) do (
    set /a DPI=96*%%P/100
    set "NAME=ui_%%R_%%Ppct.png"
    "%EXE%" --screenshot "%OUT%\!NAME!" --dpi !DPI! --screen %%R
    if exist "%OUT%\!NAME!" (
      for %%F in ("%OUT%\!NAME!") do set "SZ=%%~zF"
      set "META="
      if exist "%OUT%\!NAME!.txt" set /p META=<"%OUT%\!NAME!.txt"
      echo   OK   !NAME!  !SZ! bytes  !META!
      set /a CNT+=1
    ) else (
      echo   FAIL !NAME!  ^(exit=!errorlevel!^)
    )
  )
)

echo.
echo 完成：%OUT% 下共 !CNT! 张 PNG。
echo.
echo 怎么自己核对：
echo   1. 打开 dpi-shots 里的图，按 100%% 显示，看文字边缘是否锐利、圆角是否干净。
echo   2. 把 exe 窗口拖到另一台不同缩放的显示器上，界面会立即按新 DPI 重排（不糊、不错位）。
echo   3. 系统缩放改了以后重开程序，右上角胶囊会显示当前实际百分比与 DPI。
echo.
pause
