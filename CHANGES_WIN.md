# 변경 사항 요약 (Windows 적용용)

이번 세션에서 `capcut_project.py`와 `gui.py`에 적용된 변경 사항입니다.
Windows PC에 적용하려면 아래 내용을 그대로 반영하면 됩니다.

---

## 추가된 기능

1. **영상 클립 속도 자동 매칭**
   - 자막 슬롯이 영상 길이보다 길면 → speed < 1.0 (슬로우)
   - 자막 슬롯이 영상 길이보다 짧으면 → speed > 1.0 (빠르게)
   - 결과: 마지막 프레임 freeze 현상 제거. 영상 전체가 정확히 슬롯에 맞춰짐.

2. **클립 효과 (keyframe 기반, 캐시 의존성 없음)**
   - 이미지·영상 모두 동일하게 적용
   - 9가지 단일 효과 + 1가지 자동 섞기 모드
   - GUI 드롭다운에서 선택

---

## 1) `capcut_project.py` 변경

### 1-A. `_make_speed()` — speed 파라미터 추가

**위치:** `def _make_speed():` 함수

**변경 전:**
```python
def _make_speed() -> dict:
    return {"curve_speed": None, "id": _new_uuid(), "mode": 0, "speed": 1.0, "type": "speed"}
```

**변경 후:**
```python
def _make_speed(speed: float = 1.0) -> dict:
    return {"curve_speed": None, "id": _new_uuid(), "mode": 0, "speed": speed, "type": "speed"}
```

---

### 1-B. `_video_segment()` — speed / keyframes / uniform_scale 옵션 추가

**위치:** `def _video_segment(...):`

**변경 전 시그니처:**
```python
def _video_segment(material_id: str, target_start: int, target_duration: int,
                   extra_refs: list[str], source_duration: int | None = None,
                   volume: float = 0.0) -> dict:
```

**변경 후 시그니처:**
```python
def _video_segment(material_id: str, target_start: int, target_duration: int,
                   extra_refs: list[str], source_duration: int | None = None,
                   volume: float = 0.0, speed: float = 1.0,
                   common_keyframes: list[dict] | None = None,
                   uniform_scale_on: bool = True) -> dict:
```

**함수 본문 두 곳 변경:**

```python
        # ... clip 블록은 그대로 ...
        "common_keyframes": common_keyframes or [],   # ← [] 였던 부분을 이렇게
```

```python
        "source_timerange": {"duration": src_dur, "start": 0},
        "speed": speed,                                # ← 1.0 하드코드를 speed 변수로
        "target_timerange": {"duration": target_duration, "start": target_start},
```

```python
        "track_attribute": 1,
        "track_render_index": 0,
        "uniform_scale": {"on": uniform_scale_on, "value": 1.0},   # ← True를 변수로
        "visible": True,
        "volume": volume,
    }
```

---

### 1-C. 클립 효과(keyframe) 빌더 — 신규 코드

**위치:** `def _empty_track(...):` 바로 위에 새 섹션 추가

