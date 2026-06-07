#!/usr/bin/env python3
"""오디오/비디오 파일을 SRT 자막으로 변환합니다."""
import argparse
import sys
from pathlib import Path

from faster_whisper import WhisperModel


def format_timestamp(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def transcribe(
    input_path: Path,
    output_path: Path,
    model_size: str,
    language: str | None,
    device: str,
    compute_type: str,
    vad: bool = True,
) -> None:
    print(f"[1/3] 모델 로드 중: {model_size} ({device}, {compute_type})", file=sys.stderr)
    model = WhisperModel(model_size, device=device, compute_type=compute_type)

    print(f"[2/3] 전사 시작: {input_path.name} (VAD={'on' if vad else 'off'})", file=sys.stderr)
    segments, info = model.transcribe(
        str(input_path),
        language=language,
        vad_filter=vad,
        beam_size=5,
        condition_on_previous_text=False,
        hallucination_silence_threshold=2.0,
        word_timestamps=True,
    )
    print(f"  감지된 언어: {info.language} (확률 {info.language_probability:.2f})", file=sys.stderr)
    print(f"  길이: {info.duration:.1f}s", file=sys.stderr)

    print(f"[3/3] SRT 저장: {output_path}", file=sys.stderr)
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    try:
        # 표준 SRT: UTF-8 (no BOM) + LF
        with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
            for i, seg in enumerate(segments, start=1):
                words = getattr(seg, "words", None)
                seg_start = words[0].start if words else seg.start
                seg_end = words[-1].end if words else seg.end
                start = format_timestamp(seg_start)
                end = format_timestamp(seg_end)
                text = seg.text.strip()
                f.write(f"{i}\n{start} --> {end}\n{text}\n\n")
                print(f"  [{start} --> {end}] {text}", file=sys.stderr)
        import os as _os
        _os.replace(tmp_path, output_path)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    print("완료.", file=sys.stderr)


def main() -> int:
    p = argparse.ArgumentParser(description="오디오/비디오 → SRT 자막 추출 (faster-whisper)")
    p.add_argument("input", type=Path, help="입력 오디오/비디오 파일")
    p.add_argument("-o", "--output", type=Path, help="출력 SRT 파일 (기본: 입력파일명.srt)")
    p.add_argument(
        "-m", "--model",
        default="large-v3",
        choices=["tiny", "base", "small", "medium", "large-v2", "large-v3", "turbo"],
        help="모델 크기 (기본: large-v3)",
    )
    p.add_argument("-l", "--language", default=None, help="언어 코드 (예: ko, en). 생략 시 자동 감지")
    p.add_argument("--device", default="cpu", choices=["cpu", "cuda", "auto"], help="연산 장치 (기본: cpu)")
    p.add_argument(
        "--compute-type",
        default="int8",
        choices=["int8", "int8_float16", "float16", "float32"],
        help="연산 정밀도 (기본: int8 = CPU 빠름)",
    )
    p.add_argument("--no-vad", action="store_true", help="음성 필터 끄기 (노래/음악/나레이션에 사용)")
    args = p.parse_args()

    if not args.input.exists():
        print(f"오류: 파일이 없습니다 - {args.input}", file=sys.stderr)
        return 1

    output = args.output or args.input.with_suffix(".srt")
    transcribe(
        args.input, output, args.model, args.language,
        args.device, args.compute_type, vad=not args.no_vad,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
