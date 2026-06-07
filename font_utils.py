"""폰트 폴더 스캔 + 한글 가족명/굵기 추출.

fontTools로 폰트 메타데이터의 `name` 테이블을 읽어 한글 가족명을 우선 사용.
한글 이름이 없는 폰트는 영어 이름으로 폴백, 그것도 없으면 파일 stem.
같은 가족명을 가진 폰트들을 그룹화해서 가족 → [(weight_label, path), ...]로 반환.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# Windows 플랫폼 + Korean lang ID
_PLAT_WIN = 3
_LANG_KO_WIN = 0x412
_LANG_EN_WIN = 0x409
# Mac 플랫폼 + Korean
_PLAT_MAC = 1
_LANG_KO_MAC = 23
_LANG_EN_MAC = 0


@dataclass
class FontVariant:
    weight_ko: str    # 한글 굵기명 (예: "Regular", "Bold" 또는 "4 Regular")
    weight_en: str
    path: Path


@dataclass
class FontFamily:
    family_ko: str       # 한글 가족명 (예: "페이퍼로지")
    family_en: str       # 영어 가족명 (예: "Paperlogy")
    variants: list[FontVariant] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        """드롭다운에 보여줄 한글 우선 이름. 한글 없으면 영어."""
        if self.family_ko and self.family_ko != self.family_en:
            return f"{self.family_ko} ({self.family_en})"
        return self.family_en or self.family_ko


def _read_name_record(records, name_id: int, korean: bool) -> str | None:
    """주어진 nameID에 대해 한글/영어 레코드 본문을 추출."""
    if korean:
        platforms = ((_PLAT_WIN, _LANG_KO_WIN), (_PLAT_MAC, _LANG_KO_MAC))
    else:
        platforms = ((_PLAT_WIN, _LANG_EN_WIN), (_PLAT_MAC, _LANG_EN_MAC))
    for plat, lang in platforms:
        for r in records:
            if r.nameID != name_id or r.platformID != plat or r.langID != lang:
                continue
            try:
                return r.toUnicode().strip()
            except Exception:
                continue
    return None


def _extract_font_meta(path: Path) -> tuple[str, str, str, str]:
    """폰트 파일에서 (family_ko, family_en, weight_ko, weight_en) 추출.

    family는 nameID 16(Preferred Family) 우선, 없으면 nameID 1.
    weight는 nameID 17(Preferred Subfamily) 우선, 없으면 nameID 2.
    """
    try:
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError:
        return path.stem, path.stem, "Regular", "Regular"

    try:
        f = TTFont(str(path), lazy=True)
        recs = f["name"].names
        family_en = (_read_name_record(recs, 16, korean=False)
                     or _read_name_record(recs, 1, korean=False)
                     or path.stem)
        family_ko = (_read_name_record(recs, 16, korean=True)
                     or _read_name_record(recs, 1, korean=True)
                     or "")
        weight_en = (_read_name_record(recs, 17, korean=False)
                     or _read_name_record(recs, 2, korean=False)
                     or "Regular")
        weight_ko = (_read_name_record(recs, 17, korean=True)
                     or _read_name_record(recs, 2, korean=True)
                     or weight_en)
        f.close()
    except (OSError, TTLibError, Exception):  # type: ignore[misc]
        return path.stem, path.stem, "Regular", "Regular"
    return family_ko, family_en, weight_ko, weight_en


def _suffix_split(stem: str) -> tuple[str, str] | None:
    """파일명 stem에서 weight suffix 단일 글자(B, M, L, R, T, K, H, E) 분리 휴리스틱.

    "GodoB" → ("Godo", "Bold"), "GodoM" → ("Godo", "Medium") 같은 경우 처리.
    """
    SUFFIX_MAP = {
        "B": "Bold", "M": "Medium", "L": "Light", "R": "Regular",
        "T": "Thin", "K": "Black", "H": "Heavy", "E": "ExtraBold",
    }
    if len(stem) >= 3 and stem[-1] in SUFFIX_MAP and not stem[-2].isupper():
        return stem[:-1], SUFFIX_MAP[stem[-1]]
    return None


def scan_font_families(font_dir: Path, exts: Iterable[str] = (".ttf", ".otf", ".ttc")
                        ) -> list[FontFamily]:
    """font_dir 안 폰트들을 가족 단위로 그룹화.

    metadata 추출 → 같은 family_en 끼리 묶음. metadata에 가족명이 없거나
    nameID 1만 있고 weight 토큰이 포함된 경우 (예: "Godo B") → 휴리스틱으로 분리.
    """
    if not font_dir.exists():
        return []

    raw: list[tuple[Path, str, str, str, str]] = []
    for p in sorted(font_dir.iterdir(), key=lambda x: x.name.lower()):
        if p.suffix.lower() not in exts:
            continue
        family_ko, family_en, weight_ko, weight_en = _extract_font_meta(p)
        raw.append((p, family_ko, family_en, weight_ko, weight_en))

    # 1차 그룹화: family_en 기준 (한글이 있을 때만 추가 정보로 사용)
    families: dict[str, FontFamily] = {}
    for path, fam_ko, fam_en, w_ko, w_en in raw:
        # family_en이 "Godo B" 같이 weight를 포함한 경우, 마지막 단어가 짧고(<=12)
        # 알려진 weight 토큰이면 family에서 떼어내고 weight로 사용.
        normalized_fam_en, normalized_fam_ko = fam_en, fam_ko
        WEIGHT_TOKENS = {
            "Thin", "ExtraLight", "UltraLight", "Light", "Regular", "Normal",
            "Medium", "SemiBold", "DemiBold", "Bold", "ExtraBold", "UltraBold",
            "Heavy", "Black", "HairLine",
        }
        # 단일 글자 weight 약어: GodoB, "Hakgyoansim Poster B" 같은 케이스
        SHORT_WEIGHTS = {
            "B": "Bold", "M": "Medium", "L": "Light", "R": "Regular",
            "T": "Thin", "K": "Black", "H": "Heavy", "E": "ExtraBold",
        }

        def _split_weight_from_family(name: str) -> tuple[str, str | None]:
            """name 끝의 weight 토큰을 분리. 끝 weight를 못 찾으면 (name, None)."""
            if not name:
                return name, None
            tokens = name.split()
            if not tokens:
                return name, None
            last = tokens[-1]
            if last in WEIGHT_TOKENS and len(tokens) > 1:
                return " ".join(tokens[:-1]), last
            if last in SHORT_WEIGHTS and len(tokens) > 1:
                return " ".join(tokens[:-1]), SHORT_WEIGHTS[last]
            return name, None

        normalized_fam_en, en_weight = _split_weight_from_family(fam_en)
        if en_weight and w_en == "Regular":
            w_en = en_weight
            w_ko = en_weight
        if fam_ko:
            ko_split_name, _ko_weight = _split_weight_from_family(fam_ko)
            normalized_fam_ko = ko_split_name

        # 파일명 휴리스틱 추가 분리 (메타가 weight를 안 드러낼 때, 예: GodoB)
        # family_en이 그대로 stem이면 한 번 더 분리 시도
        if normalized_fam_en == path.stem:
            split = _suffix_split(path.stem)
            if split:
                normalized_fam_en, w_eng = split
                if w_en == "Regular":
                    w_en = w_eng
                    w_ko = w_eng

        key = normalized_fam_en
        if key not in families:
            families[key] = FontFamily(
                family_ko=normalized_fam_ko, family_en=normalized_fam_en,
            )
        elif normalized_fam_ko and not families[key].family_ko:
            families[key].family_ko = normalized_fam_ko
        families[key].variants.append(FontVariant(
            weight_ko=w_ko, weight_en=w_en, path=path,
        ))

    # 각 가족의 variant를 weight 무게 순으로 정렬
    weight_order = {
        "HairLine": 0, "Thin": 1, "ExtraLight": 2, "UltraLight": 2, "Light": 3,
        "Regular": 4, "Normal": 4, "Medium": 5, "SemiBold": 6, "DemiBold": 6,
        "Bold": 7, "ExtraBold": 8, "UltraBold": 8, "Heavy": 9, "Black": 10,
    }

    def variant_sort_key(v: FontVariant):
        # 영어 weight 안에 숫자가 있으면(예: "4 Regular") 그 숫자도 보조 키로 사용
        en = v.weight_en
        num = 0
        for token in en.split():
            if token.isdigit():
                num = int(token)
                break
        last = en.split()[-1] if en else "Regular"
        return (num, weight_order.get(last, 99))

    result = []
    for fam in families.values():
        fam.variants.sort(key=variant_sort_key)
        result.append(fam)
    # 가족명도 한글/영어 알파벳순 정렬
    result.sort(key=lambda f: (f.family_ko or f.family_en).lower())
    return result
