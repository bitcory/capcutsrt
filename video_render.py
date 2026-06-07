"""직접 영상 렌더링 (캡컷 없이 mp4 출력).

오디오 + 자막 + 이미지/영상 폴더 → mp4 (H.264 + AAC).

구조:
- PIL로 매 프레임 합성 (배경 + 웨이브폼 + 자막 2줄)
- imageio-ffmpeg 번들 ffmpeg에 raw rgb24로 파이프 인코딩
- 자막은 1줄(현재, 굵게/흰색) + 2줄(대기, 얇게/회색) 구조에 슬라이드 애니메이션
- 웨이브폼은 librosa로 STFT + 비트 감지 사전 계산 후 프레임별 매핑

`capcut_project.parse_srt_text`와 `IMAGE_EXTS/VIDEO_EXTS`를 그대로 재사용해
탭2와 자막/미디어 매칭 규칙(1:1)을 동일하게 유지한다.
"""
from __future__ import annotations

import math
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from capcut_project import IMAGE_EXTS, VIDEO_EXTS, parse_srt_text


WAVEFORM_STYLES = ("none", "bars", "circular", "wave", "mirror")
LAYOUTS = ("lyrics_center_wave_bottom", "lyrics_bottom_wave_top", "lyrics_bottom_wave_bottom")
SLIDE_DIRECTIONS = ("up", "fade", "left")
CLIP_ANIMATIONS = (
    "none", "zoom_in", "zoom_out", "random_zoom",
    "fade_in", "fade_out", "fade_in_out",
    "zoom_in_fade", "zoom_out_fade", "ken_burns", "mixed",
)
SCENE_TRANSITIONS = ("cut", "dissolve", "fade", "slide_left")
# mixed 모드에서 클립별로 순환 적용할 효과 시퀀스
_MIXED_CYCLE = ("zoom_in_fade", "zoom_out_fade", "ken_burns", "zoom_in", "zoom_out")


@dataclass
class RenderConfig:
    audio_path: Path
    srt_text: str
    media_paths: list[Path]
    output_path: Path

    width: int = 1920
    height: int = 1080
    fps: int = 30

    # Bold가 None이면 Regular에 stroke를 줘서 가짜 굵게 처리.
    font_regular_path: Optional[Path] = None
    font_bold_path: Optional[Path] = None
    font_size_current: int = 64
    font_size_queue: int = 44

    waveform_style: str = "bars"
    layout: str = "lyrics_center_wave_bottom"
    slide_direction: str = "up"
    beat_sync: bool = True

    # 클립 애니메이션 (이미지 한 장 안에서 일어나는 모션/페이드)
    clip_animation: str = "none"
    # 인접 클립 사이 장면 전환 효과
    scene_transition: str = "cut"
    # 장면 전환 윈도우 길이(초). cut이면 무시.
    transition_duration: float = 0.6

    # 다음 자막으로 슬라이드되는 시간(초). 자막 끝나기 직전 이 시간 동안 보간.
    slide_duration: float = 0.4
    # 첫 자막 시작 전 이 시간(초)부터 첫 가사를 대기 줄에 미리 표시. 0이면 비활성.
    intro_preview_s: float = 3.0
    n_bands: int = 48  # 웨이브폼 막대/주파수 빈 개수


def _fit_cover(img: Image.Image, target: tuple[int, int]) -> Image.Image:
    """object-fit: cover와 동일. 비율 유지 + 중앙 크롭 + 리사이즈."""
    tw, th = target
    iw, ih = img.size
    tr = tw / th
    ir = iw / ih
    if ir > tr:
        new_w = int(ih * tr)
        x_off = (iw - new_w) // 2
        img = img.crop((x_off, 0, x_off + new_w, ih))
    else:
        new_h = int(iw / tr)
        y_off = (ih - new_h) // 2
        img = img.crop((0, y_off, iw, y_off + new_h))
    return img.resize((tw, th), Image.LANCZOS).convert("RGB")


