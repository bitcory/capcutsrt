"""CapCut 드래프트 프로젝트 빌더.

SRT 자막 + 이미지 N개 + 오디오 1개 → CapCut(macOS 4.x) 호환 프로젝트 폴더 한 벌.

사용 방법:
    proj_dir = build_project(srt_path, image_paths, audio_path,
                             output_dir, project_name="my_project")
    # → output_dir/my_project/ 폴더 생성됨
    # 사용자가 이 폴더를 ~/Movies/CapCut/User Data/Projects/com.lveditor.draft/ 안에 옮기고
    # CapCut을 켜면 프로젝트 목록에 보임.

작동 원리:
- 사용자 머신에 이미 존재하는 정상 프로젝트 한 개를 자동 탐색해서 템플릿으로 사용.
- 폰트 경로/렌더 메타 등 사용자 환경 의존 값을 그대로 가져와서 호환성 100% 보장.
- 트랙(video=이미지 / text=자막 / audio=오디오)과 머터리얼만 새로 빌드해서 교체.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

# CapCut JSON의 시간 단위는 마이크로초. 1초 = 1_000_000.
US = 1_000_000

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv"}


def _video_info(path: Path) -> dict:
    """비디오 파일에서 width/height/duration_us를 추출 (PyAV 사용)."""
    import av

    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError(f"비디오 스트림이 없습니다: {path}")
        s = container.streams.video[0]
        if s.duration is not None and s.time_base is not None:
            dur_s = float(s.duration * s.time_base)
        elif container.duration:
            dur_s = container.duration / 1_000_000  # av.time_base = 1e6
        else:
            raise ValueError(f"비디오 길이를 알 수 없습니다: {path}")
        return {
            "width": int(s.codec_context.width),
            "height": int(s.codec_context.height),
            "duration_us": int(dur_s * US),
        }


def _default_capcut_dir() -> Path:
    """플랫폼별 CapCut 드래프트 디렉터리.

    - macOS: ~/Movies/CapCut/User Data/Projects/com.lveditor.draft
    - Windows: %LOCALAPPDATA%/CapCut/User Data/Projects/com.lveditor.draft
    - Linux: 미지원 (macOS 경로로 폴백)
    """
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local) / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
        return Path.home() / "AppData" / "Local" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
    return Path.home() / "Movies" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"


CAPCUT_DRAFT_DIR = _default_capcut_dir()

# CapCut 메인 JSON 파일명 — Windows 신버전은 draft_content.json, macOS/구버전은 draft_info.json.
# 둘 다 지원 (어느 쪽이 존재하든 사용, 출력도 같은 이름으로).
INFO_FILENAMES = ("draft_content.json", "draft_info.json")


def _find_info_file(proj_dir: Path) -> Path | None:
    for name in INFO_FILENAMES:
        p = proj_dir / name
        if p.exists():
            return p
    return None


@dataclass
class SrtSegment:
    start_us: int
    end_us: int
    text: str

    @property
    def duration_us(self) -> int:
        return self.end_us - self.start_us


# ---------------- 유틸 ----------------

def _new_uuid() -> str:
    return str(uuid.uuid4()).upper()


def _now_seconds() -> int:
    return int(time.time())


def _now_microseconds() -> int:
    return int(time.time() * US)


def _parse_timestamp(ts: str) -> int:
    h, m, rest = ts.split(":")
    s, ms = rest.split(",")
    return ((int(h) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)) * 1000


def parse_srt_text(text: str, *, debug: list[str] | None = None) -> list[SrtSegment]:
    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    segs: list[SrtSegment] = []
    for i, block in enumerate(blocks, 1):
        lines = block.split("\n")
        if len(lines) < 3:
            if debug is not None:
                preview = lines[0][:40] if lines else "(빈 블록)"
                debug.append(f"블록 #{i} 스킵: 줄 수 부족({len(lines)}줄) — {preview!r}")
            continue
        try:
            start_str, end_str = [s.strip() for s in lines[1].split("-->")]
            start_us = _parse_timestamp(start_str)
            end_us = _parse_timestamp(end_str)
        except (ValueError, IndexError):
            if debug is not None:
                debug.append(f"블록 #{i} 스킵: 시간 파싱 실패 — {lines[1]!r}")
            continue
        text_content = "\n".join(lines[2:]).strip()
        if not text_content:
            if debug is not None:
                debug.append(f"블록 #{i} 스킵: 본문 비어있음 ({lines[1]})")
            continue
        segs.append(SrtSegment(start_us, end_us, text_content))
    return segs


def parse_srt(path: Path) -> list[SrtSegment]:
    return parse_srt_text(path.read_text(encoding="utf-8-sig"))


def find_template_project() -> Path:
    """사용자 머신의 가장 최근 정상 프로젝트(text 머터리얼이 있는 것)를 템플릿으로 사용.

    오디오는 우리가 새로 만들어 넣으므로 텍스트 머터리얼만 있으면 충분함.
    """
    if not CAPCUT_DRAFT_DIR.exists():
        raise FileNotFoundError(
            f"CapCut 프로젝트 폴더를 찾을 수 없습니다:\n{CAPCUT_DRAFT_DIR}\n"
            "CapCut을 한 번 실행한 적 있나요?"
        )
    candidates: list[tuple[float, Path]] = []
    for proj in CAPCUT_DRAFT_DIR.iterdir():
        if not proj.is_dir():
            continue
        info = _find_info_file(proj)
        meta = proj / "draft_meta_info.json"
        if info is None or not meta.exists():
            continue
        try:
            with info.open(encoding="utf-8") as f:
                d = json.load(f)
            mats = d.get("materials", {})
            if mats.get("texts"):
                candidates.append((proj.stat().st_mtime, proj))
        except (OSError, json.JSONDecodeError):
            continue
    if not candidates:
        raise FileNotFoundError(
            "CapCut 프로젝트 폴더에서 템플릿으로 쓸 프로젝트를 찾지 못했습니다.\n"
            "CapCut에서 자막(텍스트)이 들어간 프로젝트를 하나 만들고 다시 시도해주세요."
        )
    candidates.sort(reverse=True)
    return candidates[0][1]


# ---------------- 머터리얼 빌더 ----------------

def _make_text_material(template: dict, text: str) -> dict:
    """템플릿 텍스트 머터리얼을 복제하고 content/id/폰트경로를 교체.

    폰트 경로 비우기:
    템플릿의 font_path는 macOS AppTranslocation 임시 경로(/private/var/folders/.../d/CapCut.app/...)인데,
    이 경로는 CapCut을 다시 켤 때마다 바뀌어서 다른 시점엔 무효. 폰트를 못 찾으면 자막이 렌더 안 됨.
    빈 문자열로 두면 CapCut이 디폴트 시스템 폰트로 표시.
    """
    m = copy.deepcopy(template)
    m["id"] = _new_uuid()
    try:
        content = json.loads(m.get("content", "{}"))
    except json.JSONDecodeError:
        content = {"styles": [{"range": [0, 0]}], "text": ""}
    content["text"] = text
    if content.get("styles"):
        content["styles"][0]["range"] = [0, len(text)]
        if "font" in content["styles"][0]:
            content["styles"][0]["font"]["path"] = ""
            content["styles"][0]["font"]["id"] = ""
    m["content"] = json.dumps(content, ensure_ascii=False)
    m["font_path"] = ""
    m["font_id"] = ""
    m["font_resource_id"] = ""
    m["recognize_task_id"] = ""
    m["multi_language_current"] = "none"
    return m


def _make_image_video_material(image_path: Path, duration_us: int) -> dict:
    """이미지(jpg/png)를 video 머터리얼로 등록 (type='photo')."""
    width, height = Image.open(image_path).size
    return {
        "aigc_history_id": "",
        "aigc_item_id": "",
        "aigc_type": "none",
        "audio_fade": None,
        "cartoon_path": "",
        "category_id": "",
        "category_name": "local",
        "check_flag": 63487,
        "crop": {
            "lower_left_x": 0.0, "lower_left_y": 1.0,
            "lower_right_x": 1.0, "lower_right_y": 1.0,
            "upper_left_x": 0.0, "upper_left_y": 0.0,
            "upper_right_x": 1.0, "upper_right_y": 0.0,
        },
        "crop_ratio": "free",
        "crop_scale": 1.0,
        "duration": max(duration_us, 5 * US),
        "extra_type_option": 0,
        "formula_id": "",
        "freeze": None,
        "has_audio": False,
        "height": height,
        "id": _new_uuid(),
        "intensifies_audio_path": "",
        "intensifies_path": "",
        "is_ai_generate_content": False,
        "is_copyright": False,
        "is_text_edit_overdub": False,
        "is_unified_beauty_mode": False,
        "local_id": "",
        "local_material_id": str(uuid.uuid4()),
        "material_id": "",
        "material_name": image_path.name,
        "material_url": "",
        "matting": {
            "flag": 0, "has_use_quick_brush": False, "has_use_quick_eraser": False,
            "interactiveTime": [], "path": "", "strokes": [],
        },
        "media_path": "",
        "object_locked": None,
        "origin_material_id": "",
        "path": str(image_path.resolve()),
        "picture_from": "none",
        "picture_set_category_id": "",
        "picture_set_category_name": "",
        "request_id": "",
        "reverse_intensifies_path": "",
        "reverse_path": "",
        "smart_motion": None,
        "source": 0,
        "source_platform": 0,
        "stable": {
            "matrix_path": "", "stable_level": 0,
            "time_range": {"duration": 0, "start": 0},
        },
        "team_id": "",
        "type": "photo",
        "video_algorithm": {
            "algorithms": [], "complement_frame_config": None, "deflicker": None,
            "gameplay_configs": [], "motion_blur_config": None, "noise_reduction": None,
            "path": "", "quality_enhance": None, "time_range": None,
        },
        "width": width,
    }


def _make_video_clip_material(video_path: Path) -> dict:
    """비디오 파일을 video 머터리얼로 등록 (type='video').

    duration은 비디오 자체 길이. 자막에 맞춘 잘라쓰기는 segment의 source_timerange로 처리.
    """
    info = _video_info(video_path)
    return {
        "aigc_history_id": "",
        "aigc_item_id": "",
        "aigc_type": "none",
        "audio_fade": None,
        "cartoon_path": "",
        "category_id": "",
        "category_name": "local",
        "check_flag": 63487,
        "crop": {
            "lower_left_x": 0.0, "lower_left_y": 1.0,
            "lower_right_x": 1.0, "lower_right_y": 1.0,
            "upper_left_x": 0.0, "upper_left_y": 0.0,
            "upper_right_x": 1.0, "upper_right_y": 0.0,
        },
        "crop_ratio": "free",
        "crop_scale": 1.0,
        "duration": info["duration_us"],
        "extra_type_option": 0,
        "formula_id": "",
        "freeze": None,
        "has_audio": True,
        "height": info["height"],
        "id": _new_uuid(),
        "intensifies_audio_path": "",
        "intensifies_path": "",
        "is_ai_generate_content": False,
        "is_copyright": False,
        "is_text_edit_overdub": False,
        "is_unified_beauty_mode": False,
        "local_id": "",
        "local_material_id": str(uuid.uuid4()),
        "material_id": "",
        "material_name": video_path.name,
        "material_url": "",
        "matting": {
            "flag": 0, "has_use_quick_brush": False, "has_use_quick_eraser": False,
            "interactiveTime": [], "path": "", "strokes": [],
        },
        "media_path": "",
        "object_locked": None,
        "origin_material_id": "",
        "path": str(video_path.resolve()),
        "picture_from": "none",
        "picture_set_category_id": "",
        "picture_set_category_name": "",
        "request_id": "",
        "reverse_intensifies_path": "",
        "reverse_path": "",
        "smart_motion": None,
        "source": 0,
        "source_platform": 0,
        "stable": {
            "matrix_path": "", "stable_level": 0,
            "time_range": {"duration": 0, "start": 0},
        },
        "team_id": "",
        "type": "video",
        "video_algorithm": {
            "algorithms": [], "complement_frame_config": None, "deflicker": None,
            "gameplay_configs": [], "motion_blur_config": None, "noise_reduction": None,
            "path": "", "quality_enhance": None, "time_range": None,
        },
        "width": info["width"],
    }


def _make_audio_material(audio_path: Path, duration_us: int) -> dict:
    return {
        "aigc_history_id": "",
        "aigc_item_id": "",
        "app_id": 0,
        "category_id": "",
        "category_name": "local",
        "check_flag": 1,
        "copyright_limit_type": "none",
        "duration": duration_us,
        "effect_id": "",
        "formula_id": "",
        "id": _new_uuid(),
        "intensifies_path": "",
        "is_ai_clone_tone": False,
        "is_text_edit_overdub": False,
        "is_ugc": False,
        "local_material_id": str(uuid.uuid4()),
        "music_id": str(uuid.uuid4()),
        "name": audio_path.name,
        "path": str(audio_path.resolve()),
        "query": "",
        "request_id": "",
        "resource_id": "",
        "search_id": "",
        "source_from": "",
        "source_platform": 0,
        "team_id": "",
        "text_id": "",
        "tone_category_id": "",
        "tone_category_name": "",
        "tone_effect_id": "",
        "tone_effect_name": "",
        "tone_platform": "",
        "tone_second_category_id": "",
        "tone_second_category_name": "",
        "tone_speaker": "",
        "tone_type": "",
        "type": "extract_music",
        "video_id": "",
        "wave_points": [],
    }


def _make_speed(speed: float = 1.0) -> dict:
    return {"curve_speed": None, "id": _new_uuid(), "mode": 0, "speed": speed, "type": "speed"}


def _make_sound_channel_mapping() -> dict:
    return {"audio_channel_mapping": 0, "id": _new_uuid(), "is_config_open": False, "type": ""}


def _make_vocal_separation() -> dict:
    return {
        "choice": 0, "id": _new_uuid(), "production_path": "",
        "removed_sounds": [], "time_range": None, "type": "vocal_separation",
    }


def _make_beats() -> dict:
    return {
        "ai_beats": {
            "beat_speed_infos": [], "beats_path": "", "beats_url": "",
            "melody_path": "", "melody_percents": [0.0], "melody_url": "",
        },
        "enable_ai_beats": False,
        "gear": 404, "gear_count": 0, "id": _new_uuid(), "mode": 404,
        "type": "beats", "user_beats": [], "user_delete_ai_beats": None,
    }


def _make_canvas() -> dict:
    return {
        "album_image": "", "blur": 0.0, "color": "", "id": _new_uuid(),
        "image": "", "image_id": "", "image_name": "",
        "source_platform": 0, "team_id": "", "type": "canvas_color",
    }


def _make_text_animation_ref() -> dict:
    return {
        "animations": [], "id": _new_uuid(),
        "multi_language_current": "none", "type": "sticker_animation",
    }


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


def _empty_track(track_type: str) -> dict:
    return {
        "attribute": 0, "flag": 0, "id": _new_uuid(),
        "is_default_name": True, "name": "",
        "segments": [], "type": track_type,
    }


# ---------------- 세그먼트 빌더 ----------------

def _text_segment(material_id: str, target_start: int, target_duration: int,
                  extra_refs: list[str]) -> dict:
    return {
        "caption_info": None,
        "cartoon": False,
        "clip": {
            "alpha": 1.0,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": -0.8},
        },
        "common_keyframes": [],
        "enable_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_lut": False,
        "enable_smart_color_adjust": False,
        "extra_material_refs": extra_refs,
        "group_id": "",
        "hdr_settings": None,
        "id": _new_uuid(),
        "intensifies_audio": False,
        "is_placeholder": False,
        "is_tone_modify": False,
        "keyframe_refs": [],
        "last_nonzero_volume": 1.0,
        "material_id": material_id,
        "render_index": 14000,
        "responsive_layout": {
            "enable": False, "horizontal_pos_layout": 0, "size_layout": 0,
            "target_follow": "", "vertical_pos_layout": 0,
        },
        "reverse": False,
        "source_timerange": None,
        "speed": 1.0,
        "target_timerange": {"duration": target_duration, "start": target_start},
        "template_id": "",
        "template_scene": "default",
        "track_attribute": 0,
        "track_render_index": 1,
        "uniform_scale": {"on": True, "value": 1.0},
        "visible": True,
        "volume": 1.0,
    }


def _video_segment(material_id: str, target_start: int, target_duration: int,
                   extra_refs: list[str], source_duration: int | None = None,
                   volume: float = 0.0, speed: float = 1.0,
                   common_keyframes: list[dict] | None = None,
                   uniform_scale_on: bool = True) -> dict:
    # source_duration이 명시되지 않으면 target과 동일 (이미지에 적합).
    # 비디오의 경우 비디오 자체 길이를 넘지 않도록 호출자가 지정.
    src_dur = target_duration if source_duration is None else source_duration
    return {
        "caption_info": None,
        "cartoon": False,
        "clip": {
            "alpha": 1.0,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": 0.0},
        },
        "common_keyframes": common_keyframes or [],
        "enable_adjust": True,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_lut": True,
        "enable_smart_color_adjust": False,
        "extra_material_refs": extra_refs,
        "group_id": "",
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
        "id": _new_uuid(),
        "intensifies_audio": False,
        "is_placeholder": False,
        "is_tone_modify": False,
        "keyframe_refs": [],
        "last_nonzero_volume": 1.0,
        "material_id": material_id,
        "render_index": 0,
        "responsive_layout": {
            "enable": False, "horizontal_pos_layout": 0, "size_layout": 0,
            "target_follow": "", "vertical_pos_layout": 0,
        },
        "reverse": False,
        "source_timerange": {"duration": src_dur, "start": 0},
        "speed": speed,
        "target_timerange": {"duration": target_duration, "start": target_start},
        "template_id": "",
        "template_scene": "default",
        "track_attribute": 1,
        "track_render_index": 0,
        "uniform_scale": {"on": uniform_scale_on, "value": 1.0},
        "visible": True,
        "volume": volume,
    }


def _audio_segment(material_id: str, duration_us: int, extra_refs: list[str]) -> dict:
    return {
        "caption_info": None,
        "cartoon": False,
        "clip": None,
        "common_keyframes": [],
        "enable_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_lut": False,
        "enable_smart_color_adjust": False,
        "extra_material_refs": extra_refs,
        "group_id": "",
        "hdr_settings": None,
        "id": _new_uuid(),
        "intensifies_audio": False,
        "is_placeholder": False,
        "is_tone_modify": False,
        "keyframe_refs": [],
        "last_nonzero_volume": 1.0,
        "material_id": material_id,
        "render_index": 0,
        "responsive_layout": {
            "enable": False, "horizontal_pos_layout": 0, "size_layout": 0,
            "target_follow": "", "vertical_pos_layout": 0,
        },
        "reverse": False,
        "source_timerange": {"duration": duration_us, "start": 0},
        "speed": 1.0,
        "target_timerange": {"duration": duration_us, "start": 0},
        "template_id": "",
        "template_scene": "default",
        "track_attribute": 0,
        "track_render_index": 0,
        "uniform_scale": None,
        "visible": True,
        "volume": 1.0,
    }


# ---------------- 메인 빌더 ----------------

def build_project(
    srt_path: Path,
    image_paths: list[Path],
    audio_path: Path,
    output_dir: Path,
    project_name: str,
    clip_effect: str = "none",
) -> Path:
    """프로젝트 폴더 한 벌을 생성하고 그 경로를 반환.

    Args:
        clip_effect: 클립별 키프레임 효과 (CLIP_EFFECTS 중 하나).
                     "none" / "zoom_in" / "zoom_out" / "random_zoom" /
                     "fade_in" / "fade_out" / "fade_in_out" /
                     "zoom_in_fade" / "zoom_out_fade".

    Raises:
        ValueError: 자막/이미지 개수 불일치, 빈 자막 등 입력 오류
        FileNotFoundError: 템플릿 프로젝트가 없음
    """
    # CapCut import 호환성: 폴더명에 공백 들어가면 인식 실패
    project_name = project_name.replace(" ", "_")
    if clip_effect not in CLIP_EFFECTS:
        raise ValueError(f"알 수 없는 효과: {clip_effect}. 가능: {CLIP_EFFECTS}")

    segments = parse_srt(srt_path)
    if not segments:
        raise ValueError(f"SRT 파일에서 자막을 찾을 수 없습니다: {srt_path}")
    if len(segments) != len(image_paths):
        raise ValueError(
            f"자막 개수({len(segments)})와 미디어 개수({len(image_paths)})가 다릅니다. "
            "1:1 매칭이 필요합니다."
        )

    # 미디어를 프로젝트 폴더 안 Resources/local/ 로 복사해 절대경로 의존을 끊는다.
    # CapCut.app은 macOS 샌드박스라 임의 경로(예: ~/develop/...)에 접근 거부되므로,
    # ~/Movies/CapCut/... 안으로 옮겨야 권한 문제 없이 import된다.
    output_dir = Path(output_dir).resolve()
    proj_dir = output_dir / project_name
    media_dir = proj_dir / "Resources" / "local"
    media_dir.mkdir(parents=True, exist_ok=True)

    def _import_media(src: Path) -> Path:
        src = Path(src)
        dst = media_dir / src.name
        try:
            if dst.exists() and dst.resolve() == src.resolve():
                return dst
        except OSError:
            pass
        shutil.copy2(src, dst)
        # CapCut(macOS) 샌드박스가 quarantine xattr 붙은 파일 액세스 거부 → 제거.
        # xattr는 macOS 전용 명령이라 Windows/Linux에서는 호출하지 않는다.
        # (없는 데서 호출하면 FileNotFoundError가 나고 check=False로도 못 막아 빌드가 중단됨)
        if sys.platform == "darwin":
            import subprocess
            subprocess.run(["xattr", "-c", str(dst)], check=False, capture_output=True)
        return dst

    audio_path = _import_media(audio_path)
    image_paths = [_import_media(p) for p in image_paths]
    srt_path = _import_media(srt_path)

    template_proj = find_template_project()
    template_info = _find_info_file(template_proj)
    if template_info is None:
        raise RuntimeError(f"템플릿 프로젝트({template_proj.name})에 메인 JSON 파일이 없습니다.")
    info_filename = template_info.name  # CapCut 버전에 맞춰 출력도 같은 이름 사용
    with template_info.open(encoding="utf-8") as f:
        draft = json.load(f)

    # 첫 미디어(이미지/영상)로 캔버스 비율 자동 설정
    first = image_paths[0]
    if first.suffix.lower() in VIDEO_EXTS:
        vinfo = _video_info(first)
        first_w, first_h = vinfo["width"], vinfo["height"]
    else:
        first_w, first_h = Image.open(first).size
    draft["canvas_config"] = {
        "background": None, "height": first_h, "ratio": "original", "width": first_w,
    }

    if not draft["materials"]["texts"]:
        raise RuntimeError(
            f"템플릿 프로젝트({template_proj.name})에 텍스트 머터리얼이 없습니다."
        )
    text_template = draft["materials"]["texts"][0]

    # 머터리얼/트랙 초기화
    for cat in [
        "texts", "videos", "audios", "speeds", "sound_channel_mappings",
        "vocal_separations", "beats", "canvases", "material_animations",
    ]:
        draft["materials"][cat] = []

    video_track = _empty_track("video")
    text_track = _empty_track("text")
    audio_track = _empty_track("audio")

    # 오디오는 마지막 자막 끝까지 통째로 깔리는 길이 가정.
    # 오디오 실제 길이가 더 짧으면 CapCut이 알아서 cut 처리.
    audio_duration_us = max(seg.end_us for seg in segments)

    # 이미지 트랙 timing: 첫 이미지는 0초부터, 각 이미지는 다음 자막 시작 직전까지 유지.
    # 이렇게 하면 인트로 간주 + 자막 사이 중간 간주 동안 직전 이미지가 화면을 채워
    # 빈 화면(검은색) 없이 연속 재생됨. 자막은 보컬 시각 그대로 (별도 트랙).
    n = len(segments)
    img_starts = [0]
    for i in range(1, n):
        img_starts.append(segments[i].start_us)
    img_durations = []
    for i in range(n):
        if i < n - 1:
            img_durations.append(img_starts[i + 1] - img_starts[i])
        else:
            img_durations.append(max(audio_duration_us - img_starts[i], segments[i].duration_us))

    for i, (seg, img_path) in enumerate(zip(segments, image_paths)):
        # === text 트랙 (자막은 보컬 시각 그대로) ===
        text_anim = _make_text_animation_ref()
        draft["materials"]["material_animations"].append(text_anim)
        text_mat = _make_text_material(text_template, seg.text)
        draft["materials"]["texts"].append(text_mat)
        text_track["segments"].append(_text_segment(
            material_id=text_mat["id"],
            target_start=seg.start_us,
            target_duration=seg.duration_us,
            extra_refs=[text_anim["id"]],
        ))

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
            volume=0.0,  # 영상 자체 오디오 음소거 (배경 음원이 별도 트랙에 있음)
            speed=clip_speed,
            common_keyframes=kfs,
            uniform_scale_on=not disable_uniform,
        ))

    # === audio 트랙 — extra_refs 순서: speed, beats, scm, vs ===
    a_speed = _make_speed()
    a_beats = _make_beats()
    a_scm = _make_sound_channel_mapping()
    a_vs = _make_vocal_separation()
    draft["materials"]["speeds"].append(a_speed)
    draft["materials"]["beats"].append(a_beats)
    draft["materials"]["sound_channel_mappings"].append(a_scm)
    draft["materials"]["vocal_separations"].append(a_vs)

    aud_mat = _make_audio_material(audio_path, audio_duration_us)
    draft["materials"]["audios"].append(aud_mat)
    audio_track["segments"].append(_audio_segment(
        material_id=aud_mat["id"],
        duration_us=audio_duration_us,
        extra_refs=[a_speed["id"], a_beats["id"], a_scm["id"], a_vs["id"]],
    ))

    draft["tracks"] = [video_track, text_track, audio_track]

    # 프로젝트 메타 갱신
    new_id = _new_uuid()
    draft["id"] = new_id
    draft["duration"] = audio_duration_us
    draft["create_time"] = _now_seconds()
    draft["update_time"] = _now_seconds()
    draft["name"] = project_name

    # 출력 폴더는 위에서 미리 생성됨 (미디어 복사를 위해)
    with (proj_dir / info_filename).open("w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, separators=(",", ":"))

    # draft_meta_info.json 빌드 (템플릿 메타 + 우리 데이터)
    with (template_proj / "draft_meta_info.json").open(encoding="utf-8") as f:
        meta = json.load(f)

    meta["draft_id"] = new_id
    meta["draft_name"] = project_name
    meta["draft_fold_path"] = str(proj_dir)
    meta["draft_root_path"] = str(proj_dir.parent)
    meta["draft_cover"] = "draft_cover.jpg"
    meta["tm_draft_create"] = _now_microseconds()
    meta["tm_draft_modified"] = _now_microseconds()
    meta["tm_duration"] = audio_duration_us
    meta["draft_timeline_materials_size_"] = audio_duration_us
    meta["draft_segment_extra_info"] = []
    meta["draft_materials_copied_info"] = []

    type0_value = [{
        "create_time": _now_seconds(),
        "duration": audio_duration_us,
        "extra_info": audio_path.name,
        "file_Path": str(audio_path.resolve()),
        "height": 0,
        "id": str(uuid.uuid4()),
        "import_time": _now_seconds(),
        "import_time_ms": _now_microseconds(),
        "item_source": 1,
        "md5": "",
        "metetype": "music",
        "roughcut_time_range": {"duration": audio_duration_us, "start": 0},
        "sub_time_range": {"duration": -1, "start": -1},
        "type": 0,
        "width": 0,
    }]
    for img in image_paths:
        if img.suffix.lower() in VIDEO_EXTS:
            vinfo = _video_info(img)
            w, h = vinfo["width"], vinfo["height"]
            metetype = "video"
            v_dur = vinfo["duration_us"]
        else:
            w, h = Image.open(img).size
            metetype = "photo"
            v_dur = 0
        type0_value.append({
            "create_time": _now_seconds(),
            "duration": v_dur,
            "extra_info": img.name,
            "file_Path": str(img.resolve()),
            "height": h,
            "id": str(uuid.uuid4()),
            "import_time": _now_seconds(),
            "import_time_ms": _now_microseconds(),
            "item_source": 1,
            "md5": "",
            "metetype": metetype,
            "roughcut_time_range": {"duration": v_dur, "start": 0},
            "sub_time_range": {"duration": -1, "start": -1},
            "type": 0,
            "width": w,
        })

    type2_value = [{
        "create_time": 0,
        "duration": 0,
        "extra_info": srt_path.name,
        "file_Path": str(srt_path.resolve()),
        "height": 0,
        "id": _new_uuid(),
        "import_time": _now_seconds(),
        "import_time_ms": -1,
        "item_source": 1,
        "md5": "",
        "metetype": "none",
        "roughcut_time_range": {"duration": -1, "start": -1},
        "sub_time_range": {"duration": -1, "start": -1},
        "type": 2,
        "width": 0,
    }]

    meta["draft_materials"] = [
        {"type": 0, "value": type0_value},
        {"type": 1, "value": []},
        {"type": 2, "value": type2_value},
        {"type": 3, "value": []},
        {"type": 6, "value": []},
        {"type": 7, "value": []},
        {"type": 8, "value": []},
    ]

    with (proj_dir / "draft_meta_info.json").open("w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))

    # 보조 파일 복사 (없어도 import 자체는 가능하지만 누락되면 일부 설정 잃음)
    for aux in [
        "draft.extra", "draft_settings", "draft_agency_config.json",
        "draft_biz_config.json", "draft_virtual_store.json", "key_value.json",
        "attachment_pc_common.json",
    ]:
        src = template_proj / aux
        if src.exists():
            shutil.copy2(src, proj_dir / aux)

    return proj_dir
