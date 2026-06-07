# CapCutSRT 디자인 시스템

PySide6 기반 데스크톱 앱의 시각 디자인 명세. 라이트 모드 + 녹색 액센트, shadcn-style 카드/타이포 + Phosphor outline 아이콘(=Lucide 유사)을 기준으로 한다.

## 1. 컬러 팔레트

### 배경 / 텍스트
| 토큰 | 값 | 용도 |
|------|------|------|
| `bg/canvas` | `#f8fafc` | 윈도우 본 배경 |
| `bg/card` | `#ffffff` | 카드 표면 |
| `bg/result` | `#ecfdf5` | 결과 카드(성공 상태) 배경 |
| `text/primary` | `#0f172a` | 본문 헤딩 |
| `text/secondary` | `#334155` | 상태 메시지 |
| `text/muted` | `#64748b` | 서브 라벨, 가이드 |
| `text/disabled` | `#94a3b8` | 비활성 버튼 |

### Border / Divider
| 토큰 | 값 | 용도 |
|------|------|------|
| `border/default` | `#e2e8f0` | 카드, 탭 pane |
| `border/strong` | `#cbd5e1` | 입력, 일반 버튼 |
| `border/success` | `#b8f2d6` | 결과 카드 |

### Accent · Green Scale
| 토큰 | 값 | 용도 |
|------|------|------|
| `green/900` | `#016837` | Primary 텍스트 / 활성 hover 보더 |
| `green/700` | `#00814F` | hover 그라데이션 시작 |
| `green/600` | `#00996D` | 기본 강조, focus 링, 토글 ON |
| `green/500` | `#00B380` | 그라데이션 끝 |
| `green/300` | `#b8f2d6` | 결과 카드 보더 |
| `green/100` | `#ecfdf5` | hover 배경, 결과 카드 배경 |

### 그라데이션
- **Hero header**: `linear-gradient(135°, #064e3b → #047857@58% → #0f9f75)` + 우상단의 절제된 화이트 radial highlight
- **Primary 버튼**: 짙은 녹색 대각 그라데이션
- **Active 탭**: 연녹색 fill + 녹색 텍스트
- **Progress chunk**: `linear-gradient(90°, #016837 → #00B380)`

> Hero 위젯은 `paintEvent`에서 `QLinearGradient` + `QRadialGradient`로 직접 그린다. QSS `background-color: qlineargradient(...)`는 paintEvent를 override한 위젯에서는 그려지지 않는다.

## 2. 타이포그래피

`-apple-system, 'Segoe UI', 'Apple SD Gothic Neo', 'Noto Sans KR', sans-serif`.

| 클래스 | 크기 | weight | 색상 | 용도 |
|------|------|--------|------|------|
| Hero title | 22px | 800 | white | 헤더 메인 타이틀, letter-spacing −0.5px |
| Hero eyebrow | 10px | 700 | rgba(255,255,255,0.78) | 헤더 위 라벨, letter-spacing 3px, UPPERCASE |
| Hero subtitle | 12px | 400 | rgba(255,255,255,0.86) | 헤더 서브 |
| Section | 11px | 700 | `#64748b` | 그룹 헤더, letter-spacing 1.2px, UPPERCASE |
| Body | 13px | 400 | `#0f172a` | 기본 라벨 |
| Status | 12px | 400 | `#334155` | 진행 상태 |
| Result path | 12px | 400 (Mono) | `#016837` | 결과 경로 — Menlo/Consolas |

## 3. 레이아웃

- 윈도우 기본 사이즈 780 × 760, 화면 중앙 자동 배치
- 윈도우 콘텐츠 좌우 패딩 22px
- 위젯 간 수직 spacing 8 ~ 14px
- 카드 내부 패딩 16 / 12px

## 4. 컴포넌트

### Hero Header
- 높이 68px 고정, 둥근 모서리 12px
- paintEvent에서 직접 그라데이션 + 우상단 화이트 radial 두 번 stack
- 안에 eyebrow / title / subtitle 3행 (좌상단 정렬)

### Card (`#card`)
- 배경 `#ffffff`, 보더 `#dbe3ea`, radius 10px
- `QGraphicsDropShadowEffect`로 soft shadow:
  - blurRadius 14, offset (0, 2), color `rgba(15,23,42,0.06)`
- 결과 카드(`#resultCard`)는 보더 `#b8f2d6`, 배경 `#ecfdf5`로 변형

### Drop Zone
- 점선 보더(1px dashed `#94a3b8`), radius 12px, 패딩 22px
- hover 시 보더 `#00B380`, 배경 `#f0fdf7`
- `[active="true"]` / `[selected="true"]` 상태에서는 보더 `#00996D` solid + 배경 `#ecfdf5`

