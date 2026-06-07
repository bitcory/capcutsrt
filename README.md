# CapCut SRT

오디오/비디오 → SRT 자막 추출 + CapCut 프로젝트 자동 생성 도구.

두 가지 기능이 한 앱에 들어있습니다:

1. **🎙 SRT 추출** — 음성 파일에서 자막을 뽑아 표준 SRT로 저장 (faster-whisper 기반, 오프라인)
2. **🎬 CapCut 프로젝트** — SRT 자막 + 이미지/영상 N개 + 오디오 1개 → 캡컷 드래프트 폴더 한 벌 자동 생성

---

## macOS 빌드

### 사전 준비

- macOS 11 (Big Sur) 이상
- Python 3.10 이상 (3.12 권장)
- 인터넷 연결 (의존성 + 모델 최초 다운로드)
- 약 4 GB 디스크 (의존성 + 모델 캐시)

Python이 없으면:

```bash
# Homebrew 없으면 먼저 설치
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

brew install python@3.12
```

### 자동 빌드

```bash
chmod +x build_mac.sh
./build_mac.sh
```

이 한 줄이 다 합니다:

1. Python 3.10+ 확인
2. `.venv` 생성 + 의존성 설치 (faster-whisper, PySide6, Pillow, PyInstaller …)
3. 이전 빌드 정리
4. PyInstaller로 `dist/CapCutSRT.app` 생성

소요: 의존성 5~10분 + 빌드 5~10분.