```python
# ---------------- 클립 효과 (keyframe) ----------------
# 캐시된 effect 자원에 의존하지 않는 순수 JSON 키프레임. 이미지/영상 모두 동일 적용.

CLIP_EFFECTS = (
    "none",
    "zoom_in", "zoom_out", "random_zoom",
    "fade_in", "fade_out", "fade_in_out",
    "zoom_in_fade", "zoom_out_fade",
    "mixed",  # 컷마다 효과를 순환 (지루하지 않게)
)

# mixed 모드의 회전 리스트 — 5종을 컷 순서대로 사이클
MIX_ROTATION = (
    "zoom_in",
    "zoom_out",
    "zoom_in_fade",
    "fade_in_out",
    "zoom_out_fade",
)

FADE_US = 500_000  # 0.5초
ZOOM_LEVEL = 0.2   # 1.0 ↔ 1.2


def _kf_point(time_offset_us: int, value: float) -> dict:
    return {
        "curveType": "Line",
        "graphID": "",
        "id": _new_uuid(),
        "left_control": {"x": 0.0, "y": 0.0},
        "right_control": {"x": 0.0, "y": 0.0},
        "time_offset": int(time_offset_us),
        "values": [float(value)],
    }


def _kf_property(prop_type: str, frames: list[tuple[int, float]]) -> dict:
    return {
        "id": _new_uuid(),
        "keyframe_list": [_kf_point(t, v) for t, v in frames],
        "material_id": "",
        "property_type": prop_type,
    }


def _zoom_kfs(target_dur: int, start: float, end: float) -> list[dict]:
    return [
        _kf_property("KFTypeScaleX", [(0, start), (target_dur, end)]),
        _kf_property("KFTypeScaleY", [(0, start), (target_dur, end)]),
    ]


def _fade_in_out_kfs(target_dur: int, fade: int = FADE_US) -> list[dict]:
    if target_dur <= 2 * fade:
        half = max(target_dur // 2, 1)
        return [_kf_property("KFTypeAlpha", [
            (0, 0.0), (half, 1.0), (target_dur, 0.0),
        ])]
    return [_kf_property("KFTypeAlpha", [
        (0, 0.0), (fade, 1.0),
        (target_dur - fade, 1.0), (target_dur, 0.0),
    ])]


def _build_clip_kfs(effect: str, target_dur: int, idx: int) -> tuple[list[dict], bool]:
    """효과 이름 → (keyframe properties, uniform_scale을 꺼야 하는지).

    줌 효과는 KFTypeScaleX/Y로 X·Y를 따로 키프레이밍하므로 uniform_scale.on=False가 안전.
    """
    # mixed: 컷 순서로 회전 — 단일 효과 분기 재사용
    if effect == "mixed":
        effect = MIX_ROTATION[idx % len(MIX_ROTATION)]

    kfs: list[dict] = []
    disable_uniform = False

    if effect == "zoom_in" or effect == "zoom_in_fade":
        kfs += _zoom_kfs(target_dur, 1.0, 1.0 + ZOOM_LEVEL)
        disable_uniform = True
    elif effect == "zoom_out" or effect == "zoom_out_fade":
        kfs += _zoom_kfs(target_dur, 1.0 + ZOOM_LEVEL, 1.0)
        disable_uniform = True
    elif effect == "random_zoom":
        if idx % 2 == 0:
            kfs += _zoom_kfs(target_dur, 1.0, 1.0 + ZOOM_LEVEL)
        else:
            kfs += _zoom_kfs(target_dur, 1.0 + ZOOM_LEVEL, 1.0)
        disable_uniform = True

    if effect == "fade_in":
        kfs += [_kf_property("KFTypeAlpha", [(0, 0.0), (FADE_US, 1.0)])]
    elif effect == "fade_out":
        s = max(target_dur - FADE_US, 0)
        kfs += [_kf_property("KFTypeAlpha", [(s, 1.0), (target_dur, 0.0)])]
    elif effect in ("fade_in_out", "zoom_in_fade", "zoom_out_fade"):
        kfs += _fade_in_out_kfs(target_dur)

    return kfs, disable_uniform
```

---

### 1-D. `build_project()` — `clip_effect` 파라미터 추가

**시그니처 변경:**
```python
def build_project(
    srt_path: Path,
    image_paths: list[Path],
    audio_path: Path,
    output_dir: Path,
    project_name: str,
    clip_effect: str = "none",        # ← 추가
) -> Path:
    """프로젝트 폴더 한 벌을 생성하고 그 경로를 반환.

    Args:
        clip_effect: 클립별 키프레임 효과 (CLIP_EFFECTS 중 하나).
                     "none" / "zoom_in" / "zoom_out" / "random_zoom" /
                     "fade_in" / "fade_out" / "fade_in_out" /
                     "zoom_in_fade" / "zoom_out_fade" / "mixed".
    ...
    """
    project_name = project_name.replace(" ", "_")
    if clip_effect not in CLIP_EFFECTS:                        # ← 추가
        raise ValueError(f"알 수 없는 효과: {clip_effect}. 가능: {CLIP_EFFECTS}")
```

---

### 1-E. `build_project()` 본문 — 영상 분기 재구성

**위치:** `for i, (seg, img_path) in enumerate(zip(segments, image_paths)):` 루프 안

