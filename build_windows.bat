@echo off
REM ======================================================================
REM  CapCutSRT Windows 자동 빌드 스크립트
REM
REM  이 파일을 더블클릭하면:
REM    1. Python 3.12가 없으면 자동으로 다운로드+설치
REM    2. 필요한 패키지 자동 다운로드
REM    3. 단일 실행파일 CapCutSRT.exe 생성
REM
REM  생성 위치: dist\CapCutSRT.exe (이 파일 하나만 남에게 전송 가능)
REM  최초 실행 시 Whisper 모델 약 1.5GB 다운로드됨 (인터넷 필요)
REM  이후 완전 오프라인 동작
REM ======================================================================
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo.
echo ================================================
echo   CapCutSRT Windows 빌드 시작
echo ================================================
echo.

REM ---------- [1/5] Python 확인 ----------
set PYTHON_CMD=
where python >nul 2>nul && set PYTHON_CMD=python
where py >nul 2>nul && if "!PYTHON_CMD!"=="" set PYTHON_CMD=py -3.12

if "!PYTHON_CMD!"=="" goto install_python

REM Python 버전 확인 (3.10 이상 필요)
for /f "tokens=2" %%v in ('!PYTHON_CMD! --version 2^>^&1') do set PYVER=%%v
echo [1/5] 기존 Python 감지: !PYVER!
echo !PYVER! | findstr /r "^3\.1[0-9]" >nul || goto install_python
goto have_python

:install_python
echo [1/5] Python 3.12 설치 시작...
echo       python.org 에서 공식 설치 파일 다운로드 중...
set PYINST=%TEMP%\python-3.12.8-amd64.exe
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile '%PYINST%'"
if errorlevel 1 (
    echo [오류] Python 설치 파일 다운로드 실패. 인터넷 연결을 확인하세요.
    pause
    exit /b 1
)
echo       설치 실행 중... (조용히 진행, 1-2분 소요)
"%PYINST%" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=1
if errorlevel 1 (
    echo [오류] Python 설치 실패
    pause
    exit /b 1
)
del "%PYINST%"
REM 현재 세션 PATH 갱신
set PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%
set PYTHON_CMD=python
echo       Python 설치 완료

:have_python
!PYTHON_CMD! --version
echo.

REM ---------- [2/5] 가상환경 생성 ----------
if not exist .venv (
    echo [2/5] 가상환경 생성...
    !PYTHON_CMD! -m venv .venv
    if errorlevel 1 (
        echo [오류] 가상환경 생성 실패
        pause
        exit /b 1
    )
) else (
    echo [2/5] 기존 가상환경 사용
)

REM ---------- [3/5] 의존성 설치 ----------
echo [3/5] 의존성 다운로드 및 설치... (최초 1회 5~10분 소요)
.venv\Scripts\python -m pip install --upgrade pip --quiet
.venv\Scripts\pip install -r requirements.txt pyinstaller --quiet
if errorlevel 1 (
    echo [오류] 패키지 설치 실패
    pause
    exit /b 1
)

REM ---------- [4/5] 이전 빌드 정리 ----------
echo [4/5] 이전 빌드 정리
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist

REM ---------- [5/5] PyInstaller 단일 파일 빌드 ----------
echo [5/5] 실행파일 빌드... (5~10분 소요, 커피 한 잔!)
.venv\Scripts\pyinstaller CapCutSRT.spec --noconfirm --clean
if errorlevel 1 (
    echo [오류] 빌드 실패
    pause
    exit /b 1
)

echo.
echo ================================================
echo   빌드 완료!
echo ================================================
echo.
echo 생성된 파일: %CD%\dist\CapCutSRT.exe
echo.
echo 이 파일을 다른 사람에게 공유하세요.
echo 받는 사람은 이 .exe 하나만 있으면 됩니다 (Python 설치 불필요).
echo 최초 실행 시 Whisper 모델 다운로드 (~1.5GB)가 한 번 일어납니다.
echo.
REM 파일 크기 표시
for %%A in ("dist\CapCutSRT.exe") do echo 파일 크기: %%~zA bytes
echo.
explorer /select,"%CD%\dist\CapCutSRT.exe"
pause