### Pill Button (기본)
- radius 8px
- 배경 white, 보더 `#cbd5e1`, 텍스트 `#0f172a`
- hover: 보더 `#00996D` + 텍스트 `#016837`
- pressed: 배경 `#ecfdf5`
- disabled: 배경 `#f1f5f9`, 텍스트 `#94a3b8`, 보더 `#e2e8f0`
- 패딩 `9px 18px`, font 13px / 500

### Primary Button (`#primary`)
- radius 8px
- 배경 녹색 대각 그라데이션, 텍스트 white, weight 700
- hover 그라데이션 한 단계 밝게 (#00814F → #00C896)
- disabled: 배경 `#cbd5e1`, 텍스트 white
- 패딩 `12px 24px`, font 14px

### Tab
- pane: radius 14px, 보더 `#e2e8f0`, 배경 white
- `tab-bar { alignment: left; left: 8px; }` — 좌측 정렬
- 비활성 탭: 배경 white, 텍스트 `#64748b`, 위 보더만 둥근 12px
- 활성 탭: 녹색 그라데이션 fill, 텍스트 white
- hover(비활성): 텍스트 `#016837`, 배경 `#ecfdf5`

### Input (QLineEdit / QTextEdit / QComboBox)
- 배경 white, 보더 `#cbd5e1`
- QLineEdit / QComboBox: radius 8px, 패딩 `7px 10~12px`
- QTextEdit: radius 12px, 패딩 10px, 선택 색 `#b8f2d6`
- focus 시: 보더 2px solid `#00996D`

### Toggle (QCheckBox indicator)
- 40 × 22px PNG (3× supersampling)
- ON 트랙 `#00996D`, OFF 트랙 `#cbd5e1`, knob white

### Progress Bar
- 트랙 `#f1f5f9`, radius 10px, 보더 없음
- chunk: 녹색 그라데이션, radius 10px
- 텍스트 `#0f172a`, 11px / 600

### Scroll Bar
- 5px pill, 트랙 transparent
- 핸들 `#cbd5e1` / hover `#00996D`

## 5. 아이콘

`qtawesome` + Phosphor 폰트 세트(`ph.*`). Lucide와 시각적으로 거의 동일한 outline 스타일.

| 사용처 | 아이콘 | 색상 |
|--------|--------|------|
| 탭 — SRT 추출 | `microphone` | `#0f172a` |
| 탭 — CapCut 프로젝트 | `film-strip` | `#0f172a` |
| 추출 / 시작 버튼 | `microphone` / `play` | `#016837` (대비) / `#ffffff` (Primary 위) |
| 중지 | `stop` | `#0f172a` |
| 빌드 | `play` | `#ffffff` |
| 폴더 열기 | `folder-open` | 상황에 따라 `#016837` / `#0f172a` |
| SRT 열기 / 불러오기 | `file-text` | `#016837` / `#0f172a` |
| 새 파일 | `arrow-clockwise` | `#0f172a` |

`lucide(name, color, size)` 헬퍼로 일관 호출. qtawesome 누락 시 빈 `QIcon` 폴백.

## 6. Qt 한계 · 우회

웹 디자인 명세에서 Qt 데스크톱으로 옮길 때 그대로 못 들어온 것들:

| 원래 효과 | Qt 처리 |
|----------|---------|
| `<feTurbulence>` SVG noise overlay | 생략. 단색 그라데이션만 |
| `backdrop-filter: blur` (글래스 모피즘) | Qt 미지원 → 일반 알파 배경으로 단순화 |
| 곡선 컷아웃 SVG wave | 생략. Hero 하단은 평평한 둥근 사각형 |
| 박스 섀도우 (`box-shadow`) | QSS 미지원 → `QGraphicsDropShadowEffect`로 위젯별 적용 |
| 라디얼 그라데이션 highlight | `QRadialGradient` + paintEvent에서 직접 그림 |
| 탭 좌측 정렬 (CSS `text-align`) | `QTabWidget::tab-bar { alignment: left; left: 8px; }` |

## 7. 핵심 파일 매핑

- `gui.py` 1090행대 `DARK_QSS` 문자열 — 전역 스타일시트
- `gui.py` `hero_header()` — 헤더 위젯 + paintEvent 직접 페인팅
- `gui.py` `apply_card_shadow()` — 카드 그림자 헬퍼
- `gui.py` `lucide()` — Phosphor 아이콘 헬퍼
- `gui.py` `_write_toggle_png()` — 토글 PNG 동적 생성