def _load_media_image(path: Path, target: tuple[int, int]) -> Image.Image:
    """이미지 파일은 그대로, 비디오 파일은 첫 프레임만 추출 (v1 한계).

    비디오 전체 재생은 메모리/복잡도 비용이 커서 first-frame still로 처리.
    동영상 자체로 보고 싶으면 캡컷 빌더(탭2)를 쓰는 게 맞다.
    """
    suffix = path.suffix.lower()
    if suffix in VIDEO_EXTS:
        import av
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            for frame in container.decode(stream):
                img = frame.to_image()
                break
            else:
                raise ValueError(f"비디오에서 프레임을 읽지 못함: {path}")
    else:
        img = Image.open(path)
        if img.mode == "P":
            img = img.convert("RGBA")
    return _fit_cover(img.convert("RGB"), target)


def _load_font(path: Optional[Path], size: int) -> ImageFont.FreeTypeFont:
    """폰트 파일 경로가 있으면 truetype, 없으면 PIL 기본 폰트.

    PIL 기본 폰트는 한글이 깨지므로 None이면 시스템 폰트 자동 탐색을 시도한다.
    """
    if path is not None and path.exists():
        try:
            return ImageFont.truetype(str(path), size)
        except OSError:
            pass
    # 폴백: 시스템 한글 지원 폰트 찾기
    for sysfont in _system_korean_fonts():
        try:
            return ImageFont.truetype(sysfont, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _system_korean_fonts() -> list[str]:
    """플랫폼별 한글 지원 폰트 경로 후보."""
    if sys.platform == "darwin":
        return [
            "/System/Library/Fonts/AppleSDGothicNeo.ttc",
            "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
            "/Library/Fonts/AppleSDGothicNeo.ttc",
        ]
    if sys.platform.startswith("win"):
        return [
            "C:/Windows/Fonts/malgun.ttf",
            "C:/Windows/Fonts/malgunbd.ttf",
            "C:/Windows/Fonts/gulim.ttc",
        ]
    return [
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]


def _precompute_waveform(audio_path: Path, fps: int, n_bands: int,
                          beat_sync: bool, progress_cb: Optional[Callable[[int, str], None]] = None
                          ) -> tuple[np.ndarray, float, np.ndarray]:
    """librosa로 STFT + 비트 감지를 한 번에 계산.

    Returns:
        bands_per_frame: (n_bands, total_frames) — 0~1로 정규화된 막대 높이
        duration_s: 오디오 길이(초)
        beat_mask: (total_frames,) — 비트 프레임은 1, 아니면 0 (beat_sync=True일 때만)
    """
    import librosa
    if progress_cb:
        progress_cb(2, "오디오 로드 중…")
    y, sr = librosa.load(str(audio_path), sr=22050, mono=True)
    duration_s = len(y) / sr
    total_frames = int(math.ceil(duration_s * fps))

    if progress_cb:
        progress_cb(5, "STFT 계산 중…")
    hop_length = max(1, sr // fps)
    n_fft = 2048
    S = np.abs(librosa.stft(y, n_fft=n_fft, hop_length=hop_length))

    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
    # 로그 스케일로 빈 분할 — 저음/중음/고음이 균등하게 보이도록.
    band_edges = np.logspace(np.log10(60), np.log10(sr / 2 * 0.9), n_bands + 1)
    bands = np.zeros((n_bands, S.shape[1]), dtype=np.float32)
    for i in range(n_bands):
        lo, hi = band_edges[i], band_edges[i + 1]
        mask = (freqs >= lo) & (freqs < hi)
        if mask.any():
            bands[i] = S[mask].mean(axis=0)
    bands = bands / (bands.max() + 1e-9)

    # Attack 빠르고 release 느린 envelope (시각적으로 자연스러움).
    decayed = np.zeros_like(bands)
    decayed[:, 0] = bands[:, 0]
    decay = 0.82
    for t in range(1, bands.shape[1]):
        prev = decayed[:, t - 1] * decay
        decayed[:, t] = np.maximum(prev, bands[:, t])

    beat_mask = np.zeros(decayed.shape[1], dtype=np.float32)
    if beat_sync:
        if progress_cb:
            progress_cb(8, "비트 감지 중…")
        try:
            _tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=hop_length)
            for bf in beat_frames:
                if 0 <= bf < beat_mask.shape[0]:
                    beat_mask[bf] = 1.0
            # 비트 프레임 주변 막대 부스트
            for bf in beat_frames:
                if 0 <= bf < decayed.shape[1]:
                    decayed[:, bf] = np.minimum(1.0, decayed[:, bf] * 1.5 + 0.15)
        except Exception:
            # librosa.beat이 실패하면 amplitude만 사용 (조용한 음악 등)
            pass

    # n_frames에 맞춰 trim/pad
    if decayed.shape[1] >= total_frames:
        decayed = decayed[:, :total_frames]
        beat_mask = beat_mask[:total_frames]
    else:
        pad = total_frames - decayed.shape[1]
        decayed = np.concatenate(
            [decayed, np.zeros((n_bands, pad), dtype=np.float32)], axis=1,
        )
        beat_mask = np.concatenate([beat_mask, np.zeros(pad, dtype=np.float32)])

    return decayed, duration_s, beat_mask


def _draw_text_centered(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont,
                         cx: int, cy: int, fill: tuple, stroke_width: int = 0,
                         stroke_fill: Optional[tuple] = None) -> None:
    """텍스트 (cx, cy) 중앙 정렬. 줄바꿈은 자동 처리 안 함 (자막은 보통 한 줄)."""
    try:
        bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        x = cx - tw // 2 - bbox[0]
        y = cy - th // 2 - bbox[1]
    except AttributeError:
        # PIL 폴백
        tw, th = draw.textsize(text, font=font)
        x = cx - tw // 2
        y = cy - th // 2
    draw.text((x, y), text, font=font, fill=fill,
              stroke_width=stroke_width, stroke_fill=stroke_fill)


def _segment_index_at(t_us: int, seg_starts: np.ndarray, n: int) -> int:
    """t_us가 어느 자막 인덱스에 속하는지. 탭2와 동일하게 다음 자막 시작 직전까지를 그 자막 영역으로 본다."""
    if n == 0:
        return -1
    if t_us < seg_starts[0]:
        return -1  # 인트로 (첫 자막 전)
    # binary search would be faster but linear is fine for typical N (~100)
    for i in range(n - 1, -1, -1):
        if seg_starts[i] <= t_us:
            return i
    return -1


def _lyric_state_at(t_us: int, seg_starts: np.ndarray, seg_texts: list[str],
                     slide_duration_us: int, intro_preview_us: int = 0):
    """현재/다음/그다음 자막 텍스트 + 전환 progress(0~1)를 반환.

    intro_preview_us > 0이면 첫 자막 시작 그 시간 전부터 대기 줄에 첫 가사를 미리 표시.
    그보다 더 이른 시점에는 가사를 표시하지 않음 (빈 화면).
    """
    n = len(seg_texts)
    if n == 0:
        return "", "", "", 0.0
    cur_idx = _segment_index_at(t_us, seg_starts, n)
    if cur_idx < 0:
        # 첫 자막 시작 intro_preview_us 이내에 들어왔으면 미리 보여주고, 아니면 빈 화면.
        if intro_preview_us > 0 and (seg_starts[0] - t_us) <= intro_preview_us:
            return "", seg_texts[0], seg_texts[1] if n > 1 else "", 0.0
        return "", "", "", 0.0
    current = seg_texts[cur_idx]
    next_ = seg_texts[cur_idx + 1] if cur_idx + 1 < n else ""
    after_next = seg_texts[cur_idx + 2] if cur_idx + 2 < n else ""
    progress = 0.0
    if cur_idx + 1 < n:
        boundary = int(seg_starts[cur_idx + 1])
        window_start = boundary - slide_duration_us
        if t_us >= window_start:
            progress = max(0.0, min(1.0, (t_us - window_start) / slide_duration_us))
    return current, next_, after_next, progress


def _ease_in_out(p: float) -> float:
    return p * p * (3 - 2 * p)


def _draw_lyrics(canvas: Image.Image, current: str, next_: str, after_next: str,
                  progress: float, slide_dir: str,
                  font_bold: ImageFont.FreeTypeFont, font_reg: ImageFont.FreeTypeFont,
                  line1_y: int, line2_y: int, w: int,
                  fake_bold: bool,
                  bold_font_factory: Callable[[int], ImageFont.FreeTypeFont],
                  size_current: int, size_queue: int) -> None:
    """자막 2줄 렌더. progress=0이면 정적 표시, >0이면 보간.

    Bold 폰트가 없으면 stroke로 가짜 굵게.
    """
    draw = ImageDraw.Draw(canvas, "RGBA")
    line_height = line2_y - line1_y
    p = _ease_in_out(progress)

    bold_stroke = 2 if fake_bold else 0

    if progress == 0.0:
        if current:
            _draw_text_centered(draw, current, font_bold, w // 2, line1_y,
                                (255, 255, 255, 255),
                                stroke_width=bold_stroke, stroke_fill=(255, 255, 255, 255))
        if next_:
            _draw_text_centered(draw, next_, font_reg, w // 2, line2_y,
                                (170, 170, 170, 220))
        return

    # 슬라이드 중에는 current(line1 위치의 옛 가사)를 그리지 않는다 — 3줄 동시 노출 방지.
    # next는 한 가지 폰트(Bold)에 크기를 queue_size → current_size로 보간해 그려 ghost 제거.
    # 색상은 회색 → 흰색으로 보간.
    if slide_dir == "up":
        dy = int(line_height * p)
        if next_:
            y_mid = line2_y - dy
            size = int(size_queue + (size_current - size_queue) * p)
            font_now = bold_font_factory(size)
            gray = int(170 + (255 - 170) * p)
            alpha = int(220 + (255 - 220) * p)
            # 슬라이드 후반 50%부터 stroke로 굵게 — 시각적 무게감 증가
            sw = bold_stroke if (fake_bold and p > 0.5) else 0
            _draw_text_centered(draw, next_, font_now, w // 2, y_mid,
                                (gray, gray, gray, alpha),
                                stroke_width=sw, stroke_fill=(gray, gray, gray, alpha))
        if after_next:
            _draw_text_centered(draw, after_next, font_reg, w // 2, line2_y + line_height - dy,
                                (170, 170, 170, int(220 * p)))
        return

    if slide_dir == "fade":
        # fade는 위치 이동이 없어서 3줄 노출 문제가 없음. current도 fade out으로 표시 가능.
        if current:
            _draw_text_centered(draw, current, font_bold, w // 2, line1_y,
                                (255, 255, 255, int(255 * (1 - p))),
                                stroke_width=bold_stroke, stroke_fill=(255, 255, 255, int(255 * (1 - p))))
        if next_:
            _draw_text_centered(draw, next_, font_bold, w // 2, line1_y,
                                (255, 255, 255, int(255 * p)),
                                stroke_width=bold_stroke, stroke_fill=(255, 255, 255, int(255 * p)))
            _draw_text_centered(draw, next_, font_reg, w // 2, line2_y,
                                (170, 170, 170, int(220 * (1 - p))))
        if after_next:
            _draw_text_centered(draw, after_next, font_reg, w // 2, line2_y,
                                (170, 170, 170, int(220 * p)))
        return

    # left: 가로 슬라이드. up과 같은 사이즈 보간 방식 적용 (ghost 제거)
    if next_:
        y_mid = int(line2_y - (line2_y - line1_y) * p)
        size = int(size_queue + (size_current - size_queue) * p)
        font_now = bold_font_factory(size)
        gray = int(170 + (255 - 170) * p)
        alpha = int(220 + (255 - 220) * p)
        sw = bold_stroke if (fake_bold and p > 0.5) else 0
        _draw_text_centered(draw, next_, font_now, w // 2, y_mid,
                            (gray, gray, gray, alpha),
                            stroke_width=sw, stroke_fill=(gray, gray, gray, alpha))
    if after_next:
        x_off = int(w * 0.4 * (1 - p))
        _draw_text_centered(draw, after_next, font_reg, w // 2 + x_off, line2_y,
                            (170, 170, 170, int(220 * p)))


def _draw_waveform(canvas: Image.Image, bands: np.ndarray, beat: float,
                    style: str, region: tuple[int, int, int, int]) -> None:
    """region (x, y, w, h) 안에 웨이브폼 그리기. beat은 0/1로 부스트 컬러.

    style="none"이면 아무것도 그리지 않고 리턴.
    """
    if style == "none":
        return
    x, y, w, h = region
    n = len(bands)
    if n == 0 or w <= 0 or h <= 0:
        return
    draw = ImageDraw.Draw(canvas, "RGBA")

    # 색상: 비트일 때 더 밝게.
    base_color = (180, 220, 255, 220)
    if beat > 0:
        base_color = (255, 255, 255, 240)

    if style == "bars":
        bar_w = max(2, w // n - 2)
        gap = max(1, (w - bar_w * n) // max(1, n - 1))
        for i, mag in enumerate(bands):
            bx = x + i * (bar_w + gap)
            bh = int(h * float(mag))
            draw.rounded_rectangle(
                (bx, y + h - bh, bx + bar_w, y + h),
                radius=max(2, bar_w // 3),
                fill=base_color,
            )
        return

    if style == "mirror":
        bar_w = max(2, w // n - 2)
        gap = max(1, (w - bar_w * n) // max(1, n - 1))
        cy = y + h // 2
        for i, mag in enumerate(bands):
            bx = x + i * (bar_w + gap)
            bh = int((h // 2) * float(mag))
            draw.rounded_rectangle((bx, cy - bh, bx + bar_w, cy + bh),
                                   radius=max(2, bar_w // 3), fill=base_color)
        return

    if style == "wave":
        # 평균값을 따라 부드러운 폴리라인
        cy = y + h // 2
        amp = h // 2
        pts = []
        for i, mag in enumerate(bands):
            px = x + int(i * (w / max(1, n - 1)))
            sign = -1 if i % 2 == 0 else 1
            py = cy + int(sign * amp * float(mag))
            pts.append((px, py))
        if len(pts) >= 2:
            draw.line(pts, fill=base_color, width=3, joint="curve")
        return

    if style == "circular":
        cx = x + w // 2
        cy = y + h // 2
        inner_r = min(w, h) // 4
        outer_max = min(w, h) // 2 - 8
        for i, mag in enumerate(bands):
            ang = (i / n) * 2 * math.pi - math.pi / 2
            length = inner_r + int((outer_max - inner_r) * float(mag))
            ix = cx + int(inner_r * math.cos(ang))
            iy = cy + int(inner_r * math.sin(ang))
            ox = cx + int(length * math.cos(ang))
            oy = cy + int(length * math.sin(ang))
            draw.line((ix, iy, ox, oy), fill=base_color, width=4)
        return


def _resolve_clip_anim(anim: str, seg_idx: int) -> str:
    """mixed/random은 segment 인덱스에 따라 실제 효과로 해석."""
    if anim == "mixed":
        return _MIXED_CYCLE[seg_idx % len(_MIXED_CYCLE)]
    if anim == "random_zoom":
        return "zoom_in" if seg_idx % 2 == 0 else "zoom_out"
    return anim


def _apply_clip_animation(base: Image.Image, anim: str, p: float,
                            w: int, h: int, seg_idx: int) -> Image.Image:
    """base는 이미 w×h로 fit된 RGB 이미지. p는 0~1 세그먼트 진행도.

    효과:
    - zoom_in: 1.0 → 1.12로 점진 확대
    - zoom_out: 1.12 → 1.0
    - ken_burns: zoom_in + 가로 패닝
    - fade_in/out/in_out: 검은색과 alpha blend (앞/뒤 25%)
    - zoom_in/out_fade: 위 두 가지 결합
    """
    effective = _resolve_clip_anim(anim, seg_idx)
    if effective == "none":
        return base

    p = max(0.0, min(1.0, p))
    img = base

    # 줌 계산
    zoom = 1.0
    pan_x = 0.0
    if effective in ("zoom_in", "zoom_in_fade"):
        zoom = 1.0 + 0.12 * p
    elif effective in ("zoom_out", "zoom_out_fade"):
        zoom = 1.12 - 0.12 * p
    elif effective == "ken_burns":
        zoom = 1.10 + 0.05 * p
        pan_x = (p - 0.5) * 0.08  # 좌→우로 천천히 패닝
        if seg_idx % 2 == 1:
            pan_x = -pan_x

    if zoom != 1.0 or pan_x != 0.0:
        nw = int(w * zoom)
        nh = int(h * zoom)
        big = base.resize((nw, nh), Image.LANCZOS)
        x_center = (nw - w) // 2 + int(pan_x * (nw - w))
        y_center = (nh - h) // 2
        x_off = max(0, min(nw - w, x_center))
        y_off = max(0, min(nh - h, y_center))
        img = big.crop((x_off, y_off, x_off + w, y_off + h))

    # 페이드 계산 (앞 25%, 뒤 25%)
    fade_in_dur = 0.25
    fade_out_dur = 0.25
    alpha = 1.0
    if effective in ("fade_in", "fade_in_out", "zoom_in_fade", "zoom_out_fade"):
        if p < fade_in_dur:
            alpha = p / fade_in_dur
    if effective in ("fade_out", "fade_in_out", "zoom_in_fade", "zoom_out_fade"):
        if p > 1 - fade_out_dur:
            alpha = min(alpha, (1 - p) / fade_out_dur)
    if alpha < 1.0:
        black = Image.new("RGB", (w, h), (0, 0, 0))
        img = Image.blend(black, img.convert("RGB"), alpha)

    return img


def _apply_scene_transition(curr: Image.Image, next_img: Image.Image,
                              blend_p: float, kind: str, w: int, h: int) -> Image.Image:
    """blend_p: 0~1, 0=curr만, 1=next만 보임. cut이면 호출되지 않는다."""
    blend_p = max(0.0, min(1.0, blend_p))
    curr_rgb = curr.convert("RGB")
    next_rgb = next_img.convert("RGB")
    if kind == "dissolve":
        return Image.blend(curr_rgb, next_rgb, blend_p)
    if kind == "fade":
        # 검은 화면을 거치는 페이드 (전반: curr→검정, 후반: 검정→next)
        black = Image.new("RGB", (w, h), (0, 0, 0))
        if blend_p < 0.5:
            return Image.blend(curr_rgb, black, blend_p * 2)
        return Image.blend(black, next_rgb, (blend_p - 0.5) * 2)
    if kind == "slide_left":
        offset = int(w * blend_p)
        result = Image.new("RGB", (w, h), (0, 0, 0))
        result.paste(curr_rgb, (-offset, 0))
        result.paste(next_rgb, (w - offset, 0))
        return result
    return curr_rgb


def _compute_layout(layout: str, w: int, h: int, font_size_cur: int, font_size_q: int
                     ) -> tuple[int, int, tuple[int, int, int, int]]:
    """레이아웃별 (line1_y, line2_y, waveform_region(x,y,w,h)) 산출."""
    margin = max(60, w // 32)
    wave_h = max(80, h // 8)
    line_gap = int(font_size_cur * 0.9 + font_size_q * 0.6)
    if layout == "lyrics_center_wave_bottom":
        line1_y = h // 2 - line_gap // 2
        line2_y = line1_y + line_gap
        wave_region = (margin, h - wave_h - 40, w - 2 * margin, wave_h)
    elif layout == "lyrics_bottom_wave_top":
        line1_y = int(h * 0.82) - line_gap
        line2_y = int(h * 0.82)
        wave_region = (margin, 40, w - 2 * margin, wave_h)
    else:  # lyrics_bottom_wave_bottom
        wave_region = (margin, h - wave_h - 30, w - 2 * margin, wave_h)
        line1_y = wave_region[1] - line_gap - 30
        line2_y = wave_region[1] - 30
    return line1_y, line2_y, wave_region


def _vignette_overlay(w: int, h: int) -> Image.Image:
    """자막 가독성용 비네팅 (아래쪽 그라데이션 어둡게)."""
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    steps = 30
    for i in range(steps):
        alpha = int(80 * (i / steps))
        y0 = int(h * (1 - 0.45 * (i + 1) / steps))
        y1 = int(h * (1 - 0.45 * i / steps))
        draw.rectangle((0, y0, w, y1), fill=(0, 0, 0, alpha))
    return overlay


def render_video(cfg: RenderConfig,
                  progress_cb: Optional[Callable[[int, str], None]] = None,
                  is_cancelled: Optional[Callable[[], bool]] = None) -> Path:
    """메인 진입점. 동기 함수. GUI는 QThread로 감싸 호출."""
    segs = parse_srt_text(cfg.srt_text)
    if not segs:
        raise ValueError("자막이 비어있습니다. SRT 형식을 확인하세요.")
    if len(cfg.media_paths) != len(segs):
        raise ValueError(
            f"자막 {len(segs)}개와 미디어 {len(cfg.media_paths)}개가 일치하지 않습니다 (1:1 매칭 필요)."
        )

    # 자막 시작 시각 배열 + 텍스트 배열 (us 단위)
    seg_starts = np.array([s.start_us for s in segs], dtype=np.int64)
    seg_texts = [s.text.replace("\n", " ") for s in segs]
    slide_duration_us = int(cfg.slide_duration * 1_000_000)
    intro_preview_us = int(cfg.intro_preview_s * 1_000_000)

    if progress_cb:
        progress_cb(0, "초기화 중…")

    # 1) 웨이브폼 + 비트 사전 계산
    bands, audio_duration_s, beat_mask = _precompute_waveform(
        cfg.audio_path, cfg.fps, cfg.n_bands, cfg.beat_sync, progress_cb,
    )

    # 2) 미디어 사전 로딩 (각 segment에 1:1) — 메모리 사용량은 이미지 N개 × W*H*3 바이트
    if progress_cb:
        progress_cb(12, f"미디어 {len(cfg.media_paths)}개 로드 중…")
    media_imgs: list[Image.Image] = []
    for i, p in enumerate(cfg.media_paths):
        media_imgs.append(_load_media_image(p, (cfg.width, cfg.height)))
        if progress_cb and i % 5 == 0:
            pct = 12 + int(8 * (i + 1) / len(cfg.media_paths))
            progress_cb(pct, f"미디어 {i+1}/{len(cfg.media_paths)}")
        if is_cancelled and is_cancelled():
            raise RuntimeError("사용자가 취소했습니다.")

    # 3) 폰트 로드 + 슬라이드 사이즈 보간용 캐시
    font_bold = _load_font(cfg.font_bold_path, cfg.font_size_current)
    fake_bold = cfg.font_bold_path is None
    bold_source_path = cfg.font_bold_path if not fake_bold else cfg.font_regular_path
    if fake_bold:
        font_bold = _load_font(cfg.font_regular_path, cfg.font_size_current)
    font_reg = _load_font(cfg.font_regular_path, cfg.font_size_queue)

    _font_size_cache: dict[int, ImageFont.FreeTypeFont] = {
        cfg.font_size_current: font_bold,
    }

    def bold_font_factory(size: int) -> ImageFont.FreeTypeFont:
        """슬라이드 도중 사이즈 보간을 위해 같은 bold 경로의 폰트를 size별로 캐시."""
        if size not in _font_size_cache:
            _font_size_cache[size] = _load_font(bold_source_path, size)
        return _font_size_cache[size]

    # 4) 레이아웃
    line1_y, line2_y, wave_region = _compute_layout(
        cfg.layout, cfg.width, cfg.height, cfg.font_size_current, cfg.font_size_queue,
    )
    vignette = _vignette_overlay(cfg.width, cfg.height)

    # 5) ffmpeg 파이프 열기
    import imageio_ffmpeg
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    cfg.output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe, "-y",
        "-loglevel", "error",
        # 비디오 입력 (stdin)
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{cfg.width}x{cfg.height}", "-r", str(cfg.fps),
        "-i", "-",
        # 오디오 입력 (파일)
        "-i", str(cfg.audio_path),
        # 인코더
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(cfg.output_path),
    ]
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
        bufsize=cfg.width * cfg.height * 3 * 4,
    )
    assert proc.stdin is not None

    total_frames = int(math.ceil(audio_duration_s * cfg.fps))
    if progress_cb:
        progress_cb(22, f"인코딩 시작 · 총 {total_frames}프레임 ({audio_duration_s:.0f}s)")

    # 각 클립(미디어)의 표시 구간 — 이미지가 화면에 보이는 시작/끝 시각(초).
    # 첫 자막 시작 전(인트로)에는 첫 이미지 보이는 식으로 탭2 로직 그대로 차용.
    n_segs = len(segs)
    clip_windows: list[tuple[float, float]] = []
    for i in range(n_segs):
        start_s = 0.0 if i == 0 else seg_starts[i] / 1_000_000
        end_s = seg_starts[i + 1] / 1_000_000 if i + 1 < n_segs else audio_duration_s
        clip_windows.append((start_s, end_s))
    transition_dur = cfg.transition_duration if cfg.scene_transition != "cut" else 0.0

    try:
        for f_idx in range(total_frames):
            if is_cancelled and is_cancelled():
                proc.stdin.close()
                proc.wait()
                if cfg.output_path.exists():
                    cfg.output_path.unlink()
                raise RuntimeError("사용자가 취소했습니다.")
            t_s = f_idx / cfg.fps
            t_us = int(t_s * 1_000_000)
            seg_idx = max(0, _segment_index_at(t_us, seg_starts, n_segs))

            # 현재 클립 + 클립 내 progress 계산
            cs, ce = clip_windows[seg_idx]
            seg_dur = max(0.001, ce - cs)
            p_seg = max(0.0, min(1.0, (t_s - cs) / seg_dur))
            bg_curr = _apply_clip_animation(
                media_imgs[seg_idx], cfg.clip_animation, p_seg,
                cfg.width, cfg.height, seg_idx,
            )

            # 다음 클립과의 장면 전환 윈도우?
            if (transition_dur > 0 and seg_idx + 1 < n_segs):
                next_cs = clip_windows[seg_idx + 1][0]
                t_to_next = next_cs - t_s
                if 0 < t_to_next < transition_dur:
                    blend_p = 1 - (t_to_next / transition_dur)
                    # 다음 클립의 진행도는 막 시작되는 상태에 가까움 — 음수일 수도 있어 0으로 클램프
                    next_cs2, next_ce2 = clip_windows[seg_idx + 1]
                    next_seg_dur = max(0.001, next_ce2 - next_cs2)
                    next_p_seg = max(0.0, (t_s - next_cs2) / next_seg_dur)
                    bg_next = _apply_clip_animation(
                        media_imgs[seg_idx + 1], cfg.clip_animation, next_p_seg,
                        cfg.width, cfg.height, seg_idx + 1,
                    )
                    bg_curr = _apply_scene_transition(
                        bg_curr, bg_next, blend_p, cfg.scene_transition,
                        cfg.width, cfg.height,
                    )

            canvas = bg_curr.copy().convert("RGBA")
            canvas.alpha_composite(vignette)

            # 웨이브폼
            f_band = bands[:, f_idx] if f_idx < bands.shape[1] else np.zeros(cfg.n_bands)
            f_beat = beat_mask[f_idx] if f_idx < beat_mask.shape[0] else 0.0
            _draw_waveform(canvas, f_band, float(f_beat), cfg.waveform_style, wave_region)

            # 자막
            cur, nxt, after, prog = _lyric_state_at(
                t_us, seg_starts, seg_texts, slide_duration_us, intro_preview_us,
            )
            _draw_lyrics(canvas, cur, nxt, after, prog, cfg.slide_direction,
                         font_bold, font_reg, line1_y, line2_y, cfg.width, fake_bold,
                         bold_font_factory, cfg.font_size_current, cfg.font_size_queue)

            # rgb24로 변환 + 파이프 송신
            rgb = canvas.convert("RGB").tobytes()
            proc.stdin.write(rgb)

            if progress_cb and f_idx % max(1, cfg.fps) == 0:
                pct = 22 + int(75 * (f_idx + 1) / total_frames)
                progress_cb(pct, f"인코딩 · {f_idx+1}/{total_frames} ({t_s:.1f}s)")

        proc.stdin.close()
        stderr = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg 실패 (rc={rc})\n{stderr[:1000]}")
        if progress_cb:
            progress_cb(100, "완료")
        return cfg.output_path
    except BrokenPipeError as e:
        stderr = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        proc.kill()
        raise RuntimeError(f"ffmpeg 파이프 끊김: {e}\n{stderr[:1000]}") from e
    finally:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
