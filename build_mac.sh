#!/usr/bin/env bash
# ======================================================================
#  CapCutSRT macOS 자동 빌드 스크립트
#
#  동작:
#    1. Python 3.10+ 확인 (없으면 brew install python@3.12 안내)
#    2. .venv 생성 + 의존성 설치
#    3. PyInstaller로 onedir + .app 번들 생성
#
#  결과물: dist/CapCutSRT.app
#  최초 실행 시 Whisper 모델 약 1.5GB 다운로드됨 (인터넷 필요).
#  이후 완전 오프라인 동작.
# ======================================================================
set -euo pipefail
cd "$(dirname "$0")"

echo
echo "================================================"
echo "  CapCutSRT macOS 빌드 시작"
echo "================================================"
echo

# ---------- [1/5] Python 확인 ----------
PY=""
for cand in python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
        ver=$("$cand" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
        major=$("$cand" -c 'import sys; print(sys.version_info.major)')
        minor=$("$cand" -c 'import sys; print(sys.version_info.minor)')
        if [ "$major" -eq 3 ] && [ "$minor" -ge 10 ]; then
            PY="$cand"
            echo "[1/5] Python $ver 감지: $(command -v $cand)"
            break
        fi
    fi
done
if [ -z "$PY" ]; then
    cat <<'MSG'
[오류] Python 3.10 이상이 필요합니다.

설치 방법:
  brew install python@3.12

Homebrew가 없다면 먼저:
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
MSG
    exit 1
fi

# ---------- [2/5] 가상환경 ----------
if [ ! -d .venv ]; then
    echo "[2/5] 가상환경 생성..."
    "$PY" -m venv .venv
else
    echo "[2/5] 기존 가상환경 사용"
fi

# ---------- [3/5] 의존성 설치 ----------
echo "[3/5] 의존성 다운로드 및 설치... (최초 1회 5~10분)"
.venv/bin/python -m pip install --upgrade pip --quiet
.venv/bin/pip install -r requirements.txt pyinstaller --quiet

# ---------- [4/5] 이전 빌드 정리 ----------
echo "[4/5] 이전 빌드 정리"
rm -rf build dist

# ---------- [5/5] 빌드 ----------
echo "[5/5] 실행파일 빌드... (5~10분 소요)"
.venv/bin/pyinstaller CapCutSRT.spec --noconfirm --clean

echo
echo "================================================"
echo "  빌드 완료!"
echo "================================================"
echo
echo "생성된 앱: $(pwd)/dist/CapCutSRT.app"
echo
echo "실행: 더블클릭 또는  open dist/CapCutSRT.app"
echo "최초 실행 시 Whisper 모델 다운로드(~1.5GB)가 한 번 일어납니다."
echo
open dist/ 2>/dev/null || true
