#!/usr/bin/env bash
# CapCutSRT macOS .dmg 인스톨러 빌드
#
# 전제: dist/CapCutSRT.app 가 이미 있어야 함 (build_mac.sh로 먼저 빌드)
#
# 결과: dist/CapCutSRT-<버전>.dmg
# 안에 들어있는 것:
#   - CapCutSRT.app
#   - Applications 폴더 심볼릭 링크 (드래그 앤 드롭 설치용)
#   - Install.command (더블클릭 자동 설치 — /Applications 복사 + xattr -cr + 실행)
#   - README.txt

set -euo pipefail
cd "$(dirname "$0")"

APP_NAME="CapCutSRT.app"
APP_PATH="dist/$APP_NAME"
VERSION="1.0.0"
DMG_NAME="CapCutSRT-${VERSION}.dmg"
DMG_PATH="dist/$DMG_NAME"
STAGING="dist/dmg_staging"
VOL_NAME="CapCutSRT"

if [ ! -d "$APP_PATH" ]; then
    echo "오류: $APP_PATH 가 없습니다. 먼저 ./build_mac.sh 로 앱을 빌드하세요." >&2
    exit 1
fi

echo
echo "================================================"
echo "  CapCutSRT DMG 인스톨러 빌드"
echo "================================================"
echo

rm -rf "$STAGING" "$DMG_PATH"
mkdir -p "$STAGING"

echo "[1/5] .app 복사 ($(du -sh "$APP_PATH" | cut -f1))"
cp -R "$APP_PATH" "$STAGING/"

echo "[2/5] /Applications 심볼릭 링크"
ln -s /Applications "$STAGING/Applications"

echo "[3/5] Install.command 작성"
cat > "$STAGING/Install.command" <<'INSTALL_EOF'
#!/bin/bash
# CapCutSRT 자동 설치 — 더블클릭하면 다음을 자동 실행:
#   1. /Applications/CapCutSRT.app 으로 복사 (기존 것 덮어쓰기)
#   2. macOS Gatekeeper 격리 속성 제거 (xattr -cr) → "확인되지 않은 개발자" 경고 우회
#   3. 앱 실행

set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="CapCutSRT.app"
DST="/Applications/$APP"

echo
echo "================================================"
echo "  CapCutSRT 자동 설치"
echo "================================================"
echo

if [ ! -d "$DIR/$APP" ]; then
    echo "❌ 오류: $DIR/$APP 를 찾을 수 없습니다."
    echo "   DMG가 정상적으로 마운트되었는지 확인하세요."
    read -n 1 -s -r -p "아무 키나 누르면 종료합니다..."
    exit 1
fi

if [ -e "$DST" ]; then
    echo "[1/4] 기존 설치 제거..."
    rm -rf "$DST"
fi

echo "[2/4] /Applications 폴더로 복사 중..."
cp -R "$DIR/$APP" "$DST"

echo "[3/4] macOS Gatekeeper 격리 해제..."
xattr -cr "$DST"

echo "[4/4] 앱 실행..."
open "$DST"

echo
echo "✅ 설치 완료! /Applications/$APP"
echo "이 창은 닫아도 됩니다."
echo
sleep 3
INSTALL_EOF
chmod +x "$STAGING/Install.command"

echo "[4/5] README.txt 작성"
cat > "$STAGING/README.txt" <<'README_EOF'
CapCutSRT — CapCut용 자막 추출 + 프로젝트 빌더 (macOS)
==========================================================

설치 방법 (둘 중 하나):

  ★ 권장: Install.command 를 더블클릭
    → 자동으로 /Applications 에 설치 + 격리 해제 + 실행

  또는 수동 설치:
    1. CapCutSRT.app 를 Applications 폴더로 드래그
    2. 처음 실행 시 macOS가 막으면:
       → Finder에서 우클릭 → "열기" 선택 (한 번만)

첫 실행 시 Whisper 모델(약 1.5GB)이 자동 다운로드됩니다.
이후 인터넷 없이 동작합니다.

문제 해결:
  - "확인되지 않은 개발자" 경고: Install.command 사용 권장
  - 앱이 안 열림: 시스템 설정 → 개인정보 보호 및 보안 → 보안 섹션에서 허용
README_EOF

echo "[5/5] hdiutil로 DMG 생성 중... (1~3분 소요)"
hdiutil create -volname "$VOL_NAME" \
    -srcfolder "$STAGING" \
    -ov -format UDZO \
    -fs HFS+ \
    "$DMG_PATH" >/dev/null

rm -rf "$STAGING"

SIZE=$(du -h "$DMG_PATH" | cut -f1)
echo
echo "================================================"
echo "  ✅ 빌드 완료"
echo "================================================"
echo
echo "  결과:  $DMG_PATH"
echo "  크기:  $SIZE"
echo
echo "사용자 안내:"
echo "  1. DMG 더블클릭으로 마운트"
echo "  2. Install.command 더블클릭 → 자동 설치 + 실행"
echo
open dist/ 2>/dev/null || true