**변경 전:**
```python
        # === video 트랙 (이미지는 다음 자막 시작 직전까지 늘어남) ===
        speed = _make_speed()
        canvas = _make_canvas()
        scm = _make_sound_channel_mapping()
        vs = _make_vocal_separation()
        draft["materials"]["speeds"].append(speed)
        draft["materials"]["canvases"].append(canvas)
        draft["materials"]["sound_channel_mappings"].append(scm)
        draft["materials"]["vocal_separations"].append(vs)

        # 이미지 vs 영상 분기. 영상은 자기 길이를 넘는 자막엔 마지막 프레임 freeze.
        if img_path.suffix.lower() in VIDEO_EXTS:
            mat = _make_video_clip_material(img_path)
            video_full_us = mat["duration"]
            src_dur = min(img_durations[i], video_full_us)
        else:
            mat = _make_image_video_material(img_path, img_durations[i])
            src_dur = img_durations[i]
        draft["materials"]["videos"].append(mat)
        video_track["segments"].append(_video_segment(
            material_id=mat["id"],
            target_start=img_starts[i],
            target_duration=img_durations[i],
            extra_refs=[speed["id"], canvas["id"], scm["id"], vs["id"]],
            source_duration=src_dur,
            volume=0.0,
        ))
```

**변경 후:**
```python
        # === video 트랙 (이미지/영상 모두 다음 자막 시작 직전까지 슬롯을 채움) ===
        # 영상은 speed를 조정해 비디오 전체를 슬롯에 정확히 맞춘다 (freeze 프레임 없음).
        # speed = 비디오길이 / 슬롯길이.  슬롯이 더 길면 <1.0 (슬로우), 짧으면 >1.0 (빠름).
        if img_path.suffix.lower() in VIDEO_EXTS:
            mat = _make_video_clip_material(img_path)
            video_full_us = mat["duration"]
            clip_speed = video_full_us / img_durations[i] if img_durations[i] > 0 else 1.0
            src_dur = video_full_us
        else:
            mat = _make_image_video_material(img_path, img_durations[i])
            clip_speed = 1.0
            src_dur = img_durations[i]

        speed = _make_speed(clip_speed)
        canvas = _make_canvas()
        scm = _make_sound_channel_mapping()
        vs = _make_vocal_separation()
        draft["materials"]["speeds"].append(speed)
        draft["materials"]["canvases"].append(canvas)
        draft["materials"]["sound_channel_mappings"].append(scm)
        draft["materials"]["vocal_separations"].append(vs)

        draft["materials"]["videos"].append(mat)

        kfs, disable_uniform = _build_clip_kfs(clip_effect, img_durations[i], i)

        video_track["segments"].append(_video_segment(
            material_id=mat["id"],
            target_start=img_starts[i],
            target_duration=img_durations[i],
            extra_refs=[speed["id"], canvas["id"], scm["id"], vs["id"]],
            source_duration=src_dur,
            volume=0.0,
            speed=clip_speed,
            common_keyframes=kfs,
            uniform_scale_on=not disable_uniform,
        ))
```

핵심 변경 포인트:
- 영상의 경우 `clip_speed = video_full_us / img_durations[i]` 계산
- 영상의 `src_dur = video_full_us` (전체 길이 사용, freeze 안 함)
- `_build_clip_kfs(...)` 호출로 키프레임 생성
- `_video_segment(...)`에 `speed=`, `common_keyframes=`, `uniform_scale_on=` 인자 전달

---

## 2) `gui.py` 변경

### 2-A. `ProjectBuilderWorker` — `clip_effect` 파라미터 추가

**`__init__` 변경:**
```python
    def __init__(self, srt: str, images: list[str], audio: str, out_dir: str, name: str,
                 clip_effect: str = "none"):
        super().__init__()
        self.srt = srt
        self.images = images
        self.audio = audio
        self.out_dir = out_dir
        self.name = name
        self.clip_effect = clip_effect          # ← 추가
```

**`run()` 변경 — `build_project` 호출 시 인자 전달:**
```python
            proj_dir = capcut_project.build_project(
                Path(self.srt),
                [Path(p) for p in self.images],
                Path(self.audio),
                Path(self.out_dir),
                self.name,
                clip_effect=self.clip_effect,    # ← 추가
            )
```

---

### 2-B. "클립 효과" 드롭다운 UI 추가

**위치:** `ProjectBuilderTab.__init__`의 "Step 3 · 출력" 카드. `copy_row` 뒤, `layout.addWidget(oc)` 직전에 추가.

