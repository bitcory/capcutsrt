#!/usr/bin/env bash
# 릴리즈 자동화 스크립트
# 사용법: ./release.sh ["커밋 메시지"]
#
# 동작:
#   1. 최신 v태그를 찾아 패치 버전을 +1 (예: v1.0.0 -> v1.0.1)
#   2. 변경사항이 있으면 자동 커밋
#   3. master 푸시 + 새 v태그 푸시
#   -> GitHub Actions가 윈도우 exe + 맥 app을 각각 빌드해서 Release에 자동 첨부
set -euo pipefail
cd "$(dirname "$0")"

# 1. 최신 태그 찾기 (없으면 v0.0.0부터)
latest=$(git tag -l 'v*' --sort=-v:refname | head -1)
latest=${latest:-v0.0.0}

# 2. 패치 버전 +1
ver=${latest#v}
IFS='.' read -r major minor patch <<<"$ver"
new="v${major}.${minor}.$((patch + 1))"

# 3. 커밋 메시지 (인자로 받거나 기본값)
msg="${1:-release $new}"

# 4. 변경사항 있으면 커밋
if [ -n "$(git status --porcelain)" ]; then
  git add -A
  git commit -m "$msg"
  echo "커밋 완료: $msg"
else
  echo "변경사항 없음 — 태그만 생성"
fi

# 5. 소스 + 태그 푸시
git push origin HEAD
git tag "$new" -m "$msg"
git push origin "$new"

echo ""
echo "✅ $new 릴리즈 빌드 시작됨"
echo "   진행 상황: https://github.com/bitcory/capcutsrt/actions"
echo "   완료 후:   https://github.com/bitcory/capcutsrt/releases/tag/$new"