### 수동 빌드 (스크립트 없이)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pyinstaller
pyinstaller CapCutSRT.spec --noconfirm --clean
```

결과: `dist/CapCutSRT.app`

### 실행

```bash
open dist/CapCutSRT.app
```

또는 Finder에서 `dist/CapCutSRT.app` 더블클릭.

> 첫 실행 시 macOS Gatekeeper가 막을 수 있습니다. 시스템 설정 → 개인정보 보호 및 보안 → "그래도 열기" 클릭.

---

## 사용법

### 탭 1 · SRT 추출

1. 오디오/비디오 파일을 드래그 또는 클릭으로 선택
2. **모델**, **언어**, **음성 필터(VAD)**, **환각 자막 제거** 옵션 설정
3. `▶ 자막 추출 시작` → 저장 위치 지정 → 완료 후 SRT 파일 생성

#### 모델 선택 가이드
- `turbo` — 속도/정확도 균형 (권장)
- `large-v3` — 최고 정확도, 가장 느림
- `tiny`/`base`/`small`/`medium` — 가벼움

#### VAD(음성 필터) 설정
- 깔끔한 말소리 (강의, 인터뷰, 대화) → **ON**
- 음악·배경음 섞임 (노래, 나레이션 위 BGM) → **OFF**

#### 환각 자막 제거
침묵/배경음 구간에 Whisper가 끼워넣는 가짜 자막("구독 좋아요", "다음 영상에서 만나요" 류)을 자동으로 거름. 기본 ON.

### 탭 2 · CapCut 프로젝트

음악 + 자막 + 이미지/영상 슬라이드를 캡컷 프로젝트로 한 번에 만드는 기능.

#### 절차

**Step 1 · 오디오 + 가사**
- 오디오 파일 선택 → `🎙 오디오에서 가사 추출` 또는 `📄 기존 SRT 불러오기`
- 텍스트 박스에서 자막을 직접 편집 가능 (시간/내용 모두)

**Step 2 · 이미지/영상**
- 폴더 선택. 폴더 안의 이미지(jpg/png/webp …) + 영상(mp4/mov/mkv …)을 자연 정렬로 사용
- **자막 개수 = 미디어 개수**가 되어야 빌드 가능 (1:1 매칭)
- 파일명을 `1.jpg`, `2.mp4`, `3.png` 식으로 두면 순서대로 매칭됨

**Step 3 · 출력**
- 출력 폴더 선택, 프로젝트 이름 입력 (비우면 오디오 파일명)
- "미디어를 프로젝트 폴더에 복사" — CapCut의 "미디어 미연결" 경고를 피하고 싶으면 ON

`▶ 프로젝트 만들기` 클릭하면 완료. **`📁 CapCut 드래프트 폴더 열기`** 버튼으로 캡컷 폴더 열고 생성된 프로젝트 폴더를 통째로 그 안에 옮기면 됨. 캡컷을 다시 켜면 프로젝트 목록에 나타남.

#### 동작 원리

**자막 timing** — Whisper의 `word_timestamps=True`로 단어별 정확한 시각을 받아 segment 시작/끝을 첫/마지막 단어 시각으로 보정. 노래에서 보컬 시작점이 chunk 경계로 일찍 잡히는 문제를 줄임.

**이미지/영상 트랙 채우기** — 각 미디어가 다음 자막 시작 직전까지 화면을 유지함. 즉 인트로 간주(0초~첫 자막)에는 첫 이미지가, 자막 사이 중간 간주에는 직전 이미지가 화면을 채워 검은 화면이 안 생김. 자막은 별도 트랙이라 보컬 시각에만 뜸.

**영상 처리**
- 영상이 자막 길이보다 길면: 영상 처음부터 자막 길이만큼만 잘려서 표시
- 영상이 짧으면: 영상 재생 후 마지막 프레임 freeze
- 영상 자체 오디오는 음소거 (배경 음원이 별도 트랙)

**캡컷 호환성** — 사용자 머신의 가장 최근 정상 프로젝트(텍스트 머터리얼 있는 것)를 템플릿으로 가져와서 폰트 양식을 상속. 따라서 캡컷에서 빈 프로젝트라도 한 번 자막을 만들어 저장한 적이 있어야 함. macOS / Windows 둘 다 지원 (`draft_info.json` / `draft_content.json` 자동 인식).

#### 캡컷 드래프트 폴더 위치
- macOS: `~/Movies/CapCut/User Data/Projects/com.lveditor.draft/`
- Windows: `%LOCALAPPDATA%\CapCut\User Data\Projects\com.lveditor.draft\`

---

## 트러블슈팅

### "CapCut 프로젝트 폴더에서 템플릿으로 쓸 프로젝트를 찾지 못했습니다"
캡컷에서 한 번도 자막 들어간 프로젝트를 만든 적이 없을 때 발생. 캡컷을 켜고 빈 프로젝트에 텍스트(자막) 한 줄만 추가하고 저장한 후 다시 시도.

### macOS Gatekeeper가 앱 실행 차단
서명 안 한 PyInstaller 빌드라 처음엔 차단됨. 시스템 설정 → 개인정보 보호 및 보안 → "그래도 열기" 또는 터미널에서:

```bash
xattr -cr dist/CapCutSRT.app
```

### "ArgumentError: Invalid argument" (한글 경로)
Windows 한정 — macOS에서는 발생 안 함. 그래도 발생하면 입력 파일을 `/tmp` 같은 ASCII 경로로 옮긴 후 시도.

### 자막이 보컬보다 일찍/늦게 나옴
노래는 본질적으로 부정확함 (Whisper는 발화 학습이라 음악+보컬 분리 약함). 해결책:
1. 텍스트 박스에서 SRT 시간 직접 조정 후 빌드 (가장 정확)
2. VAD 옵션을 노래는 OFF로 두고 시도
3. 그래도 안 맞으면 보컬 분리(Demucs 등) 전처리 필요 — 이건 현재 앱에 없음

### Whisper 모델 다운로드가 너무 느림 / 막힘
faster-whisper는 Hugging Face Hub에서 모델을 받음. VPN/방화벽 환경에선 막힐 수 있음. 한 번 받으면 `~/.cache/huggingface/`에 캐시되어 이후엔 오프라인 동작.

### 빌드는 됐는데 .app이 안 열림
콘솔에서 직접 실행해 에러 확인:

```bash
dist/CapCutSRT.app/Contents/MacOS/CapCutSRT
```

PySide6 / Qt 관련 dylib 누락이면 `pip install --upgrade PySide6` 후 재빌드.

---

## 파일 구조

```
.
├── gui.py              메인 GUI (PySide6, 두 탭)
├── transcribe.py       CLI용 SRT 추출 (옵션, GUI는 직접 사용 안함)
├── capcut_project.py   캡컷 드래프트 빌더
├── CapCutSRT.spec      PyInstaller 설정 (Win onefile / macOS .app 분기)
├── requirements.txt    의존성 (faster-whisper, PySide6, Pillow)
├── app.ico             Windows 아이콘 (macOS는 자동 무시)
├── build_mac.sh        macOS 자동 빌드 스크립트
└── README.md
```

---

## 라이선스 / 크레딧

- Whisper 모델: [OpenAI Whisper](https://github.com/openai/whisper) → [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (CTranslate2 변환본)
- GUI: [PySide6](https://doc.qt.io/qtforpython/) (Qt 6, LGPL)
- 미디어 메타: [PyAV](https://github.com/PyAV-Org/PyAV) / [Pillow](https://python-pillow.org/)