```python
        # 클립 효과 (키프레임 기반 — 캐시 의존 없음, 이미지·영상 동일 적용)
        effect_row = QHBoxLayout()
        effect_row.setSpacing(10)
        eff_lbl = QLabel("클립 효과")
        eff_lbl.setMinimumWidth(90)
        effect_row.addWidget(eff_lbl)
        self.effect_box = QComboBox()
        self.effect_box.addItem("없음", "none")
        self.effect_box.addItem("줌 인 (점점 확대)", "zoom_in")
        self.effect_box.addItem("줌 아웃 (점점 축소)", "zoom_out")
        self.effect_box.addItem("랜덤 줌 (컷마다 번갈아)", "random_zoom")
        self.effect_box.addItem("페이드 인", "fade_in")
        self.effect_box.addItem("페이드 아웃", "fade_out")
        self.effect_box.addItem("페이드 인+아웃", "fade_in_out")
        self.effect_box.addItem("줌 인 + 페이드 인·아웃", "zoom_in_fade")
        self.effect_box.addItem("줌 아웃 + 페이드 인·아웃", "zoom_out_fade")
        self.effect_box.addItem("✨ 다양하게 자동 섞기 (추천)", "mixed")
        effect_row.addWidget(self.effect_box, 1)
        ol.addLayout(effect_row)
```

---

### 2-C. `_build()` — 효과 값 읽어 worker로 전달

**위치:** `_build` 메서드의 `self.worker = ProjectBuilderWorker(...)` 호출부

**변경 전:**
```python
        self.worker = ProjectBuilderWorker(
            str(srt_for_build), images_for_build, audio_for_build,
            str(self.output_dir), name,
        )
```

**변경 후:**
```python
        clip_effect = self.effect_box.currentData()
        self.worker = ProjectBuilderWorker(
            str(srt_for_build), images_for_build, audio_for_build,
            str(self.output_dir), name,
            clip_effect=clip_effect,
        )
```

---

## 효과 종류 한눈에 보기

| 내부값 | GUI 라벨 | 동작 |
|--------|---------|------|
| `none` | 없음 | 키프레임 없음 |
| `zoom_in` | 줌 인 (점점 확대) | scale 1.0 → 1.2 |
| `zoom_out` | 줌 아웃 (점점 축소) | scale 1.2 → 1.0 |
| `random_zoom` | 랜덤 줌 (컷마다 번갈아) | 짝/홀수 컷 줌인/줌아웃 교차 |
| `fade_in` | 페이드 인 | alpha 0 → 1 (첫 0.5초) |
| `fade_out` | 페이드 아웃 | alpha 1 → 0 (마지막 0.5초) |
| `fade_in_out` | 페이드 인+아웃 | 양쪽 0.5초 |
| `zoom_in_fade` | 줌 인 + 페이드 인·아웃 | 줌인 + 페이드 동시 |
| `zoom_out_fade` | 줌 아웃 + 페이드 인·아웃 | 줌아웃 + 페이드 동시 |
| `mixed` | ✨ 다양하게 자동 섞기 (추천) | 5종 효과를 컷 순서대로 순환 |

---

## 적용 순서 (Windows에서)

1. `capcut_project.py` 열고:
   - 1-A: `_make_speed` 함수 시그니처 한 줄 교체
   - 1-B: `_video_segment` 함수 시그니처 + 본문 3곳 교체
   - 1-C: `_empty_track` 위에 클립 효과 섹션 통째로 붙여넣기
   - 1-D: `build_project` 시그니처에 `clip_effect` 추가 + 검증 라인 추가
   - 1-E: 영상 분기 통째로 교체

2. `gui.py` 열고:
   - 2-A: `ProjectBuilderWorker.__init__`과 `run()` 수정
   - 2-B: "Step 3 · 출력" 카드에 effect_row 블록 추가
   - 2-C: `_build`의 worker 생성 부분 수정

3. 동작 확인:
   ```
   python -c "import capcut_project as c; print(c.CLIP_EFFECTS)"
   ```
   `('none', 'zoom_in', ..., 'mixed')` 출력되면 OK.

---

## 참고 — `KFTypeAlpha` 검증 필요

페이드 효과는 `KFTypeAlpha` property를 사용. 이 사용자 시스템에선 텍스트(자막)
애니메이션엔 사용된 이력이 있지만 **video clip의 keyframe 형태로는 직접 검증되지 않음**.
CapCut Windows에서 페이드가 적용 안 되면 property 이름이 다를 가능성. 그땐 줌 효과만 사용 권장.

줌 효과(`KFTypeScaleX`/`KFTypeScaleY`)는 사용자 프로젝트에서 사용 사례가 확인됨.
