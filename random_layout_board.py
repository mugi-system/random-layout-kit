#!/usr/bin/env python3
"""ランダムコマ割り設計盤キット (random_layout_board.py)

render_generic_layouts.py の描画仕様と README.txt から 50 種 (T01〜T50) の
コマ割りメタ情報と機械的分類タグを抽出し、最低限の制約付きでランダムに
N ページ分を引いて（単一ジャンルモード、または --sequence によるブロック別の
モード並び指定での重み付き抽選に対応）、
設計盤 HTML・Grok 向け割り付け仕様 Markdown・抽選ログ JSON を出力する。

標準ライブラリのみで動作する。入力ファイルは読み取り専用であり改変しない。
"""

from __future__ import annotations

import argparse
import ast
import base64
import datetime
import html
import json
import os
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ==============================================================================
# 定数・注記テキスト
# ==============================================================================

AREA_RATIO_NOTE = (
    "最大コマ面積比は render_generic_layouts.py の描画仕様および README.txt に基づく概算値です"
    "（コマ間の余白 GAP を除いた比率、およびインセット・断ち切り・斜め等のカスタム描画型の概算を含みます）。"
)

ENERGY_NOTE = (
    "熱量（1〜5）は最大コマ面積比とコマ数から機械的に算出した目安であり、設計判断ではありません。"
)

MODE_WEIGHT_NOTE = (
    "各型の分類タグおよびジャンルモードごとの抽選重みは、README.txt の型名・用途と"
    " render_generic_layouts.py の描画仕様から機械的に付与した概算値であり、設計判断ではありません。"
)

PANEL_GUIDE_NOTE = (
    "各コマの形クラスおよび向く絵の指示文は、描画仕様から求めた縦横比（幅/高さ）・面積比・高さ比および"
    "インセット構造に基づく機械的な対応付けであり、話の設計判断は含めません。"
)

SEQUENCE_NOTE = (
    "モードの並び（--sequence）による緩急は、各ページが属するブロックのジャンルモード重み表を"
    "切り替えて抽選する方式です（全体の文法制約はブロック境界をまたいで適用されます）。"
)

# 仕様v2 注記・定数（抽選ロジックは変更せず、型メタと layout_spec.md 注釈のみ拡張）
PANEL_CAPACITY_MIN_AREA_2P = 0.25
PANEL_CAPACITY_AR_LO_2P = 0.50
PANEL_CAPACITY_AR_HI_2P = 3.00

PANEL_CAPACITY_RULE_DESC = (
    "細帯・インセット＝1人のみ（1人の寄り／パーツ／無音のみ）｜"
    "大ゴマ（面積比>=50%）＝2人可｜"
    "その他で面積比>=25%かつ0.50<=幅/高さ<=3.00＝2人可｜"
    "それ以外（面積比<25%の小ゴマ・極端に細長いコマ）＝1人のみ（1人の寄り／パーツ／無音のみ）"
)

PANEL_CAPACITY_NOTE = (
    "各コマの収容上限（1人のみ／2人可）は shape_class・面積比・縦横比（幅/高さ）から機械判定した注釈です。"
    "抽選自体は変えず、下書き（割り当て）段階で過密配置を弾くために使います。"
)

STAR_POSITION_NOTE = (
    "各ページの★（見せゴマ）位置はパネル外接矩形（bbox）から機械判定しています。"
    "同率最大の★が複数あるページは、読み順末尾（ページ終端／引き側）を「主★」、その他を「副★」として区別します。"
)

LARGE_PANEL_ROLE_CANDIDATES: tuple[str, ...] = (
    "挿入の瞬間",
    "動きの最中の全体像",
    "絶頂の瞬間",
    "絶頂直後の余韻",
)

LARGE_PANEL_ROLE_CANDIDATES_STR = "／".join(LARGE_PANEL_ROLE_CANDIDATES)

LARGE_PANEL_ROLE_NOTE = (
    "大ゴマの役割ラベル（4分類）はキット側では空欄＋候補提示（およびモード並びからの機械推定）までとし、"
    "最終決定は下書き側が行います。Eブロック最終ページの1つ前には山の直前候補として「見せないフラグ」を付記します。"
)

SPREAD_PAIR_NOTE = (
    "見開きペア（P02-P03、P04-P05…）の熱量並びは、奇数ページ＝溜め型／偶数ページ＝解放型の候補確認用注釈です。"
    "仕様v2では抽選制約には組み込まず、注釈のみ併記します。"
)

# シーケンス記号 <-> ジャンルモード対応
SYMBOL_TO_MODE: dict[str, str] = {
    "N": "nichijou",
    "E": "ero",
    "U": "uniform",
}
MODE_TO_SYMBOL: dict[str, str] = {v: k for k, v in SYMBOL_TO_MODE.items()}

# モードごとの可視化配色（カード記号・下部グラフ背景帯で共通）
MODE_VISUAL_STYLES: dict[str, dict[str, str]] = {
    "nichijou": {
        "symbol": "N",
        "short": "日常",
        "band_fill": "#e0f2fe",
        "band_opacity": "0.52",
        "header_fill": "#bae6fd",
        "header_stroke": "#38bdf8",
        "text": "#0369a1",
    },
    "ero": {
        "symbol": "E",
        "short": "エロ",
        "band_fill": "#fce7f3",
        "band_opacity": "0.58",
        "header_fill": "#fbcfe8",
        "header_stroke": "#f472b6",
        "text": "#9d174d",
    },
    "uniform": {
        "symbol": "U",
        "short": "均等",
        "band_fill": "#f1f5f9",
        "band_opacity": "0.78",
        "header_fill": "#e2e8f0",
        "header_stroke": "#94a3b8",
        "text": "#334155",
    },
}

# コマの形クラス → 向く絵の指示文（機械対応表・生成プロンプトへそのまま渡せる表現）
PANEL_SHAPE_GUIDES: dict[str, str] = {
    "縦長": "全身・立ち姿・高低差・落下・見上げ／見下ろしに向く",
    "横長": "二人の距離・移動の方向・視線の先・空間の広がりに向く。寝姿・横たわる構図もここ",
    "正方形に近い": "顔アップ・小物・反応の寄りに向く",
    "細帯": "目だけ・手元・指先、または無音の間に向く",
    "大ゴマ": "そのページの山。全体像・決めの絵を置く",
    "インセット": "顔の決め・細部の差し込みに向く",
}

# コマの形クラス判定の機械的閾値（幅/高さベース）
# 優先順: インセット > 大ゴマ(面積比>=50%) > 細帯(高さ比<15%かつ全幅帯) > 正方形に近い(0.80<=幅/高さ<=1.25) > 横長 > 縦長
PANEL_SHAPE_SQUARE_LO = 0.80  # 1 / 1.25
PANEL_SHAPE_SQUARE_HI = 1.25
PANEL_SHAPE_THIN_BAND_H_MAX = 0.15  # ページ高さの15%未満
PANEL_SHAPE_THIN_BAND_W_MIN = 0.80  # 帯とみなす最小幅比（ページ幅の80%以上）
PANEL_SHAPE_LARGE_AREA_MIN = 0.50   # 面積比50%以上

PANEL_SHAPE_RULE_DESC = (
    "優先順: インセット(コマ内差し込み) > 大ゴマ(面積比>=50%) > "
    "細帯(高さ比<15%かつ幅比>=80%の帯) > 正方形に近い(0.80<=幅/高さ<=1.25) > "
    "横長(幅/高さ>1.25) > 縦長(幅/高さ<0.80)"
)

GENRE_MODES: dict[str, dict[str, str]] = {
    "uniform": {
        "label": "uniform（均等）",
        "desc": "v1仕様そのまま。全50型から一様に抽選する。",
    },
    "ero": {
        "label": "ero（エロ漫画）",
        "desc": "大ゴマ・インセット・断ち切り・細帯（目の帯／無音の帯）および開（2コマ以下）の重みを上げ、熱量カーブの振幅が大きくなりやすい偏りで抽選する。",
    },
    "nichijou": {
        "label": "nichijou（日常漫画）",
        "desc": "均等段・グリッド・会話応酬系の重みを上げ、コマ数帯は中〜密を中心とし、熱量は低めで安定した偏りで抽選する。",
    },
}

# モードごとの機械的重み表（概算）
# 実際の各型の抽選重み = (タグ倍率の減衰積: prod ** (1 / sqrt(len(tags)))) * コマ数帯倍率 * 熱量帯倍率
# 全型に正の重みを残すことで、偏りを持ちつつランダム性を維持する。
MODE_WEIGHT_TABLES: dict[str, dict[str, dict[Any, float]]] = {
    "uniform": {
        "tags": {},
        "bands": {"密": 1.0, "中": 1.0, "開": 1.0},
        "energy": {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0},
    },
    "ero": {
        "tags": {
            "大ゴマ": 2.0,
            "インセット": 2.8,
            "断ち切り": 2.8,
            "細帯": 3.4,
            "小刻み": 1.5,
            "縦長": 1.0,
            "斜め": 0.75,
            "均等": 0.45,
            "グリッド": 0.8,
            "会話": 0.65,
            "汎用段": 0.55,
        },
        "bands": {"密": 1.25, "中": 0.85, "開": 2.5},
        # 熱量振幅を大きくするため、高熱量(5)と低熱量(1〜2)を相対的に上げ、中庸(3)を抑える
        "energy": {1: 2.0, 2: 2.0, 3: 0.65, 4: 1.0, 5: 2.0},
    },
    "nichijou": {
        "tags": {
            "均等": 3.0,
            "グリッド": 2.5,
            "会話": 3.0,
            "汎用段": 1.6,
            "小刻み": 1.2,
            "細帯": 1.0,
            "縦長": 0.8,
            "大ゴマ": 0.55,
            "斜め": 0.35,
            "インセット": 0.35,
            "断ち切り": 0.30,
        },
        "bands": {"密": 1.8, "中": 1.8, "開": 0.25},
        # 熱量は低め(1〜3)で安定させ、高熱量(4〜5)を抑える
        "energy": {1: 1.8, 2: 2.4, 3: 1.6, 4: 0.35, 5: 0.12},
    },
}

# ------------------------------------------------------------------------------
# 熱量（1〜5）の機械的算出式（設計判断ではない目安）
# ------------------------------------------------------------------------------
# 入力:
#   max_area_ratio : ページ内の最大コマ面積比（概算、0.0〜1.0）
#   panel_count    : ページ内のコマ数（整数、1以上）
#
# 算出式:
#   1. 面積要素 area_norm     = clamp(max_area_ratio, 0.0, 1.0)
#        → 最大コマが大きいほど高い
#   2. 疎密要素 sparsity_norm = clamp((8 - panel_count) / 7.0, 0.0, 1.0)
#        → コマ数が少ないほど高い（1コマ=1.0、8コマ以上=0.0）
#   3. 合成スコア energy_score = 0.65 * area_norm + 0.35 * sparsity_norm
#   4. 5段階離散化（1〜5）:
#        energy_score < 0.30 -> 1
#        energy_score < 0.46 -> 2
#        energy_score < 0.58 -> 3
#        energy_score < 0.75 -> 4
#        energy_score >= 0.75 -> 5
# ------------------------------------------------------------------------------
ENERGY_FORMULA_DESC = (
    "area_norm = clamp(max_area_ratio, 0, 1); "
    "sparsity_norm = clamp((8 - panel_count) / 7.0, 0, 1); "
    "score = 0.65 * area_norm + 0.35 * sparsity_norm; "
    "閾値 [<0.30:1, <0.46:2, <0.58:3, <0.75:4, >=0.75:5]"
)

CUSTOM_KINDS = {
    "diag",
    "slant",
    "midslant",
    "slanttop_split",
    "vdiag",
    "fulldiag",
    "inset_lb",
    "inset_tl",
    "inset_straddle",
    "inset_vstraddle",
    "bleed_top",
    "bleed_full",
    "bleed_left",
}


# ==============================================================================
# データ構造
# ==============================================================================

@dataclass(frozen=True)
class SequenceBlock:
    index: int       # 1-indexed ブロック番号
    symbol: str      # "N" | "E" | "U"
    mode: str        # "nichijou" | "ero" | "uniform"
    count: int       # ページ数 (>= 1)
    start_page: int  # 1-indexed 開始ページ（含む）
    end_page: int    # 1-indexed 終了ページ（含む）

    @property
    def token(self) -> str:
        return f"{self.symbol}{self.count}"


@dataclass
class PanelGeom:
    letter: str
    shape: str  # "rect" | "poly" | "bleed_rect"
    # coords:
    #   rect / bleed_rect: (x, y, w, h) in pixel coordinates (W x H)
    #   poly: list of (x, y) tuples in pixel coordinates
    coords: Any
    label_pos: tuple[float, float]
    area_ratio_approx: float
    position_desc: str
    bleed_open_edges: tuple[str, ...] = ()  # e.g. ("top", "left", "right")
    z_index: int = 0  # higher z_index draws on top (insets)
    aspect_ratio: float = 0.0  # 幅 / 高さ（描画仕様からの概算）
    height_ratio: float = 0.0  # 高さ / ページ高さ H（概算）
    shape_class: str = ""  # 縦長 | 横長 | 正方形に近い | 細帯 | 大ゴマ | インセット
    shape_guide: str = ""  # 形クラスに対応する向く絵の指示文（機械対応）
    capacity_max_chars: int = 1  # 収容上限（1=1人のみ, 2=2人以上可）
    capacity_label: str = ""  # "1人のみ" | "2人可"
    capacity_note: str = ""  # "1人の寄り／パーツ／無音のみ" | "2人以上可"
    bbox_norm: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)  # (x0, y0, x1, y1) 正規化bbox
    bbox_position_label: str = ""  # bbox から機械判定したページ内位置


@dataclass
class TemplateMeta:
    tid: str
    name: str
    use: str
    spec: list[Any]
    panels: list[PanelGeom]
    panel_count: int
    density_band: str  # "密" | "中" | "開"
    max_panel_area_ratio: float
    largest_panels: list[str]
    is_custom_render: bool
    area_is_approximate: bool
    energy_level: int
    energy_score: float
    tags: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    primary_star: str = ""  # 主★パネル文字
    secondary_stars: list[str] = field(default_factory=list)  # 副★パネル文字リスト


# ==============================================================================
# ユーティリティ関数
# ==============================================================================

def parse_sequence(seq_str: str) -> tuple[list[SequenceBlock], list[str], str]:
    """--sequence 文字列（例: 'N4 E3 N2 E4 N1'）を解析し、(blocks, page_modes, normalized_str) を返す。"""
    tokens = seq_str.strip().split()
    if not tokens:
        raise ValueError("--sequence が空です（例: \"N4 E3 N2 E4 N1\"）")

    token_re = re.compile(r"^([NEUneu])([1-9]\d*)$")
    blocks: list[SequenceBlock] = []
    page_modes: list[str] = []
    cur_page = 1

    for idx, raw_tok in enumerate(tokens, start=1):
        m = token_re.match(raw_tok)
        if not m:
            raise ValueError(
                f"--sequence のトークン '{raw_tok}' が不正です。"
                "各ブロックは 'モード記号(N/E/U)+正の整数ページ数' で指定してください（例: N4 E3 N2）。"
            )
        sym = m.group(1).upper()
        count = int(m.group(2))
        mode = SYMBOL_TO_MODE[sym]
        blk = SequenceBlock(
            index=idx,
            symbol=sym,
            mode=mode,
            count=count,
            start_page=cur_page,
            end_page=cur_page + count - 1,
        )
        blocks.append(blk)
        page_modes.extend([mode] * count)
        cur_page += count

    normalized = " ".join(b.token for b in blocks)
    return blocks, page_modes, normalized


def build_single_mode_blocks(genre_mode: str, pages: int) -> tuple[list[SequenceBlock], list[str]]:
    """単一モード指定（--sequence 未指定）用の 1 ブロック構成とページ別モード列を返す。"""
    if pages <= 0:
        raise ValueError("--pages must be >= 1")
    if genre_mode not in GENRE_MODES:
        raise ValueError(f"--mode must be one of {tuple(GENRE_MODES.keys())}")
    sym = MODE_TO_SYMBOL[genre_mode]
    blk = SequenceBlock(
        index=1,
        symbol=sym,
        mode=genre_mode,
        count=pages,
        start_page=1,
        end_page=pages,
    )
    return [blk], [genre_mode] * pages


def page_block_for(page_no: int, blocks: list[SequenceBlock]) -> SequenceBlock:
    """1-indexed のページ番号が属する SequenceBlock を返す。"""
    for blk in blocks:
        if blk.start_page <= page_no <= blk.end_page:
            return blk
    raise ValueError(f"Page {page_no} is out of sequence range")


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def polygon_area(pts: list[tuple[float, float]]) -> float:
    """靴紐公式（Shoelace formula）による多角形の面積計算。"""
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5


def rect_intersection_area(
    r1: tuple[float, float, float, float],
    r2: tuple[float, float, float, float],
) -> float:
    x1, y1, w1, h1 = r1
    x2, y2, w2, h2 = r2
    ix = max(0.0, min(x1 + w1, x2 + w2) - max(x1, x2))
    iy = max(0.0, min(y1 + h1, y2 + h2) - max(y1, y2))
    return ix * iy


def density_band_of(panel_count: int) -> str:
    """コマ数帯の判定：密＝6以上／中＝3〜5／開＝2以下。"""
    if panel_count >= 6:
        return "密"
    if panel_count <= 2:
        return "開"
    return "中"


def calc_energy(max_area_ratio: float, panel_count: int) -> tuple[int, float]:
    """最大コマ面積比とコマ数から熱量の機械的目安（1〜5）と連続スコアを算出する。"""
    area_norm = clamp(max_area_ratio, 0.0, 1.0)
    sparsity_norm = clamp((8 - panel_count) / 7.0, 0.0, 1.0)
    score = 0.65 * area_norm + 0.35 * sparsity_norm
    if score < 0.30:
        level = 1
    elif score < 0.46:
        level = 2
    elif score < 0.58:
        level = 3
    elif score < 0.75:
        level = 4
    else:
        level = 5
    return level, round(score, 4)


def energy_dots(level: int) -> str:
    return "●" * level + "○" * (5 - level)


def classify_template_tags(
    name: str,
    use: str,
    spec: list[Any],
    max_area_ratio: float,
) -> list[str]:
    """README の型名・用途と描画仕様から分類タグを機械的に付与する（概算）。"""
    tags: list[str] = []
    text = f"{name} {use}"
    kind = spec[0][0]

    if (
        ("大ゴマ" in name)
        or any(k in name for k in ("上大", "下大", "中大", "斜め大", "小・大・小", "大→中→小", "小→中→大"))
        or max_area_ratio >= 0.65
    ):
        tags.append("大ゴマ")
    if ("インセット" in text) or ("食い込み" in text) or kind.startswith("inset_"):
        tags.append("インセット")
    if ("断ち切り" in text) or kind.startswith("bleed_"):
        tags.append("断ち切り")
    if ("帯" in name) or ("沈黙" in use):
        tags.append("細帯")
    if ("斜め" in name) or kind in {"diag", "slant", "midslant", "slanttop_split", "vdiag", "fulldiag"}:
        tags.append("斜め")
    if ("縦" in name) or kind in {"v", "tallL", "tallR"}:
        tags.append("縦長")
    if "均等" in name:
        tags.append("均等")
    split_rows = sum(1 for r in spec if r[0] in ("s", "sx"))
    if split_rows >= 2 or ("×" in name):
        tags.append("グリッド")
    if any(k in text for k in ("会話", "応酬", "日常", "情報", "安定した", "対比", "入れ替わる", "並列")):
        tags.append("会話")
    if any(k in text for k in ("小刻み", "刻む", "刻み", "細部")):
        tags.append("小刻み")

    if not tags:
        tags.append("汎用段")
    return tags


def calc_mode_weight(t: TemplateMeta, genre_mode: str) -> float:
    """指定されたジャンルモードにおける型 t の抽選重み（概算・正値）を算出する。"""
    if genre_mode == "uniform":
        return 1.0
    if genre_mode not in MODE_WEIGHT_TABLES:
        raise ValueError(f"Unknown genre mode: {genre_mode}")
    cfg = MODE_WEIGHT_TABLES[genre_mode]
    tags = t.tags or ["汎用段"]
    prod = 1.0
    for tg in tags:
        prod *= cfg["tags"].get(tg, 1.0)
    # 複数タグ重複による極端な偏りを抑えるため、指数 1/sqrt(k) で減衰させる
    tag_mult = prod ** (1.0 / (len(tags) ** 0.5))
    band_mult = cfg["bands"].get(t.density_band, 1.0)
    energy_mult = cfg["energy"].get(t.energy_level, 1.0)
    return round(max(1e-4, tag_mult * band_mult * energy_mult), 4)


def panel_bbox_size(p: PanelGeom) -> tuple[float, float]:
    """コマの描画仕様から外接幅・高さ (w, h) を求める。"""
    if p.shape in ("rect", "bleed_rect"):
        _, _, w, h = p.coords
        return float(w), float(h)
    xs = [pt[0] for pt in p.coords]
    ys = [pt[1] for pt in p.coords]
    return float(max(xs) - min(xs)), float(max(ys) - min(ys))


def classify_panel_shape(p: PanelGeom, W: int, H: int) -> tuple[str, str, float, float]:
    """コマの縦横比・面積比・高さ比・インセット有無から形クラスと向く絵の指示文を機械判定する。

    戻り値: (shape_class, shape_guide, aspect_ratio_w_over_h, height_ratio_h_over_H)
    """
    w, h = panel_bbox_size(p)
    raw_aspect = (w / h) if h > 0 else 0.0
    raw_height_ratio = (h / H) if H > 0 else 0.0
    raw_width_ratio = (w / W) if W > 0 else 0.0

    if p.z_index > 0:
        shape_class = "インセット"
    elif p.area_ratio_approx >= PANEL_SHAPE_LARGE_AREA_MIN - 1e-9:
        shape_class = "大ゴマ"
    elif raw_height_ratio < PANEL_SHAPE_THIN_BAND_H_MAX and raw_width_ratio >= PANEL_SHAPE_THIN_BAND_W_MIN:
        shape_class = "細帯"
    elif PANEL_SHAPE_SQUARE_LO <= raw_aspect <= PANEL_SHAPE_SQUARE_HI:
        shape_class = "正方形に近い"
    elif raw_aspect > PANEL_SHAPE_SQUARE_HI:
        shape_class = "横長"
    else:
        shape_class = "縦長"

    return (
        shape_class,
        PANEL_SHAPE_GUIDES[shape_class],
        round(raw_aspect, 2),
        round(raw_height_ratio, 4),
    )


def panel_bbox_norm(p: PanelGeom, W: int, H: int) -> tuple[float, float, float, float]:
    """コマの描画座標から正規化外接矩形 (x0, y0, x1, y1) を求める。"""
    if p.shape in ("rect", "bleed_rect"):
        x, y, w, h = p.coords
        x0, y0, x1, y1 = x / W, y / H, (x + w) / W, (y + h) / H
    else:
        xs = [pt[0] for pt in p.coords]
        ys = [pt[1] for pt in p.coords]
        x0, y0, x1, y1 = min(xs) / W, min(ys) / H, max(xs) / W, max(ys) / H
    return (
        round(clamp(x0, 0.0, 1.0), 4),
        round(clamp(y0, 0.0, 1.0), 4),
        round(clamp(x1, 0.0, 1.0), 4),
        round(clamp(y1, 0.0, 1.0), 4),
    )


def classify_panel_capacity(
    shape_class: str,
    area_ratio: float,
    aspect_ratio: float,
) -> tuple[int, str, str]:
    """shape_class・面積比・縦横比からコマの収容上限（1人のみ／2人可）を機械判定する。

    戻り値: (capacity_max_chars, capacity_label, capacity_note)
    """
    if shape_class in ("細帯", "インセット"):
        return 1, "1人のみ", "1人の寄り／パーツ／無音のみ"
    if shape_class == "大ゴマ":
        return 2, "2人可", "2人以上可"
    if (
        area_ratio >= PANEL_CAPACITY_MIN_AREA_2P - 1e-9
        and PANEL_CAPACITY_AR_LO_2P - 1e-9 <= aspect_ratio <= PANEL_CAPACITY_AR_HI_2P + 1e-9
    ):
        return 2, "2人可", "2人以上可"
    return 1, "1人のみ", "1人の寄り／パーツ／無音のみ"


def classify_panel_bbox_position(bbox_norm: tuple[float, float, float, float]) -> str:
    """正規化 bbox (x0, y0, x1, y1) からページ内位置を一言で機械判定する。"""
    x0, y0, x1, y1 = bbox_norm
    bw = x1 - x0
    bh = y1 - y0
    cx = (x0 + x1) * 0.5
    cy = (y0 + y1) * 0.5

    if bw >= 0.80 and bh >= 0.80:
        return "全面"
    if bh >= 0.80 and bw < 0.80:
        if cx >= 0.55:
            return "右縦全面"
        if cx <= 0.45:
            return "左縦全面"
        return "中央縦全面"
    if bw >= 0.80 and bh < 0.80:
        if y0 <= 0.05 and cy < 0.45:
            return "上段全幅"
        if y1 >= 0.95 and cy > 0.55:
            return "下段全幅"
        if cy < 0.40:
            return "中上段全幅"
        if cy > 0.60:
            return "中下段全幅"
        return "中段全幅"

    if y0 <= 0.05 and cy < 0.45:
        v_lbl = "上段"
    elif y1 >= 0.95 and cy > 0.55:
        v_lbl = "下段"
    elif cy < 0.40:
        v_lbl = "中上段"
    elif cy > 0.60:
        v_lbl = "中下段"
    else:
        v_lbl = "中段"

    if cx >= 0.55:
        h_lbl = "右"
    elif cx <= 0.45:
        h_lbl = "左"
    else:
        h_lbl = "中央"
    return f"{v_lbl}{h_lbl}"


def resolve_star_roles(largest_panels: list[str]) -> tuple[str, list[str]]:
    """同率最大パネル群から主★（読み順末尾＝引き側）と副★リストを決定する。"""
    if not largest_panels:
        return "", []
    if len(largest_panels) == 1:
        return largest_panels[0], []
    return largest_panels[-1], list(largest_panels[:-1])


def star_position_label(p: PanelGeom, is_sole_star: bool) -> str:
    """★パネル向けの位置注釈語を返す（単一★かつ全幅段の場合は「上段最大」等）。"""
    if is_sole_star and p.bbox_position_label in ("上段全幅", "中段全幅", "下段全幅"):
        return p.bbox_position_label.replace("全幅", "最大")
    return p.bbox_position_label


def format_page_star_summary(t: TemplateMeta) -> str:
    """ページ単位の★位置注釈（主★／副★区別あり）を簡潔な1文字列に整形する。"""
    pmap = {p.letter: p for p in t.panels}
    is_sole = len(t.largest_panels) == 1
    p_main = pmap[t.primary_star]
    main_pos = star_position_label(p_main, is_sole)
    if is_sole:
        return f"★{t.primary_star}（{main_pos}）"
    sec_parts = [f"{ltr}（{star_position_label(pmap[ltr], False)}）" for ltr in t.secondary_stars]
    return f"主★{t.primary_star}（{main_pos}） ／ 副★{'・'.join(sec_parts)}"


def compute_page_role_and_flag(
    page_no: int,
    t: TemplateMeta,
    blocks: list[SequenceBlock],
) -> dict[str, Any]:
    """ページのモード並び位置から大ゴマ役割ラベル欄（候補＋推定）と見せないフラグ候補を機械生成する。"""
    blk = page_block_for(page_no, blocks)
    prev_blk = blocks[blk.index - 2] if blk.index >= 2 else None

    # 山の直前候補：Eブロック最終ページの1つ前のページ
    next_e_peak_page: int | None = None
    for b in blocks:
        if b.mode == "ero" and b.end_page == page_no + 1:
            next_e_peak_page = b.end_page
            break
    no_show_flag = (
        f"ここで絶頂は見せない（次P{next_e_peak_page:02d}がEブロック最終ページのため温存候補）"
        if next_e_peak_page is not None
        else None
    )

    # モード並びからの機械推定（中身の最終決定は下書き側）
    estimated_role: str | None = None
    estimate_reason: str | None = None
    if blk.mode == "ero":
        if page_no == blk.end_page:
            estimated_role = "絶頂の瞬間"
            estimate_reason = f"Eブロック`{blk.token}`最終ページ"
        elif page_no == blk.start_page:
            estimated_role = "挿入の瞬間"
            estimate_reason = f"Eブロック`{blk.token}`開始ページ"
        else:
            estimated_role = "動きの最中の全体像"
            estimate_reason = f"Eブロック`{blk.token}`展開ページ"
    elif (
        blk.mode == "nichijou"
        and page_no == blk.start_page
        and prev_blk is not None
        and prev_blk.mode == "ero"
    ):
        estimated_role = "絶頂直後の余韻"
        estimate_reason = f"Eブロック`{prev_blk.token}`直後の切替ページ"

    large_letters = [p.letter for p in t.panels if p.shape_class == "大ゴマ"]
    has_large_panel = len(large_letters) > 0
    slots: list[dict[str, Any]] = []
    if has_large_panel:
        for ltr in large_letters:
            is_primary = ltr == t.primary_star
            star_tag = "主★" if is_primary else ("副★" if ltr in t.secondary_stars else "大ゴマ")
            slots.append({
                "panel": ltr,
                "star_tag": star_tag,
                "is_large_panel": True,
                "estimated_role": estimated_role if is_primary else None,
                "estimate_reason": estimate_reason if is_primary else None,
            })
    else:
        slots.append({
            "panel": t.primary_star,
            "star_tag": "主★・大ゴマ未満",
            "is_large_panel": False,
            "estimated_role": estimated_role,
            "estimate_reason": estimate_reason,
        })

    return {
        "has_large_panel": has_large_panel,
        "candidates": list(LARGE_PANEL_ROLE_CANDIDATES),
        "slots": slots,
        "no_show_flag_candidate": no_show_flag is not None,
        "no_show_flag": no_show_flag,
    }


def build_spread_pairs(
    drawn: list[TemplateMeta],
    page_modes: list[str],
) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """見開きペア（P02-P03、P04-P05…）の熱量並び注釈とページ別注釈文を構築する（抽選制約なし）。"""
    n = len(drawn)
    spreads: list[dict[str, Any]] = []
    page_notes: dict[int, str] = {}

    if n >= 1:
        t1 = drawn[0]
        m1 = page_modes[0]
        spreads.append({
            "kind": "single_start",
            "label": "P01（単ページ）",
            "right_page": None,
            "left_page": 1,
            "energy_sequence": f"{t1.energy_level}",
            "note": f"奇数ページ＝溜め型候補（P01: {MODE_TO_SYMBOL[m1]}/{t1.tid} 熱量{t1.energy_level}）",
        })
        page_notes[1] = f"単ページ（奇数＝溜め型候補｜熱量 {t1.energy_level}/5）"

    for p_even in range(2, n, 2):
        p_odd = p_even + 1
        t_r = drawn[p_even - 1]
        t_l = drawn[p_odd - 1]
        m_r = page_modes[p_even - 1]
        m_l = page_modes[p_odd - 1]
        er, el = t_r.energy_level, t_l.energy_level
        if er > el:
            rel_note = "解放(右)→溜め(左)の候補と整合（右>左）"
        elif er < el:
            rel_note = "見開き内で左へ上昇（右<左・次めくり前の溜め強め）"
        else:
            rel_note = "フラット（右=左）"
        spreads.append({
            "kind": "spread",
            "label": f"P{p_even:02d}-P{p_odd:02d}",
            "right_page": p_even,
            "left_page": p_odd,
            "right_summary": f"P{p_even:02d} [{MODE_TO_SYMBOL[m_r]}] {t_r.tid} 熱量{er}",
            "left_summary": f"P{p_odd:02d} [{MODE_TO_SYMBOL[m_l]}] {t_l.tid} 熱量{el}",
            "energy_right": er,
            "energy_left": el,
            "energy_sequence": f"{er} → {el}",
            "note": rel_note,
        })
        page_notes[p_even] = (
            f"見開き P{p_even:02d}-P{p_odd:02d} の右ページ（偶数＝解放型候補｜熱量並び P{p_even:02d}:{er} → P{p_odd:02d}:{el}｜{rel_note}）"
        )
        page_notes[p_odd] = (
            f"見開き P{p_even:02d}-P{p_odd:02d} の左ページ（奇数＝溜め型候補｜熱量並び P{p_even:02d}:{er} → P{p_odd:02d}:{el}｜{rel_note}）"
        )

    if n >= 2 and n % 2 == 0:
        tn = drawn[-1]
        mn = page_modes[-1]
        spreads.append({
            "kind": "single_end",
            "label": f"P{n:02d}（最終単ページ）",
            "right_page": n,
            "left_page": None,
            "energy_sequence": f"{tn.energy_level}",
            "note": f"偶数ページ＝解放型候補（P{n:02d}: {MODE_TO_SYMBOL[mn]}/{tn.tid} 熱量{tn.energy_level}）",
        })
        page_notes[n] = f"最終単ページ（偶数＝解放型候補｜熱量 {tn.energy_level}/5）"

    return spreads, page_notes


# ==============================================================================
# 入力ファイル解析（AST で安全に読み取り、実行・改変しない）
# ==============================================================================

def parse_readme(readme_path: Path) -> dict[str, tuple[str, str]]:
    """README.txt から {tid: (name, use)} を抽出する。"""
    mapping: dict[str, tuple[str, str]] = {}
    if not readme_path.exists():
        return mapping
    text = readme_path.read_text(encoding="utf-8")
    pattern = re.compile(r"^(T\d{2})\s*[｜|]\s*(.+?)\s*[｜|]\s*(.+?)\s*$")
    for line in text.splitlines():
        m = pattern.match(line.strip())
        if m:
            tid, name, use = m.group(1), m.group(2), m.group(3)
            mapping[tid] = (name, use)
    return mapping


def parse_render_spec(py_path: Path) -> tuple[int, int, int, list[tuple[str, str, str, list[Any]]]]:
    """render_generic_layouts.py から W, H, GAP, TEMPLATES を AST で安全に抽出する。"""
    source = py_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(py_path))

    w_val, h_val, gap_val = 1024, 1536, 14
    templates_raw: list[tuple[str, str, str, list[Any]]] | None = None

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TEMPLATES":
                    templates_raw = ast.literal_eval(node.value)
                elif isinstance(target, ast.Name) and target.id == "GAP":
                    gap_val = int(ast.literal_eval(node.value))
                elif isinstance(target, ast.Tuple):
                    names = [elt.id for elt in target.elts if isinstance(elt, ast.Name)]
                    if names == ["W", "H"]:
                        w_val, h_val = ast.literal_eval(node.value)

    if templates_raw is None:
        raise ValueError(f"TEMPLATES definition not found in {py_path}")
    return w_val, h_val, gap_val, templates_raw


# ==============================================================================
# 描画仕様 → コマ幾何・メタ情報生成
# ==============================================================================

def build_panels_from_spec(
    spec: list[Any],
    W: int,
    H: int,
    GAP: int,
) -> tuple[list[PanelGeom], bool, list[str]]:
    """render_generic_layouts.py の仕様から各コマの概形・面積比（概算）・読み順を構築する。"""
    letters = iter("ABCDEFGHIJKLMNOP")
    panels: list[PanelGeom] = []
    notes: list[str] = []
    kind = spec[0][0]
    is_custom = kind in CUSTOM_KINDS

    # --- カスタム描画系：インセット ---
    if kind == "inset_lb":
        inset_rect = (0.0, 0.66, 0.44, 0.34)
        inset_area = inset_rect[2] * inset_rect[3]
        base_area = 1.0 - inset_area
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, 0, W, H), label_pos=(14, 8),
            area_ratio_approx=base_area, position_desc="全面大ゴマ（左下インセット部を除く可視面積概算）",
            z_index=0,
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, int(H * 0.66), int(W * 0.44), int(H * 0.34)),
            label_pos=(14, int(H * 0.66) + 8),
            area_ratio_approx=inset_area, position_desc="左下インセット小コマ",
            z_index=1,
        ))
        notes.append("インセット型：土台コマの面積比はインセット重複分を除いた可視面積の概算")
        return panels, is_custom, notes

    if kind == "inset_tl":
        inset_rect = (0.0, 0.0, 0.40, 0.30)
        inset_area = inset_rect[2] * inset_rect[3]
        base_area = 1.0 - inset_area
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, 0, W, H), label_pos=(W - 60, 8),
            area_ratio_approx=base_area, position_desc="全面大ゴマ（左上インセット部を除く可視面積概算）",
            z_index=0,
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, 0, int(W * 0.40), int(H * 0.30)),
            label_pos=(14, 8),
            area_ratio_approx=inset_area, position_desc="左上・顔インセット小コマ",
            z_index=1,
        ))
        notes.append("インセット型：土台コマの面積比はインセット重複分を除いた可視面積の概算")
        return panels, is_custom, notes

    if kind == "inset_straddle":
        # 描画仕様: A=上段(0..0.56), C=下段(0.58..1.00), B=右寄り段またぎインセット(x:0.58..1.00, y:0.44..0.70)
        r_a = (0.0, 0.0, 1.0, 0.56)
        r_b = (0.58, 0.44, 0.42, 0.26)
        r_c = (0.0, 0.58, 1.0, 0.42)
        area_a = r_a[2] * r_a[3] - rect_intersection_area(r_a, r_b)
        area_b = r_b[2] * r_b[3]
        area_c = r_c[2] * r_c[3] - rect_intersection_area(r_c, r_b)
        panels.append(PanelGeom(
            letter="A", shape="rect",
            coords=(0, 0, W, int(H * 0.56) - GAP), label_pos=(14, 8),
            area_ratio_approx=area_a, position_desc="上段大ゴマ（インセット重複除く概算）",
            z_index=0,
        ))
        panels.append(PanelGeom(
            letter="B", shape="rect",
            coords=(int(W * 0.58), int(H * 0.44), int(W * 0.42), int(H * 0.26)),
            label_pos=(int(W * 0.58) + 14, int(H * 0.44) + 8),
            area_ratio_approx=area_b, position_desc="右寄り食い込み小コマ（段またぎ）",
            z_index=1,
        ))
        panels.append(PanelGeom(
            letter="C", shape="rect",
            coords=(0, int(H * 0.58), W, H - int(H * 0.58) - GAP),
            label_pos=(14, int(H * 0.58) + 8),
            area_ratio_approx=area_c, position_desc="下段全幅（インセット重複除く概算）",
            z_index=0,
        ))
        notes.append("食い込みインセット型：上下段の面積比はインセット重複分を除いた概算")
        return panels, is_custom, notes

    if kind == "inset_vstraddle":
        # 描画仕様: A=上段(0..0.48), B=下段(0.50..1.00), C=左端縦インセット(x:0..0.28, y:0.36..0.66)
        r_a = (0.0, 0.0, 1.0, 0.48)
        r_b = (0.0, 0.50, 1.0, 0.50)
        r_c = (0.0, 0.36, 0.28, 0.30)
        area_a = r_a[2] * r_a[3] - rect_intersection_area(r_a, r_c)
        area_b = r_b[2] * r_b[3] - rect_intersection_area(r_b, r_c)
        area_c = r_c[2] * r_c[3]
        panels.append(PanelGeom(
            letter="A", shape="rect",
            coords=(0, 0, W, int(H * 0.48) - GAP), label_pos=(14, 8),
            area_ratio_approx=area_a, position_desc="上段全幅（縦インセット重複除く概算）",
            z_index=0,
        ))
        panels.append(PanelGeom(
            letter="B", shape="rect",
            coords=(0, int(H * 0.50), W, H - int(H * 0.50) - GAP),
            label_pos=(14, int(H * 0.50) + 8),
            area_ratio_approx=area_b, position_desc="下段全幅（縦インセット重複除く概算）",
            z_index=0,
        ))
        panels.append(PanelGeom(
            letter="C", shape="rect",
            coords=(0, int(H * 0.36), int(W * 0.28), int(H * 0.30)),
            label_pos=(14, int(H * 0.36) + 8),
            area_ratio_approx=area_c, position_desc="左端・段またぎ縦インセット",
            z_index=1,
        ))
        notes.append("縦インセット型：上下段の面積比はインセット重複分を除いた概算")
        return panels, is_custom, notes

    # --- カスタム描画系：断ち切り ---
    if kind == "bleed_top":
        yb = int(H * 0.52)
        panels.append(PanelGeom(
            letter=next(letters), shape="bleed_rect",
            coords=(0, 0, W, yb), label_pos=(14, 8),
            area_ratio_approx=0.52, position_desc="上・断ち切り大ゴマ（上左右端抜け）",
            bleed_open_edges=("top", "left", "right"),
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, yb + GAP, W, int(H * 0.24) - GAP),
            label_pos=(14, yb + GAP + 8),
            area_ratio_approx=0.24, position_desc="中段全幅",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, yb + int(H * 0.24) + GAP, W, H - yb - int(H * 0.24) - GAP),
            label_pos=(14, yb + int(H * 0.24) + GAP + 8),
            area_ratio_approx=0.24, position_desc="下段全幅",
        ))
        notes.append("断ち切り型：断ち切り部は仕上がり端基準の概算")
        return panels, is_custom, notes

    if kind == "bleed_full":
        yb = int(H * 0.85)
        panels.append(PanelGeom(
            letter=next(letters), shape="bleed_rect",
            coords=(0, 0, W, yb), label_pos=(14, 8),
            area_ratio_approx=0.85, position_desc="全面断ち切り大ゴマ（上左右端抜け）",
            bleed_open_edges=("top", "left", "right"),
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, yb + GAP, W, H - yb - GAP),
            label_pos=(14, yb + GAP + 8),
            area_ratio_approx=0.15, position_desc="下部の帯コマ",
        ))
        notes.append("断ち切り型：断ち切り部は仕上がり端基準の概算")
        return panels, is_custom, notes

    if kind == "bleed_left":
        sw = (W - GAP) // 2
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(W - sw, 0, sw, H // 2 - GAP), label_pos=(W - sw + 14, 8),
            area_ratio_approx=0.25, position_desc="右上コマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(W - sw, H // 2, sw, H // 2 - GAP), label_pos=(W - sw + 14, H // 2 + 8),
            area_ratio_approx=0.25, position_desc="右下コマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="bleed_rect",
            coords=(0, 0, W - sw - GAP, H), label_pos=(14, 8),
            area_ratio_approx=0.50, position_desc="左・断ち切り縦大ゴマ（左上下端抜け）",
            bleed_open_edges=("top", "bottom", "left"),
        ))
        notes.append("断ち切り型：断ち切り部は仕上がり端基準の概算")
        return panels, is_custom, notes

    # --- 縦分割 ---
    if kind == "v":
        widths = spec[0][1]
        total_w = sum(widths)
        xs = []
        x = W
        for wp in reversed(widths):
            wdt = int(W * wp / 100)
            x -= wdt
            xs.append((x, wdt, wp))
        col_names = ["右列", "中央列", "左列"] if len(xs) == 3 else ["右列", "左列"]
        for idx, (cx, wdt, wp) in enumerate(xs):
            pos_label = col_names[idx] if idx < len(col_names) else f"右から{idx + 1}列目"
            panels.append(PanelGeom(
                letter=next(letters), shape="rect",
                coords=(cx + GAP // 2, 0, wdt - GAP, H),
                label_pos=(cx + GAP // 2 + 14, 8),
                area_ratio_approx=wp / total_w,
                position_desc=f"{pos_label}（縦長全高）",
            ))
        return panels, is_custom, notes

    # --- 左縦長＋右2段 / 右縦長＋左2段 ---
    if kind == "tallL":
        sw = (W - GAP) // 2
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(W - sw, 0, sw, H // 2 - GAP), label_pos=(W - sw + 14, 8),
            area_ratio_approx=0.25, position_desc="右上コマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(W - sw, H // 2, sw, H // 2 - GAP), label_pos=(W - sw + 14, H // 2 + 8),
            area_ratio_approx=0.25, position_desc="右下コマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, 0, W - sw - GAP, H), label_pos=(14, 8),
            area_ratio_approx=0.50, position_desc="左・縦長大ゴマ",
        ))
        return panels, is_custom, notes

    if kind == "tallR":
        sw = (W - GAP) // 2
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(W - sw, 0, sw, H), label_pos=(W - sw + 14, 8),
            area_ratio_approx=0.50, position_desc="右・縦長大ゴマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, 0, W - sw - GAP, H // 2 - GAP), label_pos=(14, 8),
            area_ratio_approx=0.25, position_desc="左上コマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, H // 2, W - sw - GAP, H // 2 - GAP), label_pos=(14, H // 2 + 8),
            area_ratio_approx=0.25, position_desc="左下コマ",
        ))
        return panels, is_custom, notes

    # --- カスタム描画系：斜め ---
    if kind == "diag":
        d = spec[0][1]
        yl_r, yr_r = (0.48, 0.40) if d == 1 else (0.40, 0.48)
        yl, yr = int(H * yl_r), int(H * yr_r)
        poly = [(0, 0), (W, 0), (W, yr), (0, yl)]
        area_top = polygon_area([(0.0, 0.0), (1.0, 0.0), (1.0, yr_r), (0.0, yl_r)])
        tilt_label = "左下がり" if d == 1 else "右下がり（逆傾斜）"
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly, label_pos=(14, 8),
            area_ratio_approx=area_top, position_desc=f"上段・斜め大ゴマ（{tilt_label}）",
        ))
        y = max(yl, yr) + GAP
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, y, W, int(H * 0.26) - GAP), label_pos=(14, y + 8),
            area_ratio_approx=0.26, position_desc="中段全幅",
        ))
        y += int(H * 0.26)
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, y, W, H - y - GAP), label_pos=(14, y + 8),
            area_ratio_approx=1.0 - max(yl_r, yr_r) - 0.26, position_desc="下段全幅",
        ))
        notes.append("斜め大ゴマ型：多角形頂点座標からの面積概算")
        return panels, is_custom, notes

    if kind == "slant":
        pcts, d = spec[0][1], spec[0][2]
        m = 110 * d
        total = sum(pcts)
        bounds = [0]
        acc = 0
        for p in pcts:
            acc += p
            bounds.append(int(H * acc / total))
        row_labels = ["上段", "中段", "下段"] if len(pcts) == 3 else ["上段", "下段"]
        for i, p in enumerate(pcts):
            yt, yb = bounds[i], bounds[i + 1]
            gt = GAP // 2 if i > 0 else 0
            gb = GAP // 2 if i < len(pcts) - 1 else 0
            t_l, t_r = yt - m // 2 + gt, yt + m // 2 + gt
            b_l, b_r = yb - m // 2 - gb, yb + m // 2 - gb
            if i == 0:
                t_l, t_r = 0, 0
            if i == len(pcts) - 1:
                b_l, b_r = H, H
            poly = [(0, t_l), (W, t_r), (W, b_r), (0, b_l)]
            rname = row_labels[i] if i < len(row_labels) else f"第{i + 1}段"
            panels.append(PanelGeom(
                letter=next(letters), shape="poly",
                coords=poly, label_pos=(14, t_l + 8),
                area_ratio_approx=p / total, position_desc=f"{rname}（平行斜め段）",
            ))
        notes.append("平行斜め段型：段比に基づく多角形面積概算")
        return panels, is_custom, notes

    if kind == "midslant":
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, 0, W, int(H * 0.32) - GAP), label_pos=(14, 8),
            area_ratio_approx=0.32, position_desc="上段・通常コマ",
        ))
        yl, yr = int(H * 0.60), int(H * 0.52)
        poly = [(0, int(H * 0.34)), (W, int(H * 0.42)), (W, yr), (0, yl)]
        area_mid = polygon_area([(0.0, 0.34), (1.0, 0.42), (1.0, 0.52), (0.0, 0.60)])
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly, label_pos=(14, int(H * 0.35)),
            area_ratio_approx=area_mid, position_desc="中段・斜め帯コマ",
        ))
        y = yl + GAP
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, y, W, H - y - GAP), label_pos=(14, y + 8),
            area_ratio_approx=0.40, position_desc="下段・通常コマ",
        ))
        notes.append("中段斜め型：多角形頂点座標からの面積概算")
        return panels, is_custom, notes

    if kind == "slanttop_split":
        d = spec[0][1]
        yl_r, yr_r = (0.52, 0.44) if d == 1 else (0.44, 0.52)
        yl, yr = int(H * yl_r), int(H * yr_r)
        poly = [(0, 0), (W, 0), (W, yr), (0, yl)]
        area_top = polygon_area([(0.0, 0.0), (1.0, 0.0), (1.0, yr_r), (0.0, yl_r)])
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly, label_pos=(14, 8),
            area_ratio_approx=area_top, position_desc="上段・斜め大ゴマ",
        ))
        y = max(yl, yr) + GAP
        sw = (W - GAP) // 2
        bot_h_ratio = 1.0 - max(yl_r, yr_r)
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(W - sw, y, sw, H - y - GAP), label_pos=(W - sw + 14, y + 8),
            area_ratio_approx=bot_h_ratio * 0.5, position_desc="下段・右コマ",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="rect",
            coords=(0, y, W - sw - GAP, H - y - GAP), label_pos=(14, y + 8),
            area_ratio_approx=bot_h_ratio * 0.5, position_desc="下段・左コマ",
        ))
        notes.append("斜め上大＋下左右型：多角形頂点座標からの面積概算")
        return panels, is_custom, notes

    if kind == "vdiag":
        xt_r, xb_r = 0.40, 0.60
        xt, xb = int(W * xt_r), int(W * xb_r)
        poly_r = [(xt, 0), (W, 0), (W, H), (xb, H)]
        poly_l = [(0, 0), (xt, 0), (xb, H), (0, H)]
        area_r = polygon_area([(xt_r, 0.0), (1.0, 0.0), (1.0, 1.0), (xb_r, 1.0)])
        area_l = polygon_area([(0.0, 0.0), (xt_r, 0.0), (xb_r, 1.0), (0.0, 1.0)])
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly_r, label_pos=(W - 60, 8),
            area_ratio_approx=area_r, position_desc="右側コマ（斜め縦割り）",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly_l, label_pos=(14, 8),
            area_ratio_approx=area_l, position_desc="左側コマ（斜め縦割り）",
        ))
        notes.append("斜め縦割り型：多角形頂点座標からの面積概算")
        return panels, is_custom, notes

    if kind == "fulldiag":
        xt_r, xb_r = 0.28, 0.72
        xt, xb = int(W * xt_r), int(W * xb_r)
        poly_r = [(xt, 0), (W, 0), (W, H), (xb, H)]
        poly_l = [(0, 0), (xt, 0), (xb, H), (0, H)]
        area_r = polygon_area([(xt_r, 0.0), (1.0, 0.0), (1.0, 1.0), (xb_r, 1.0)])
        area_l = polygon_area([(0.0, 0.0), (xt_r, 0.0), (xb_r, 1.0), (0.0, 1.0)])
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly_r, label_pos=(W - 60, 8),
            area_ratio_approx=area_r, position_desc="右側コマ（全ページ斜め2分割）",
        ))
        panels.append(PanelGeom(
            letter=next(letters), shape="poly",
            coords=poly_l, label_pos=(14, 8),
            area_ratio_approx=area_l, position_desc="左側コマ（全ページ斜め2分割）",
        ))
        notes.append("全ページ斜め2分割型：多角形頂点座標からの面積概算")
        return panels, is_custom, notes

    # --- 通常段組系 ("r", "s", "sx") ---
    total = sum(r[1] for r in spec)
    num_rows = len(spec)
    y = 0
    for r_idx, r in enumerate(spec):
        rh = int(H * r[1] / total)
        row_ratio = r[1] / total
        if num_rows == 1:
            row_label = "全ページ"
        elif num_rows == 2:
            row_label = "上段" if r_idx == 0 else "下段"
        elif num_rows == 3:
            row_label = ["上段", "中段", "下段"][r_idx]
        else:
            row_label = f"第{r_idx + 1}段"

        if r[0] == "r":
            panels.append(PanelGeom(
                letter=next(letters), shape="rect",
                coords=(0, y, W, rh - GAP), label_pos=(14, y + 8),
                area_ratio_approx=row_ratio,
                position_desc=f"{row_label}（全幅）" if num_rows > 1 else "全ページ大ゴマ",
            ))
        elif r[0] == "sx":
            widths = r[2]
            w_sum = sum(widths)
            x = W
            n_cols = len(widths)
            for c_idx, wp in enumerate(widths):
                wdt = int(W * wp / 100)
                if n_cols == 2:
                    c_label = "右" if c_idx == 0 else "左"
                elif n_cols == 3:
                    c_label = ["右", "中央", "左"][c_idx]
                else:
                    c_label = f"右から{c_idx + 1}番目"
                panels.append(PanelGeom(
                    letter=next(letters), shape="rect",
                    coords=(x - wdt + GAP // 2, y, wdt - GAP, rh - GAP),
                    label_pos=(x - wdt + GAP // 2 + 14, y + 8),
                    area_ratio_approx=row_ratio * (wp / w_sum),
                    position_desc=f"{row_label}・{c_label}（幅比{wp}%）",
                ))
                x -= wdt
        else:  # "s": 左右2分割（右が先）
            sw = (W - GAP) // 2
            panels.append(PanelGeom(
                letter=next(letters), shape="rect",
                coords=(W - sw, y, sw, rh - GAP), label_pos=(W - sw + 14, y + 8),
                area_ratio_approx=row_ratio * 0.5,
                position_desc=f"{row_label}・右",
            ))
            panels.append(PanelGeom(
                letter=next(letters), shape="rect",
                coords=(0, y, W - sw - GAP, rh - GAP), label_pos=(14, y + 8),
                area_ratio_approx=row_ratio * 0.5,
                position_desc=f"{row_label}・左",
            ))
        y += rh

    return panels, is_custom, notes


def load_templates(input_dir: Path) -> tuple[int, int, list[TemplateMeta]]:
    """input_dir の render_generic_layouts.py と README.txt から50種のメタ情報を構築する。"""
    py_path = input_dir / "render_generic_layouts.py"
    readme_path = input_dir / "README.txt"
    W, H, GAP, templates_raw = parse_render_spec(py_path)
    readme_map = parse_readme(readme_path)

    metas: list[TemplateMeta] = []
    for tid, label, use, spec in templates_raw:
        # README に記載がある場合は README の型名・用途を優先しつつ整合性を取る
        if tid in readme_map:
            r_name, r_use = readme_map[tid]
        else:
            r_name, r_use = label, use

        panels, is_custom, notes = build_panels_from_spec(spec, W, H, GAP)
        for p in panels:
            sc, sg, ar, hr = classify_panel_shape(p, W, H)
            p.shape_class = sc
            p.shape_guide = sg
            p.aspect_ratio = ar
            p.height_ratio = hr
            cap_max, cap_lbl, cap_note = classify_panel_capacity(sc, p.area_ratio_approx, ar)
            p.capacity_max_chars = cap_max
            p.capacity_label = cap_lbl
            p.capacity_note = cap_note
            p.bbox_norm = panel_bbox_norm(p, W, H)
            p.bbox_position_label = classify_panel_bbox_position(p.bbox_norm)
        panel_count = len(panels)
        band = density_band_of(panel_count)
        max_ratio = max(p.area_ratio_approx for p in panels)
        # 最大コマ（同率含む：小数誤差 1e-4 以内を同率とみなす）
        largest = [p.letter for p in panels if abs(p.area_ratio_approx - max_ratio) <= 1e-4]
        primary_star, secondary_stars = resolve_star_roles(largest)
        energy_level, energy_score = calc_energy(max_ratio, panel_count)

        # 全テンプレートとも GAP 省略またはカスタム描画による概算値である旨を明示
        area_is_approx = True
        tags = classify_template_tags(r_name, r_use, spec, max_ratio)

        metas.append(TemplateMeta(
            tid=tid,
            name=r_name,
            use=r_use,
            spec=spec,
            panels=panels,
            panel_count=panel_count,
            density_band=band,
            max_panel_area_ratio=round(max_ratio, 4),
            largest_panels=largest,
            is_custom_render=is_custom,
            area_is_approximate=area_is_approx,
            energy_level=energy_level,
            energy_score=energy_score,
            tags=tags,
            notes=notes,
            primary_star=primary_star,
            secondary_stars=secondary_stars,
        ))

    metas.sort(key=lambda t: t.tid)
    return W, H, metas


# ==============================================================================
# 制約付きランダム抽選 & 制約の機械チェック
# ==============================================================================

def is_candidate_valid(
    candidate: TemplateMeta,
    chosen: list[TemplateMeta],
    page_idx: int,
    total_pages: int,
) -> bool:
    """page_idx (0-indexed) に candidate を置いたとき全制約を満たすか判定する。"""
    # 制約1: 同じ型を3ページ以内に再び引かない（直近3ページと重複不可）
    recent_tids = {t.tid for t in chosen[-3:]}
    if candidate.tid in recent_tids:
        return False

    # 制約2: コマ数帯（密／中／開）が3ページ連続で同じにならない
    if len(chosen) >= 2 and chosen[-1].density_band == chosen[-2].density_band:
        if candidate.density_band == chosen[-1].density_band:
            return False

    # 制約3: 最終ページは最大コマ面積比が50%以上の型から引く
    if page_idx == total_pages - 1:
        if candidate.max_panel_area_ratio < 0.50 - 1e-9:
            return False

    return True


def weighted_order(
    candidates: list[TemplateMeta],
    weights: list[float],
    rng: random.Random,
) -> list[TemplateMeta]:
    """重み付き非復元抽出（確率 ∝ weight）で候補順をランダムに並べる。"""
    pool = list(zip(candidates, weights))
    ordered: list[TemplateMeta] = []
    while pool:
        total = sum(w for _, w in pool)
        if total <= 0.0:
            rest = [c for c, _ in pool]
            rng.shuffle(rest)
            ordered.extend(rest)
            break
        r = rng.random() * total
        acc = 0.0
        picked_idx = len(pool) - 1
        for i, (_, w) in enumerate(pool):
            acc += w
            if r < acc:
                picked_idx = i
                break
        cand, _ = pool.pop(picked_idx)
        ordered.append(cand)
    return ordered


def draw_templates(
    templates: list[TemplateMeta],
    pages: int,
    seed: int,
    genre_mode: str = "uniform",
    page_modes: list[str] | None = None,
) -> list[TemplateMeta]:
    """シード S とジャンルモード（またはページ別モード列）で再現可能かつ3制約を満たす N ページ分の型を抽選する。"""
    if pages <= 0:
        raise ValueError("--pages must be >= 1")
    if page_modes is None:
        if genre_mode not in GENRE_MODES:
            raise ValueError(f"--mode must be one of {tuple(GENRE_MODES.keys())}")
        resolved_modes = [genre_mode] * pages
    else:
        if len(page_modes) != pages:
            raise ValueError(f"page_modes length ({len(page_modes)}) must match pages ({pages})")
        for m in page_modes:
            if m not in GENRE_MODES:
                raise ValueError(f"Unknown mode in page_modes: {m}")
        resolved_modes = list(page_modes)

    rng = random.Random(seed)
    chosen: list[TemplateMeta] = []
    used_modes = {m for m in resolved_modes if m != "uniform"}
    weight_maps = {
        m: {t.tid: calc_mode_weight(t, m) for t in templates}
        for m in used_modes
    }

    def backtrack(page_idx: int) -> bool:
        if page_idx == pages:
            return True
        candidates = [
            t for t in templates
            if is_candidate_valid(t, chosen, page_idx, pages)
        ]
        cur_mode = resolved_modes[page_idx]
        if cur_mode == "uniform":
            # v1 仕様そのままの一様シャッフル（完全互換）
            rng.shuffle(candidates)
        else:
            wmap = weight_maps[cur_mode]
            cand_weights = [wmap[c.tid] for c in candidates]
            candidates = weighted_order(candidates, cand_weights, rng)

        for cand in candidates:
            chosen.append(cand)
            if backtrack(page_idx + 1):
                return True
            chosen.pop()
        return False

    if not backtrack(0):
        raise RuntimeError(
            f"制約を満たす割り付けを引けませんでした (pages={pages}, seed={seed}, mode={genre_mode})"
        )
    return chosen


def verify_constraints(
    drawn: list[TemplateMeta],
    page_modes: list[str] | None = None,
    blocks: list[SequenceBlock] | None = None,
) -> dict[str, Any]:
    """引かれた列に対して全体制約（およびシーケンス・ブロック境界またぎ制約）を独立に機械チェックする。"""
    # 1. 型の近接反復なし（同じ型を3ページ以内に再び引かない: ページ差 > 3）
    repeat_violations: list[str] = []
    last_seen: dict[str, int] = {}
    for idx, t in enumerate(drawn, start=1):
        if t.tid in last_seen and (idx - last_seen[t.tid]) <= 3:
            repeat_violations.append(
                f"{t.tid} が P{last_seen[t.tid]} と P{idx} で反復（間隔 {idx - last_seen[t.tid]} ページ）"
            )
        last_seen[t.tid] = idx

    # 2. コマ数帯の3連続なし
    band_violations: list[str] = []
    for idx in range(2, len(drawn)):
        b0, b1, b2 = drawn[idx - 2].density_band, drawn[idx - 1].density_band, drawn[idx].density_band
        if b0 == b1 == b2:
            band_violations.append(f"P{idx - 1}〜P{idx + 1} が '{b0}' で3連続")

    # 3. 最終ページは最大コマ面積比50%以上
    final_page = drawn[-1]
    final_ok = final_page.max_panel_area_ratio >= 0.50 - 1e-9
    final_detail = (
        f"最終ページ P{len(drawn)} = {final_page.tid}（{final_page.name}）, "
        f"最大コマ面積比 概算 {final_page.max_panel_area_ratio * 100:.1f}% "
        f"({'>= 50.0%' if final_ok else '< 50.0%'})"
    )

    c1_ok = len(repeat_violations) == 0
    c2_ok = len(band_violations) == 0
    all_ok = c1_ok and c2_ok and final_ok

    checks: dict[str, Any] = {
        "no_repeat_within_3_pages": {
            "passed": c1_ok,
            "detail": "違反なし（同一型の最短間隔は4ページ以上、または重複なし）" if c1_ok else "; ".join(repeat_violations),
        },
        "no_3_consecutive_same_band": {
            "passed": c2_ok,
            "detail": "違反なし（密／中／開の3連続なし）" if c2_ok else "; ".join(band_violations),
        },
        "final_page_max_area_ge_50pct": {
            "passed": final_ok,
            "detail": final_detail,
        },
    }

    # 4. シーケンス整合チェック（指定時）
    if blocks is not None and page_modes is not None:
        expected_total = sum(b.count for b in blocks)
        seq_violations: list[str] = []
        if len(drawn) != expected_total:
            seq_violations.append(f"総ページ数不一致（期待 {expected_total} / 実際 {len(drawn)}）")
        if len(page_modes) != expected_total:
            seq_violations.append(f"モード列長不一致（期待 {expected_total} / 実際 {len(page_modes)}）")
        else:
            for b in blocks:
                actual_slice = page_modes[b.start_page - 1 : b.end_page]
                expected_slice = [b.mode] * b.count
                if actual_slice != expected_slice:
                    seq_violations.append(
                        f"ブロック{b.index}({b.token}, P{b.start_page:02d}〜P{b.end_page:02d}) のモード不一致"
                    )
        seq_ok = len(seq_violations) == 0
        seq_str = " ".join(b.token for b in blocks)
        checks["sequence_page_and_mode_match"] = {
            "passed": seq_ok,
            "detail": (
                f"シーケンス '{seq_str}' 通り全{expected_total}ページ・{len(blocks)}ブロックのモード割当を確認"
                if seq_ok
                else "; ".join(seq_violations)
            ),
        }
        all_ok = all_ok and seq_ok

        # 5. ブロック境界をまたぐ反復・コマ数帯3連続の明示チェック（2ブロック以上）
        if len(blocks) >= 2:
            boundaries = [b.end_page for b in blocks[:-1]]  # 1-indexed: boundary between b.end_page and b.end_page + 1
            boundary_violations: list[str] = []
            for b_end in boundaries:
                # 境界をまたぐ 3ページ以内の同一型反復
                for p1 in range(max(1, b_end - 2), b_end + 1):
                    for p2 in range(b_end + 1, min(len(drawn), p1 + 3) + 1):
                        if drawn[p1 - 1].tid == drawn[p2 - 1].tid:
                            boundary_violations.append(
                                f"境界 P{b_end:02d}|P{b_end + 1:02d} またぎ反復: "
                                f"{drawn[p1 - 1].tid} (P{p1:02d} & P{p2:02d}, 間隔{p2 - p1})"
                            )
                # 境界をまたぐ 3連続コマ数帯
                for p_start in range(max(1, b_end - 1), min(b_end, len(drawn) - 2) + 1):
                    if p_start + 2 > b_end:
                        b0 = drawn[p_start - 1].density_band
                        b1 = drawn[p_start].density_band
                        b2 = drawn[p_start + 1].density_band
                        if b0 == b1 == b2:
                            boundary_violations.append(
                                f"境界 P{b_end:02d}|P{b_end + 1:02d} またぎ帯3連続: "
                                f"P{p_start:02d}〜P{p_start + 2:02d} が '{b0}'"
                            )
            cb_ok = len(boundary_violations) == 0
            b_labels = ", ".join(f"P{b_end:02d}|P{b_end + 1:02d}" for b_end in boundaries)
            checks["cross_boundary_constraints"] = {
                "passed": cb_ok,
                "boundaries": boundaries,
                "detail": (
                    f"全{len(boundaries)}箇所のブロック境界（{b_labels}）をまたぐ近接反復・コマ数帯3連続なし"
                    if cb_ok
                    else "; ".join(boundary_violations)
                ),
            }
            all_ok = all_ok and cb_ok

    return {
        "passed": all_ok,
        "checks": checks,
    }


def verify_layout_spec_panel_guides(
    spec_path: Path,
    drawn: list[TemplateMeta],
    page_modes: list[str] | None = None,
    sequence_str: str | None = None,
) -> dict[str, Any]:
    """出力された layout_spec.md を独立に読み込み、全コマの形クラス・向く絵指示文およびモード併記を機械チェックする。"""
    text = spec_path.read_text(encoding="utf-8")
    detail_marker = "## ページ別割り付け詳細"
    if detail_marker not in text:
        return {
            "passed": False,
            "total_panels_expected": sum(t.panel_count for t in drawn),
            "total_panels_checked": 0,
            "detail": f"'{detail_marker}' セクションが見つかりません",
        }

    header_section, detail_section = text.split(detail_marker, 1)
    page_blocks = re.split(r"(?=^### ページ \d+（)", detail_section, flags=re.MULTILINE)
    page_blocks = [b for b in page_blocks if b.startswith("### ページ ")]

    violations: list[str] = []
    if sequence_str is not None and sequence_str not in header_section:
        violations.append(f"冒頭にシーケンス '{sequence_str}' の記載がありません")

    if len(page_blocks) != len(drawn):
        violations.append(
            f"ページ見出し数が不一致（期待 {len(drawn)} / 実際 {len(page_blocks)}）"
        )

    panel_line_re = re.compile(
        r"^\s*-\s*コマ([A-Z])（.+?｜収容：(1人のみ(?:（[^）]+）)?|2人可)）"
        r"(【(?:主★見せゴマ|★見せゴマ|副★)（[^）]+）】)?：\*\*(.+?)\*\*\s*—\s*(.+?)\s*$"
    )
    total_expected = sum(t.panel_count for t in drawn)
    total_checked = 0

    for idx, t in enumerate(drawn, start=1):
        if idx > len(page_blocks):
            violations.append(f"P{idx:02d} ({t.tid}) のページブロックが欠落")
            continue
        block = page_blocks[idx - 1]
        expected_letters = [p.letter for p in t.panels]
        largest_set = set(t.largest_panels)
        panel_map = {p.letter: p for p in t.panels}

        if page_modes is not None and idx <= len(page_modes):
            exp_mode = page_modes[idx - 1]
            exp_sym = MODE_TO_SYMBOL[exp_mode]
            if f"モード: {exp_sym}={exp_mode}" not in block.splitlines()[0]:
                violations.append(f"P{idx:02d}: ページ見出しにモード '{exp_sym}={exp_mode}' が併記されていません")
            if f"- **モード**: `{exp_mode}`" not in block:
                violations.append(f"P{idx:02d}: ページ詳細にモード '{exp_mode}' の記載がありません")

        found_letters: list[str] = []
        for line in block.splitlines():
            m = panel_line_re.match(line)
            if not m:
                continue
            letter, cap_raw, highlight_mark, shape_cls, guide_txt = (
                m.group(1),
                m.group(2),
                m.group(3),
                m.group(4),
                m.group(5),
            )
            found_letters.append(letter)
            total_checked += 1

            if shape_cls not in PANEL_SHAPE_GUIDES:
                violations.append(f"P{idx:02d} コマ{letter}: 未定義の形クラス '{shape_cls}'")
            elif guide_txt != PANEL_SHAPE_GUIDES[shape_cls]:
                violations.append(f"P{idx:02d} コマ{letter}: 形クラス '{shape_cls}' の指示文が仕様と不一致")

            if letter in panel_map:
                if shape_cls != panel_map[letter].shape_class:
                    violations.append(
                        f"P{idx:02d} コマ{letter}: 形クラス不一致（期待 {panel_map[letter].shape_class} / 実際 {shape_cls}）"
                    )
                if not cap_raw.startswith(panel_map[letter].capacity_label):
                    violations.append(
                        f"P{idx:02d} コマ{letter}: 収容上限不一致（期待 {panel_map[letter].capacity_label} / 実際 {cap_raw}）"
                    )
                has_highlight = bool(highlight_mark)
                should_highlight = letter in largest_set
                if has_highlight != should_highlight:
                    violations.append(
                        f"P{idx:02d} コマ{letter}: 見せゴマ併記の不一致（期待 {should_highlight} / 実際 {has_highlight}）"
                    )

        if found_letters != expected_letters:
            violations.append(
                f"P{idx:02d} ({t.tid}): コマ指示行の列挙不一致（期待 {expected_letters} / 実際 {found_letters}）"
            )

    passed = len(violations) == 0 and total_checked == total_expected
    mode_suffix = "・各ページモード併記" if page_modes is not None else ""
    return {
        "passed": passed,
        "total_panels_expected": total_expected,
        "total_panels_checked": total_checked,
        "detail": (
            f"全{len(drawn)}ページ・計{total_expected}コマすべてに形クラス・向く絵の指示文・収容上限・見せゴマ併記{mode_suffix}を確認"
            if passed
            else "; ".join(violations[:10])
        ),
    }


def verify_layout_spec_v2(
    spec_path: Path,
    drawn: list[TemplateMeta],
    blocks: list[SequenceBlock],
    page_modes: list[str],
) -> dict[str, Any]:
    """仕様v2の5点（収容注釈・★位置/副★・役割ラベル/見せないフラグ・固定テーブル3点・見開きペア）を独立検証する。"""
    text = spec_path.read_text(encoding="utf-8")
    detail_marker = "## ページ別割り付け詳細"
    if detail_marker not in text:
        return {
            "passed": False,
            "detail": f"'{detail_marker}' セクションが見つかりません",
        }

    header_section, detail_section = text.split(detail_marker, 1)
    violations: list[str] = []

    # 1. 固定テーブル3点の雛形が冒頭にあること
    fixed_marker = "## 固定設定テーブル（雛形・下書き側で記入）"
    summary_marker = "## 一覧表"
    if fixed_marker not in header_section:
        violations.append("冒頭に固定設定テーブル（雛形）セクションがありません")
    else:
        if summary_marker in header_section and header_section.index(fixed_marker) > header_section.index(summary_marker):
            violations.append("固定設定テーブル（雛形）が一覧表より後ろにあります（冒頭に配置してください）")
        for req_label in ("光源・部屋の固定", "関係性・許可の取り方", "服装遷移テーブル"):
            if req_label not in header_section:
                violations.append(f"固定設定テーブルに '{req_label}' がありません")
        fixed_block = (
            header_section.split(fixed_marker, 1)[1].split(summary_marker, 1)[0]
            if summary_marker in header_section
            else header_section.split(fixed_marker, 1)[1]
        )
        for p_no in range(1, len(drawn) + 1):
            if f"| P{p_no:02d} |" not in fixed_block:
                violations.append(f"服装遷移テーブルに P{p_no:02d} の行がありません")

    # 2. 見開きペア注釈セクションの確認
    spread_marker = "## 見開きペアの熱量並び（注釈のみ・抽選制約なし）"
    spreads, _ = build_spread_pairs(drawn, page_modes)
    if spread_marker not in header_section:
        violations.append("見開きペアの熱量並び注釈セクションがありません")
    else:
        spread_block = header_section.split(spread_marker, 1)[1]
        for sp in spreads:
            if sp["label"] not in spread_block:
                violations.append(f"見開きペア表に '{sp['label']}' がありません")

    # 3. ページ別の★位置/副★・役割ラベル・見せないフラグ・全コマ収容注釈・見開き注釈
    page_blocks = re.split(r"(?=^### ページ \d+（)", detail_section, flags=re.MULTILINE)
    page_blocks = [b for b in page_blocks if b.startswith("### ページ ")]
    if len(page_blocks) != len(drawn):
        violations.append(f"ページ見出し数不一致（期待 {len(drawn)} / 実際 {len(page_blocks)}）")

    panel_cap_re = re.compile(r"^\s*-\s*コマ([A-Z])（.+?｜収容：(1人のみ(?:（[^）]+）)?|2人可)）")
    total_panels_checked = 0
    pages_with_star_pos = 0
    pages_with_role_label = 0
    no_show_flag_pages = 0

    for idx, t in enumerate(drawn, start=1):
        if idx > len(page_blocks):
            continue
        block = page_blocks[idx - 1]
        expected_star_summary = format_page_star_summary(t)

        # ★位置注釈と副★の区別
        if f"- **見せゴマ（★位置）**: {expected_star_summary}" in block:
            pages_with_star_pos += 1
        else:
            violations.append(f"P{idx:02d}: ★位置注釈 '{expected_star_summary}' が見つかりません")

        if len(t.largest_panels) >= 2:
            if "主★" not in block or "副★" not in block:
                violations.append(f"P{idx:02d} ({t.tid}): 同率最大★があるのに主★／副★の区別がありません")

        # 役割ラベル欄（全ページ・4候補提示）
        role_info = compute_page_role_and_flag(idx, t, blocks)
        role_lines = [ln for ln in block.splitlines() if ln.startswith("- **大ゴマ役割ラベル**:")]
        if role_lines and LARGE_PANEL_ROLE_CANDIDATES_STR in role_lines[0]:
            pages_with_role_label += 1
            for sl in role_info["slots"]:
                if f"コマ{sl['panel']}（{sl['star_tag']}）:" not in role_lines[0]:
                    violations.append(f"P{idx:02d}: 役割ラベル欄に コマ{sl['panel']} のスロットがありません")
        else:
            violations.append(f"P{idx:02d}: 大ゴマ役割ラベル欄（4分類候補付き）がありません")

        # 見せないフラグ欄（Eブロック最終ページの1つ前）
        has_no_show_line = "- **見せないフラグ（山の直前候補）**:" in block
        if role_info["no_show_flag_candidate"]:
            if has_no_show_line:
                no_show_flag_pages += 1
            else:
                violations.append(f"P{idx:02d}: Eブロック最終ページ直前なのに見せないフラグ欄がありません")
        elif has_no_show_line:
            violations.append(f"P{idx:02d}: Eブロック最終ページ直前以外に見せないフラグ欄が出ています")

        # 見開きペア注釈（各ページ）
        if "- **見開きペア（注釈のみ）**:" not in block:
            violations.append(f"P{idx:02d}: 見開きペア注釈がありません")

        # 全コマ収容注釈
        pmap = {p.letter: p for p in t.panels}
        found_cap_letters: list[str] = []
        for ln in block.splitlines():
            m = panel_cap_re.match(ln)
            if not m:
                continue
            ltr, cap_txt = m.group(1), m.group(2)
            found_cap_letters.append(ltr)
            total_panels_checked += 1
            if ltr in pmap and not cap_txt.startswith(pmap[ltr].capacity_label):
                violations.append(
                    f"P{idx:02d} コマ{ltr}: 収容注釈不一致（期待 {pmap[ltr].capacity_label} / 実際 {cap_txt}）"
                )
        if found_cap_letters != [p.letter for p in t.panels]:
            violations.append(f"P{idx:02d}: 収容注釈のコマ列挙が不一致")

    total_expected_panels = sum(t.panel_count for t in drawn)
    passed = (
        len(violations) == 0
        and total_panels_checked == total_expected_panels
        and pages_with_star_pos == len(drawn)
        and pages_with_role_label == len(drawn)
    )
    return {
        "passed": passed,
        "total_panels_with_capacity": total_panels_checked,
        "pages_with_star_position": pages_with_star_pos,
        "pages_with_role_label": pages_with_role_label,
        "no_show_flag_pages": no_show_flag_pages,
        "spread_entries": len(spreads),
        "detail": (
            f"固定テーブル3点・見開きペア{len(spreads)}件・全{len(drawn)}Pの★位置/役割ラベル"
            f"（見せないフラグ{no_show_flag_pages}P）・全{total_expected_panels}コマの収容注釈を確認"
            if passed
            else "; ".join(violations[:10])
        ),
    }


# ==============================================================================
# サムネイル生成（PNG base64 または SVG 概形）
# ==============================================================================

def find_template_png(templates_dir: Path | None, tid: str) -> Path | None:
    if templates_dir is None:
        return None
    for name in (f"template_{tid}.png", f"{tid}.png"):
        p = templates_dir / name
        if p.is_file():
            return p
    return None


def render_thumbnail_svg(t: TemplateMeta, W: int, H: int) -> str:
    """仕様の幾何情報からコマ割り概形 SVG を生成する。"""
    largest_set = set(t.largest_panels)
    elems: list[str] = []
    # ページ枠の薄いガイド（断ち切り型で外枠が抜ける位置を視認しやすくする）
    elems.append(
        f'<rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff" '
        f'stroke="#cbd5e1" stroke-width="6" stroke-dasharray="18,14"/>'
    )

    # z_index 昇順に描画（インセットが土台の上に重なるように）
    for p in sorted(t.panels, key=lambda x: x.z_index):
        fill = "#fff7ed" if p.letter in largest_set else "#ffffff"
        if p.shape == "rect":
            x, y, w, h = p.coords
            elems.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" '
                f'fill="{fill}" stroke="#111827" stroke-width="10"/>'
            )
        elif p.shape == "bleed_rect":
            x, y, w, h = p.coords
            elems.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" '
                f'fill="{fill}" stroke="none"/>'
            )
            edges = {
                "top": (x, y, x + w, y),
                "bottom": (x, y + h, x + w, y + h),
                "left": (x, y, x, y + h),
                "right": (x + w, y, x + w, y + h),
            }
            for edge_name, (x1, y1, x2, y2) in edges.items():
                if edge_name not in p.bleed_open_edges:
                    elems.append(
                        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                        f'stroke="#111827" stroke-width="10"/>'
                    )
        elif p.shape == "poly":
            pts_str = " ".join(f"{px},{py}" for px, py in p.coords)
            elems.append(
                f'<polygon points="{pts_str}" fill="{fill}" '
                f'stroke="#111827" stroke-width="10" stroke-linejoin="miter"/>'
            )

        lx, ly = p.label_pos
        label_color = "#c2410c" if p.letter in largest_set else "#6b7280"
        elems.append(
            f'<text x="{lx + 8}" y="{ly + 72}" font-family="sans-serif" '
            f'font-size="74" font-weight="700" fill="{label_color}">{html.escape(p.letter)}</text>'
        )

    return (
        f'<svg class="thumb-svg" viewBox="-8 -8 {W + 16} {H + 16}" '
        f'role="img" aria-label="{html.escape(t.tid)} {html.escape(t.name)}">'
        + "".join(elems)
        + "</svg>"
    )


def render_thumbnail_html(t: TemplateMeta, templates_dir: Path | None, W: int, H: int) -> tuple[str, str]:
    """サムネイルHTMLと使用モード('png_base64' | 'svg_approx')を返す。"""
    png_path = find_template_png(templates_dir, t.tid)
    if png_path is not None:
        b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
        img_tag = (
            f'<img class="thumb-img" src="data:image/png;base64,{b64}" '
            f'alt="{html.escape(t.tid)} {html.escape(t.name)}"/>'
        )
        return img_tag, "png_base64"
    return render_thumbnail_svg(t, W, H), "svg_approx"


# ==============================================================================
# 下部グラフ SVG（熱量カーブ折れ線 ＋ コマ数棒グラフ）
# ==============================================================================

def render_summary_chart_svg(
    drawn: list[TemplateMeta],
    blocks: list[SequenceBlock],
    page_modes: list[str],
) -> str:
    n = len(drawn)
    pad_left = 72
    pad_right = 72
    pad_top = 68
    pad_bottom = 84
    slot_w = max(56, min(92, int(900 / max(1, n))))
    plot_w = max(520, slot_w * n)
    plot_h = 260
    svg_w = pad_left + plot_w + pad_right
    svg_h = pad_top + plot_h + pad_bottom
    col_w = plot_w / float(n)
    base_y = pad_top + plot_h

    max_panels_axis = max(8, max(t.panel_count for t in drawn))
    # 軸を見やすく偶数に揃える
    if max_panels_axis % 2 == 1:
        max_panels_axis += 1

    elems: list[str] = []
    elems.append(f'<rect x="0" y="0" width="{svg_w}" height="{svg_h}" fill="#ffffff" rx="8"/>')

    # 背景のモード帯（ブロック区間ごとに色分け）＋上部のブロック見出し帯
    for blk in blocks:
        st = MODE_VISUAL_STYLES[blk.mode]
        bx = pad_left + (blk.start_page - 1) * col_w
        bw = blk.count * col_w
        elems.append(
            f'<rect class="mode-band mode-band-{html.escape(blk.mode)}" '
            f'data-block="{html.escape(blk.token)}" '
            f'x="{bx:.1f}" y="{pad_top}" width="{bw:.1f}" height="{plot_h}" '
            f'fill="{st["band_fill"]}" fill-opacity="{st["band_opacity"]}"/>'
        )
        elems.append(
            f'<rect class="mode-band-header mode-band-{html.escape(blk.mode)}" '
            f'x="{bx + 1.0:.1f}" y="{pad_top - 26}" width="{max(2.0, bw - 2.0):.1f}" height="20" '
            f'fill="{st["header_fill"]}" stroke="{st["header_stroke"]}" stroke-width="1" rx="3"/>'
        )
        elems.append(
            f'<text x="{bx + bw / 2.0:.1f}" y="{pad_top - 12}" text-anchor="middle" '
            f'font-size="11" font-weight="700" fill="{st["text"]}">{html.escape(blk.token)}</text>'
        )
        if blk.index > 1:
            elems.append(
                f'<line x1="{bx:.1f}" y1="{pad_top}" x2="{bx:.1f}" y2="{base_y}" '
                f'stroke="#64748b" stroke-width="1.2" stroke-dasharray="4,3"/>'
            )

    # 水平グリッド線（熱量 1〜5 基準）
    for lvl in range(1, 6):
        y = pad_top + plot_h - (lvl / 5.0) * plot_h
        elems.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{pad_left + plot_w}" y2="{y:.1f}" '
            f'stroke="#cbd5e1" stroke-width="1" stroke-dasharray="4,4"/>'
        )
        elems.append(
            f'<text x="{pad_left - 12}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="12" fill="#c2410c" font-weight="600">{lvl}</text>'
        )

    # ベースライン (0) と左右軸
    elems.append(
        f'<line x1="{pad_left}" y1="{base_y}" x2="{pad_left + plot_w}" y2="{base_y}" '
        f'stroke="#94a3b8" stroke-width="1.5"/>'
    )
    elems.append(
        f'<line x1="{pad_left}" y1="{pad_top}" x2="{pad_left}" y2="{base_y}" '
        f'stroke="#94a3b8" stroke-width="1.2"/>'
    )
    elems.append(
        f'<line x1="{pad_left + plot_w}" y1="{pad_top}" x2="{pad_left + plot_w}" y2="{base_y}" '
        f'stroke="#94a3b8" stroke-width="1.2"/>'
    )

    # 右軸目盛（コマ数 0 .. max_panels_axis）
    for pv in range(0, max_panels_axis + 1, 2):
        y = pad_top + plot_h - (pv / float(max_panels_axis)) * plot_h
        elems.append(
            f'<text x="{pad_left + plot_w + 12}" y="{y + 4:.1f}" text-anchor="start" '
            f'font-size="12" fill="#2563eb" font-weight="600">{pv}</text>'
        )

    # 軸タイトル
    elems.append(
        f'<text x="18" y="{pad_top + plot_h / 2:.1f}" text-anchor="middle" '
        f'transform="rotate(-90 18 {pad_top + plot_h / 2:.1f})" '
        f'font-size="12" fill="#c2410c" font-weight="700">熱量目安 (1〜5)</text>'
    )
    elems.append(
        f'<text x="{svg_w - 18}" y="{pad_top + plot_h / 2:.1f}" text-anchor="middle" '
        f'transform="rotate(90 {svg_w - 18} {pad_top + plot_h / 2:.1f})" '
        f'font-size="12" fill="#2563eb" font-weight="700">コマ数</text>'
    )

    # 棒グラフ（コマ数）と折れ線座標（熱量）
    line_pts: list[tuple[float, float, int]] = []
    bar_w = max(16, int(col_w * 0.44))
    for i, t in enumerate(drawn):
        cx = pad_left + (i + 0.5) * col_w
        pm = page_modes[i]
        pm_st = MODE_VISUAL_STYLES[pm]
        # 棒グラフ
        bar_h = (t.panel_count / float(max_panels_axis)) * plot_h
        by = base_y - bar_h
        elems.append(
            f'<rect x="{cx - bar_w / 2:.1f}" y="{by:.1f}" width="{bar_w}" height="{bar_h:.1f}" '
            f'fill="#93c5fd" fill-opacity="0.78" stroke="#3b82f6" stroke-width="1" rx="3"/>'
        )
        elems.append(
            f'<text x="{cx:.1f}" y="{base_y - 6:.1f}" text-anchor="middle" '
            f'font-size="11" fill="#1e3a8a" font-weight="700">{t.panel_count}</text>'
        )

        # 折れ線点（熱量）
        ey = pad_top + plot_h - (t.energy_level / 5.0) * plot_h
        line_pts.append((cx, ey, t.energy_level))

        # X軸ラベル（ページ番号＋型番＋コマ数帯＋モード記号）
        elems.append(
            f'<text x="{cx:.1f}" y="{base_y + 18}" text-anchor="middle" '
            f'font-size="12" fill="#0f172a" font-weight="700">P{i + 1}</text>'
        )
        elems.append(
            f'<text x="{cx:.1f}" y="{base_y + 34}" text-anchor="middle" '
            f'font-size="10.5" fill="#475569">{html.escape(t.tid)}</text>'
        )
        elems.append(
            f'<text x="{cx:.1f}" y="{base_y + 49}" text-anchor="middle" '
            f'font-size="10.5" fill="#64748b">[{html.escape(t.density_band)}]</text>'
        )
        elems.append(
            f'<text x="{cx:.1f}" y="{base_y + 65}" text-anchor="middle" '
            f'font-size="10.5" fill="{pm_st["text"]}" font-weight="700">{html.escape(pm_st["symbol"])}</text>'
        )

    # 熱量折れ線
    if len(line_pts) >= 2:
        pts_attr = " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in line_pts)
        elems.append(
            f'<polyline points="{pts_attr}" fill="none" stroke="#ea580c" '
            f'stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>'
        )
    for x, y, lvl in line_pts:
        elems.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5.5" fill="#ea580c" stroke="#ffffff" stroke-width="2"/>'
        )
        elems.append(
            f'<text x="{x:.1f}" y="{y - 11:.1f}" text-anchor="middle" '
            f'font-size="11.5" fill="#c2410c" font-weight="700">{lvl}</text>'
        )

    # 凡例（コマ数棒・熱量折れ線・モード背景帯）
    legend_y = 20
    elems.append(
        f'<rect x="{pad_left}" y="{legend_y - 10}" width="13" height="11" '
        f'fill="#93c5fd" stroke="#3b82f6" stroke-width="1" rx="2"/>'
    )
    elems.append(
        f'<text x="{pad_left + 18}" y="{legend_y}" font-size="11.5" fill="#1e293b">コマ数(棒)</text>'
    )
    elems.append(
        f'<line x1="{pad_left + 92}" y1="{legend_y - 4}" x2="{pad_left + 114}" y2="{legend_y - 4}" '
        f'stroke="#ea580c" stroke-width="3"/>'
    )
    elems.append(
        f'<circle cx="{pad_left + 103}" cy="{legend_y - 4}" r="3.8" fill="#ea580c"/>'
    )
    elems.append(
        f'<text x="{pad_left + 120}" y="{legend_y}" font-size="11.5" fill="#1e293b">熱量1〜5(線)</text>'
    )
    swatch_x = pad_left + 216
    for mode_key in ("nichijou", "ero", "uniform"):
        st = MODE_VISUAL_STYLES[mode_key]
        elems.append(
            f'<rect x="{swatch_x}" y="{legend_y - 10}" width="13" height="11" '
            f'fill="{st["header_fill"]}" stroke="{st["header_stroke"]}" stroke-width="1" rx="2"/>'
        )
        elems.append(
            f'<text x="{swatch_x + 17}" y="{legend_y}" font-size="11.5" fill="{st["text"]}" '
            f'font-weight="600">{st["symbol"]}:{st["short"]}</text>'
        )
        swatch_x += 66

    return (
        f'<svg class="chart-svg" viewBox="0 0 {svg_w} {svg_h}" '
        f'width="100%" role="img" aria-label="全ページの熱量カーブとコマ数・モード帯のグラフ">'
        + "".join(elems)
        + "</svg>"
    )


# ==============================================================================
# 3ファイル出力（board.html / layout_spec.md / draw_log.json）
# ==============================================================================

def write_board_html(
    out_path: Path,
    drawn: list[TemplateMeta],
    seed: int,
    genre_mode: str,
    blocks: list[SequenceBlock],
    page_modes: list[str],
    sequence_str: str | None,
    templates_dir: Path | None,
    W: int,
    H: int,
    check_res: dict[str, Any],
    generated_at: str,
) -> str:
    """board.html を生成して書き込み、実際に使われたサムネイルモードを返す。"""
    cards_html: list[str] = []
    modes_used: set[str] = set()

    for page_no, t in enumerate(drawn, start=1):
        thumb_html, mode = render_thumbnail_html(t, templates_dir, W, H)
        modes_used.add(mode)
        pm = page_modes[page_no - 1]
        blk = page_block_for(page_no, blocks)
        pm_sym = MODE_TO_SYMBOL[pm]
        pm_label = GENRE_MODES[pm]["label"]
        band_cls = {"密": "band-dense", "中": "band-mid", "開": "band-open"}[t.density_band]
        final_badge = '<span class="badge badge-final">最終P条件対象</span>' if page_no == len(drawn) else ""
        approx_tag = "カスタム概算" if t.is_custom_render else "仕様概算"
        largest_str = "・".join(t.largest_panels)
        dots_filled = "●" * t.energy_level
        dots_empty = "○" * (5 - t.energy_level)
        tags_html = "".join(
            f'<span class="tag-chip">{html.escape(tg)}</span>' for tg in t.tags
        )

        cards_html.append(f"""
        <article class="card" data-mode="{html.escape(pm)}" data-block="{html.escape(blk.token)}">
          <div class="card-head">
            <div class="page-head-left">
              <span class="page-no">P{page_no:02d}</span>
              <span class="mode-pill mode-{html.escape(pm)}" title="{html.escape(pm_sym)}: {html.escape(pm_label)} / ブロック{blk.index} ({html.escape(blk.token)})">{html.escape(pm_sym)}</span>
            </div>
            <div class="badges">
              <span class="badge {band_cls}">{html.escape(t.density_band)}</span>
              {final_badge}
            </div>
          </div>
          <div class="thumb-wrap">
            {thumb_html}
          </div>
          <div class="card-body">
            <div class="tpl-title">
              <span class="tpl-id">{html.escape(t.tid)}</span>
              <span class="tpl-name">{html.escape(t.name)}</span>
            </div>
            <div class="meta-row">
              <span>コマ数: <strong>{t.panel_count}</strong></span>
              <span>最大比: <strong>約{t.max_panel_area_ratio * 100:.0f}%</strong> <small>({approx_tag})</small></span>
            </div>
            <div class="meta-row">
              <span>見せゴマ候補: <strong>{html.escape(largest_str)}</strong></span>
            </div>
            <div class="tag-row" aria-label="分類タグ">{tags_html}</div>
            <div class="energy-row" title="{html.escape(ENERGY_NOTE)}">
              <span class="energy-label">熱量目安</span>
              <span class="energy-dots"><span class="dot-on">{dots_filled}</span><span class="dot-off">{dots_empty}</span></span>
              <span class="energy-num">{t.energy_level}/5</span>
            </div>
          </div>
        </article>""")

    if modes_used == {"png_base64"}:
        thumb_mode_label = "PNG埋め込み（base64）"
        overall_mode = "png_base64"
    elif modes_used == {"svg_approx"}:
        thumb_mode_label = "SVG概形モード（PNG無し）"
        overall_mode = "svg_approx"
    else:
        thumb_mode_label = "PNG埋め込み＋SVG概形フォールバック混在"
        overall_mode = "mixed"

    chart_svg = render_summary_chart_svg(drawn, blocks, page_modes)
    status_cls = "status-pass" if check_res["passed"] else "status-fail"
    status_txt = "PASS" if check_res["passed"] else "FAIL"

    if sequence_str is not None:
        title_mode_part = f"seq={sequence_str}"
        seq_chips = "".join(
            f'<span class="seq-chip mode-{html.escape(b.mode)}" '
            f'title="ブロック{b.index}: {html.escape(GENRE_MODES[b.mode]["label"])} (P{b.start_page:02d}〜P{b.end_page:02d})">'
            f'{html.escape(b.token)}</span>'
            for b in blocks
        )
        summary_mode_html = f'<span>モードシーケンス: <span class="seq-bar">{seq_chips}</span></span>'
        seen_modes: list[str] = []
        for b in blocks:
            if b.mode not in seen_modes:
                seen_modes.append(b.mode)
        mode_notice_lines = [f"<div>※ {html.escape(SEQUENCE_NOTE)}</div>"]
        for m in seen_modes:
            mi = GENRE_MODES[m]
            mode_notice_lines.append(
                f"<div>※ モード方針（{MODE_TO_SYMBOL[m]} = {html.escape(mi['label'])}）: {html.escape(mi['desc'])}</div>"
            )
        mode_notice_html = "\n      ".join(mode_notice_lines)
    else:
        mode_info = GENRE_MODES[genre_mode]
        mode_badge_cls = f"mode-{genre_mode}"
        title_mode_part = f"mode={genre_mode}"
        summary_mode_html = (
            f'<span>ジャンルモード: <span class="mode-badge {mode_badge_cls}">'
            f'{html.escape(mode_info["label"])}</span></span>'
        )
        mode_notice_html = (
            f'<div>※ モード方針（{html.escape(mode_info["label"])}）: {html.escape(mode_info["desc"])}</div>'
        )

    html_doc = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>ランダムコマ割り設計盤（{len(drawn)}P / {html.escape(title_mode_part)} / seed={seed}）</title>
<style>
  :root {{
    --bg: #f8fafc;
    --card: #ffffff;
    --border: #e2e8f0;
    --ink: #0f172a;
    --muted: #475569;
    --accent: #ea580c;
    --blue: #2563eb;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 24px;
    background: var(--bg);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Hiragino Kaku Gothic ProN", "Noto Sans JP", Meiryo, sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1280px; margin: 0 auto; }}
  header {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 22px;
    margin-bottom: 20px;
  }}
  h1 {{ margin: 0 0 8px 0; font-size: 1.45rem; }}
  .summary-bar {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px 20px;
    font-size: 0.92rem;
    color: var(--muted);
    margin-bottom: 10px;
    align-items: center;
  }}
  .mode-badge {{
    display: inline-block;
    font-weight: 700;
    padding: 2px 10px;
    border-radius: 999px;
    font-size: 0.84rem;
  }}
  .seq-bar {{
    display: inline-flex;
    flex-wrap: wrap;
    gap: 4px;
    vertical-align: middle;
  }}
  .seq-chip {{
    display: inline-block;
    font-weight: 700;
    padding: 1px 8px;
    border-radius: 6px;
    font-size: 0.82rem;
    border: 1px solid rgba(15, 23, 42, 0.08);
  }}
  .mode-pill {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 20px;
    height: 20px;
    padding: 0 5px;
    border-radius: 4px;
    font-size: 0.72rem;
    font-weight: 800;
    letter-spacing: 0.02em;
    border: 1px solid rgba(15, 23, 42, 0.1);
  }}
  .mode-uniform {{ background: #e2e8f0; color: #1e293b; }}
  .mode-ero {{ background: #fce7f3; color: #9d174d; }}
  .mode-nichijou {{ background: #e0f2fe; color: #0369a1; }}
  .notice {{
    font-size: 0.84rem;
    color: #334155;
    background: #f1f5f9;
    border-left: 4px solid #64748b;
    padding: 8px 12px;
    border-radius: 4px;
    margin-top: 8px;
  }}
  .status-pass {{
    display: inline-block;
    background: #dcfce7;
    color: #166534;
    font-weight: 700;
    padding: 1px 8px;
    border-radius: 999px;
    font-size: 0.82rem;
  }}
  .status-fail {{
    display: inline-block;
    background: #fee2e2;
    color: #991b1b;
    font-weight: 700;
    padding: 1px 8px;
    border-radius: 999px;
    font-size: 0.82rem;
  }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
    gap: 16px;
    margin-bottom: 26px;
  }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px;
    display: flex;
    flex-direction: column;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }}
  .card-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 8px;
  }}
  .page-head-left {{
    display: flex;
    align-items: center;
    gap: 6px;
  }}
  .page-no {{
    font-weight: 800;
    font-size: 1.05rem;
    color: var(--ink);
  }}
  .badges {{ display: flex; gap: 4px; align-items: center; }}
  .badge {{
    font-size: 0.74rem;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 999px;
  }}
  .band-dense {{ background: #dbeafe; color: #1d4ed8; }}
  .band-mid {{ background: #e2e8f0; color: #334155; }}
  .band-open {{ background: #ffedd5; color: #c2410c; }}
  .badge-final {{ background: #fef3c7; color: #92400e; }}
  .thumb-wrap {{
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    padding: 8px;
    display: flex;
    justify-content: center;
    align-items: center;
    margin-bottom: 10px;
  }}
  .thumb-svg, .thumb-img {{
    width: 100%;
    max-width: 170px;
    height: auto;
    display: block;
  }}
  .card-body {{ font-size: 0.86rem; display: flex; flex-direction: column; gap: 5px; }}
  .tpl-title {{ font-weight: 700; font-size: 0.92rem; }}
  .tpl-id {{
    display: inline-block;
    background: #0f172a;
    color: #ffffff;
    border-radius: 4px;
    padding: 1px 6px;
    margin-right: 5px;
    font-size: 0.8rem;
  }}
  .meta-row {{
    display: flex;
    justify-content: space-between;
    gap: 6px;
    color: var(--muted);
    font-size: 0.82rem;
  }}
  .tag-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-top: 2px;
  }}
  .tag-chip {{
    font-size: 0.72rem;
    color: #475569;
    background: #f1f5f9;
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    padding: 0 5px;
  }}
  .energy-row {{
    margin-top: 4px;
    padding-top: 6px;
    border-top: 1px dashed var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
  }}
  .energy-label {{ font-size: 0.8rem; color: var(--muted); }}
  .energy-dots {{ font-size: 1.05rem; letter-spacing: 2px; }}
  .dot-on {{ color: var(--accent); }}
  .dot-off {{ color: #cbd5e1; }}
  .energy-num {{ font-weight: 700; font-size: 0.82rem; color: var(--accent); }}
  .chart-section {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 22px;
  }}
  .chart-section h2 {{ margin: 0 0 10px 0; font-size: 1.15rem; }}
  .chart-svg {{ max-width: 100%; height: auto; display: block; }}
  .footnote {{ font-size: 0.8rem; color: var(--muted); margin-top: 10px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>ランダムコマ割り設計盤</h1>
    <div class="summary-bar">
      {summary_mode_html}
      <span>ページ数: <strong>{len(drawn)}</strong></span>
      <span>シード: <strong>{seed}</strong></span>
      <span>サムネイル: <strong>{html.escape(thumb_mode_label)}</strong></span>
      <span>制約チェック: <span class="{status_cls}">{status_txt}</span></span>
      <span>生成日時: {html.escape(generated_at)}</span>
    </div>
    <div class="notice">
      {mode_notice_html}
      <div>※ {html.escape(MODE_WEIGHT_NOTE)}</div>
      <div>※ {html.escape(AREA_RATIO_NOTE)}</div>
      <div>※ {html.escape(ENERGY_NOTE)}</div>
    </div>
  </header>

  <section class="grid" aria-label="ページ別コマ割りカード">
    {"".join(cards_html)}
  </section>

  <section class="chart-section" aria-label="全ページ熱量・コマ数グラフ">
    <h2>全ページ推移：熱量カーブ（折れ線）・コマ数（棒）・モード帯（背景）</h2>
    {chart_svg}
    <p class="footnote">
      ※ {html.escape(ENERGY_NOTE)}（算出式: {html.escape(ENERGY_FORMULA_DESC)}）<br/>
      ※ グラフ背景の色分け帯と上部ラベル（N=nichijou / E=ero / U=uniform）は各ページの抽選モード区間を、グラフ下の [密/中/開] はコマ数帯（密＝6以上／中＝3〜5／開＝2以下）を示します。
    </p>
  </section>
</div>
</body>
</html>
"""
    out_path.write_text(html_doc, encoding="utf-8")
    return overall_mode


def write_layout_spec_md(
    out_path: Path,
    drawn: list[TemplateMeta],
    seed: int,
    genre_mode: str,
    blocks: list[SequenceBlock],
    page_modes: list[str],
    sequence_str: str | None,
    thumb_mode: str,
    check_res: dict[str, Any],
) -> None:
    """Grok へ渡す割り付け表 layout_spec.md を出力する。"""
    effective_seq = " ".join(b.token for b in blocks)
    block_summary = " → ".join(
        f"ブロック{b.index}: `{b.token}`（{b.mode} / P{b.start_page:02d}〜P{b.end_page:02d}）"
        for b in blocks
    )

    if sequence_str is not None:
        title_line = f"# ランダムコマ割り仕様表（全{len(drawn)}ページ / sequence={sequence_str} / seed={seed}）"
        seen_modes: list[str] = []
        for b in blocks:
            if b.mode not in seen_modes:
                seen_modes.append(b.mode)
        used_mode_desc = " ／ ".join(
            f"{MODE_TO_SYMBOL[m]}={m}（{GENRE_MODES[m]['label']}）" for m in seen_modes
        )
        mode_header_lines = [
            f"- **モードシーケンス**: `{sequence_str}`（{block_summary}）",
            f"- **使用モード**: {used_mode_desc}",
            f"- **シーケンスについての注記**: {SEQUENCE_NOTE}",
        ]
    else:
        mode_info = GENRE_MODES[genre_mode]
        title_line = f"# ランダムコマ割り仕様表（全{len(drawn)}ページ / mode={genre_mode} / seed={seed}）"
        mode_header_lines = [
            f"- **ジャンルモード**: `{genre_mode}` ｜ {mode_info['label']}（{mode_info['desc']}）",
            f"- **モードシーケンス**: `{effective_seq}`（単一モード指定）",
        ]

    spreads, spread_page_notes = build_spread_pairs(drawn, page_modes)

    lines: list[str] = [
        title_line,
        "",
        "この割り付け表は、テンプレート50種（T01〜T50）から最低限の制約付きでランダムに引いたページ構成です。",
        "各ページの読み順は日本の漫画の標準（右→左、上→下）で `A・B・C…` としています。",
        "",
        *mode_header_lines,
        f"- **分類タグ・モード重みについての注記**: {MODE_WEIGHT_NOTE}",
        f"- **面積比についての注記**: {AREA_RATIO_NOTE}",
        f"- **熱量についての注記**: {ENERGY_NOTE}",
        f"- **コマの形→向く絵の指示についての注記**: {PANEL_GUIDE_NOTE}（判定ルール：{PANEL_SHAPE_RULE_DESC}）",
        f"- **コマ収容上限についての注記**: {PANEL_CAPACITY_NOTE}（判定ルール：{PANEL_CAPACITY_RULE_DESC}）",
        f"- **★位置注釈についての注記**: {STAR_POSITION_NOTE}",
        f"- **大ゴマ役割ラベル・見せないフラグについての注記**: {LARGE_PANEL_ROLE_NOTE}",
        f"- **見開きペアについての注記**: {SPREAD_PAIR_NOTE}",
        f"- **サムネイル出力モード**: `{thumb_mode}`",
        f"- **制約チェック**: {'PASS' if check_res['passed'] else 'FAIL'}",
        "",
        "## 固定設定テーブル（雛形・下書き側で記入）",
        "",
        "※ 以下3点は物語・下書き側で埋める空の雛形です（キット側は内容決定・抽選変更を行いません）。",
        "",
        "### 1. 光源・部屋の固定",
        "- **光源・部屋の固定**: `（ここに1行で記入｜例：八畳・行灯＋障子越しの月光）`",
        "",
        "### 2. 関係性・許可の取り方",
        "- **関係性・許可の取り方**: `（ここに1行で記入｜例：幼馴染・言葉で確かめてから触れる）`",
        "",
        "### 3. 服装遷移テーブル（ページ単位）",
        "",
        "| ページ | モード | キャラA（着衣状態） | キャラB（着衣状態） | 備考（着脱・乱れ・小物） |",
        "|---:|:---|:---|:---|:---|",
    ]

    for idx in range(1, len(drawn) + 1):
        pm = page_modes[idx - 1]
        sym = MODE_TO_SYMBOL[pm]
        lines.append(f"| P{idx:02d} | {sym} ({pm}) |  |  |  |")

    lines += [
        "",
        "## 一覧表",
        "",
        "| ページ | モード | 型番 | 型名 | 分類タグ（概算） | コマ数（帯） | 見せゴマ（★位置・概算） | 熱量目安 |",
        "|---:|:---|:---|:---|:---|---:|:---|:---|",
    ]

    for idx, t in enumerate(drawn, start=1):
        pm = page_modes[idx - 1]
        sym = MODE_TO_SYMBOL[pm]
        star_summary = format_page_star_summary(t)
        largest_txt = f"{star_summary}（約{t.max_panel_area_ratio * 100:.1f}%）"
        tags_txt = "・".join(t.tags)
        lines.append(
            f"| P{idx:02d} | {sym} ({pm}) | {t.tid} | {t.name} | {tags_txt} | {t.panel_count}（{t.density_band}） "
            f"| {largest_txt} | {energy_dots(t.energy_level)} ({t.energy_level}/5) |"
        )

    lines += [
        "",
        "## 見開きペアの熱量並び（注釈のみ・抽選制約なし）",
        "",
        "※ 奇数ページ＝溜め型／偶数ページ＝解放型の候補確認用です（抽選制約には未組込）。",
        "",
        "| 見開き | 右ページ（偶数＝解放型候補） | 左ページ（奇数＝溜め型候補） | 熱量の並び | 所見（注釈） |",
        "|:---|:---|:---|:---:|:---|",
    ]

    for sp in spreads:
        if sp["kind"] == "spread":
            lines.append(
                f"| {sp['label']} | {sp['right_summary']} | {sp['left_summary']} "
                f"| {sp['energy_sequence']} | {sp['note']} |"
            )
        elif sp["kind"] == "single_start":
            t1 = drawn[0]
            m1 = page_modes[0]
            lines.append(
                f"| {sp['label']} | — | P01 [{MODE_TO_SYMBOL[m1]}] {t1.tid} 熱量{t1.energy_level} "
                f"| {sp['energy_sequence']} | {sp['note']} |"
            )
        else:
            tn = drawn[-1]
            mn = page_modes[-1]
            lines.append(
                f"| {sp['label']} | P{len(drawn):02d} [{MODE_TO_SYMBOL[mn]}] {tn.tid} 熱量{tn.energy_level} | — "
                f"| {sp['energy_sequence']} | {sp['note']} |"
            )

    lines += ["", "## ページ別割り付け詳細", ""]

    for idx, t in enumerate(drawn, start=1):
        pm = page_modes[idx - 1]
        sym = MODE_TO_SYMBOL[pm]
        blk = page_block_for(idx, blocks)
        reading_letters = " → ".join(p.letter for p in t.panels)
        reading_detail = " → ".join(f"{p.letter}（{p.position_desc}）" for p in t.panels)
        star_summary = format_page_star_summary(t)
        tie_note = "（同率最大・主★／副★区別あり）" if len(t.largest_panels) > 1 else ""
        approx_kind = "カスタム描画仕様からの概算" if t.is_custom_render else "描画仕様からの概算"
        final_note = " ※最終ページ条件（最大コマ面積比50%以上）適用" if idx == len(drawn) else ""
        tags_join = "／".join(t.tags)
        draw_weight = calc_mode_weight(t, pm)
        role_info = compute_page_role_and_flag(idx, t, blocks)

        lines.append(f"### ページ {idx}（{t.tid} ｜ {t.name} ｜ モード: {sym}={pm}）{final_note}")
        lines.append(
            f"- **モード**: `{pm}`（記号: `{sym}` ｜ ブロック{blk.index}: `{blk.token}` P{blk.start_page:02d}〜P{blk.end_page:02d}）"
        )
        lines.append(f"- **型番・型名**: {t.tid} ｜ {t.name}")
        lines.append(f"- **用途**: {t.use}")
        lines.append(f"- **分類タグ（概算）**: {tags_join}（モード `{pm}` 抽選重み目安: {draw_weight}）")
        lines.append(f"- **コマ数**: {t.panel_count}コマ（コマ数帯：{t.density_band}）")
        lines.append(f"- **読み順**: {reading_letters}（詳細：{reading_detail}）")
        lines.append(
            f"- **見せゴマ（★位置）**: {star_summary}{tie_note} "
            f"（最大コマ面積比：約{t.max_panel_area_ratio * 100:.1f}%、{approx_kind}）"
        )
        slot_texts: list[str] = []
        for sl in role_info["slots"]:
            if sl["estimated_role"] is not None:
                val_txt = f"[ 推定：{sl['estimated_role']}（{sl['estimate_reason']}） ]"
            else:
                val_txt = "[ （空欄） ]"
            slot_texts.append(f"コマ{sl['panel']}（{sl['star_tag']}）: {val_txt}")
        lines.append(
            f"- **大ゴマ役割ラベル**: {' ／ '.join(slot_texts)} "
            f"｜候補：［{LARGE_PANEL_ROLE_CANDIDATES_STR}］"
        )
        if role_info["no_show_flag"] is not None:
            lines.append(
                f"- **見せないフラグ（山の直前候補）**: `[ 候補：{role_info['no_show_flag']} ]`"
            )
        lines.append(
            f"- **熱量の目安**: {energy_dots(t.energy_level)}（{t.energy_level} / 5、"
            f"機械的な目安であり設計判断ではない）"
        )
        lines.append(f"- **見開きペア（注釈のみ）**: {spread_page_notes[idx]}")
        lines.append("- **各コマの形と向く絵の指示（機械判定）**:")
        is_tie = len(t.largest_panels) > 1
        for p in t.panels:
            if p.shape_class == "細帯":
                size_meta = (
                    f"幅/高さ {p.aspect_ratio:.2f}・高さ比 約{p.height_ratio * 100:.1f}%・"
                    f"面積比 約{p.area_ratio_approx * 100:.1f}%"
                )
            else:
                size_meta = (
                    f"幅/高さ {p.aspect_ratio:.2f}・面積比 約{p.area_ratio_approx * 100:.1f}%"
                )
            cap_text = (
                f"収容：{p.capacity_label}（{p.capacity_note}）"
                if p.capacity_max_chars == 1
                else f"収容：{p.capacity_label}"
            )
            if p.letter == t.primary_star:
                pos_lbl = star_position_label(p, not is_tie)
                highlight = f"【主★見せゴマ（{pos_lbl}）】" if is_tie else f"【★見せゴマ（{pos_lbl}）】"
            elif p.letter in t.secondary_stars:
                pos_lbl = star_position_label(p, False)
                highlight = f"【副★（{pos_lbl}）】"
            else:
                highlight = ""
            lines.append(
                f"  - コマ{p.letter}（{p.position_desc}｜{size_meta}｜{cap_text}）{highlight}："
                f"**{p.shape_class}** — {p.shape_guide}"
            )
        if t.notes:
            lines.append(f"- **概算メモ**: {' / '.join(t.notes)}")
        lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_draw_log_json(
    out_path: Path,
    drawn: list[TemplateMeta],
    seed: int,
    genre_mode: str,
    blocks: list[SequenceBlock],
    page_modes: list[str],
    sequence_str: str | None,
    pages_arg_ignored: int | None,
    templates_dir: Path | None,
    thumb_mode: str,
    check_res: dict[str, Any],
    generated_at: str,
) -> None:
    """抽選ログ draw_log.json を出力する。"""
    effective_seq = " ".join(b.token for b in blocks)
    if sequence_str is not None:
        meta_genre_mode = "sequence"
        meta_genre_label = f"sequence（{sequence_str}）"
        meta_genre_desc = SEQUENCE_NOTE
    else:
        mode_info = GENRE_MODES[genre_mode]
        meta_genre_mode = genre_mode
        meta_genre_label = mode_info["label"]
        meta_genre_desc = mode_info["desc"]

    spreads, spread_page_notes = build_spread_pairs(drawn, page_modes)

    payload = {
        "meta": {
            "pages": len(drawn),
            "seed": seed,
            "mode_source": "sequence" if sequence_str is not None else "single",
            "genre_mode": meta_genre_mode,
            "genre_mode_label": meta_genre_label,
            "genre_mode_desc": meta_genre_desc,
            "sequence": sequence_str,
            "sequence_effective": effective_seq,
            "sequence_blocks": [
                {
                    "index": b.index,
                    "token": b.token,
                    "symbol": b.symbol,
                    "mode": b.mode,
                    "pages": b.count,
                    "start_page": b.start_page,
                    "end_page": b.end_page,
                }
                for b in blocks
            ],
            "pages_arg_ignored": pages_arg_ignored,
            "sequence_note": SEQUENCE_NOTE,
            "mode_weight_note": MODE_WEIGHT_NOTE,
            "thumbnail_mode": thumb_mode,
            "templates_dir": str(templates_dir) if templates_dir is not None else None,
            "generated_at": generated_at,
            "area_ratio_note": AREA_RATIO_NOTE,
            "energy_formula": ENERGY_FORMULA_DESC,
            "energy_note": ENERGY_NOTE,
            "panel_guide_rule": PANEL_SHAPE_RULE_DESC,
            "panel_guide_note": PANEL_GUIDE_NOTE,
            "panel_capacity_rule": PANEL_CAPACITY_RULE_DESC,
            "panel_capacity_note": PANEL_CAPACITY_NOTE,
            "star_position_note": STAR_POSITION_NOTE,
            "large_panel_role_candidates": list(LARGE_PANEL_ROLE_CANDIDATES),
            "large_panel_role_note": LARGE_PANEL_ROLE_NOTE,
            "spread_pair_note": SPREAD_PAIR_NOTE,
        },
        "constraints_check": check_res,
        "spread_pairs": spreads,
        "draws": [
            {
                "page": idx,
                "mode": page_modes[idx - 1],
                "mode_symbol": MODE_TO_SYMBOL[page_modes[idx - 1]],
                "block_index": page_block_for(idx, blocks).index,
                "block_token": page_block_for(idx, blocks).token,
                "tid": t.tid,
                "name": t.name,
                "use": t.use,
                "tags": t.tags,
                "draw_weight": calc_mode_weight(t, page_modes[idx - 1]),
                "panel_count": t.panel_count,
                "density_band": t.density_band,
                "reading_order": [p.letter for p in t.panels],
                "largest_panels": t.largest_panels,
                "primary_star": t.primary_star,
                "secondary_stars": t.secondary_stars,
                "star_position_summary": format_page_star_summary(t),
                "large_panel_roles": compute_page_role_and_flag(idx, t, blocks),
                "spread_note": spread_page_notes[idx],
                "max_panel_area_ratio": t.max_panel_area_ratio,
                "max_panel_area_pct": round(t.max_panel_area_ratio * 100.0, 1),
                "area_is_approximate": t.area_is_approximate,
                "is_custom_render": t.is_custom_render,
                "energy_level": t.energy_level,
                "energy_score": t.energy_score,
                "panels": [
                    {
                        "letter": p.letter,
                        "position_desc": p.position_desc,
                        "area_ratio_approx": round(p.area_ratio_approx, 4),
                        "aspect_ratio": p.aspect_ratio,
                        "height_ratio": p.height_ratio,
                        "shape_class": p.shape_class,
                        "shape_guide": p.shape_guide,
                        "capacity_max_chars": p.capacity_max_chars,
                        "capacity_label": p.capacity_label,
                        "capacity_note": p.capacity_note,
                        "bbox_norm": list(p.bbox_norm),
                        "bbox_position_label": p.bbox_position_label,
                        "is_largest": p.letter in t.largest_panels,
                        "star_role": (
                            "primary"
                            if p.letter == t.primary_star
                            else ("secondary" if p.letter in t.secondary_stars else None)
                        ),
                    }
                    for p in t.panels
                ],
                "notes": t.notes,
            }
            for idx, t in enumerate(drawn, start=1)
        ],
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ==============================================================================
# CLI エントリポイント
# ==============================================================================

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_input = Path(__file__).resolve().parent / "input"
    parser = argparse.ArgumentParser(
        description="ランダムコマ割り設計盤キット（標準ライブラリのみ）"
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=None,
        help="抽選するページ数 N（--sequence 未指定時に必須。--sequence 併用時は --sequence を優先）",
    )
    parser.add_argument(
        "--sequence",
        type=str,
        default=None,
        help='モードの並び指定（例: "N4 E3 N2 E4 N1"）。N=nichijou, E=ero, U=uniform。--pages と両方ある場合は --sequence を優先',
    )
    parser.add_argument("--seed", type=int, required=True, help="乱数シード S")
    parser.add_argument(
        "--mode",
        choices=tuple(GENRE_MODES.keys()),
        default="uniform",
        help="単一ジャンルの偏りモード（既定: uniform。--sequence 未指定時に有効）",
    )
    parser.add_argument(
        "--templates",
        type=Path,
        default=None,
        help="テンプレPNGフォルダ（任意。未指定時は仕様からSVG概形を描画）",
    )
    parser.add_argument("--out", type=Path, required=True, help="出力先ディレクトリ")
    parser.add_argument(
        "--input",
        type=Path,
        default=default_input,
        help=f"入力ファイル（render_generic_layouts.py / README.txt）のディレクトリ（既定: {default_input}）",
    )
    args = parser.parse_args(argv)
    if args.sequence is None and args.pages is None:
        parser.error("--pages または --sequence のいずれかを指定してください")
    if args.sequence is not None:
        try:
            parse_sequence(args.sequence)
        except ValueError as exc:
            parser.error(str(exc))
    elif args.pages <= 0:
        parser.error("--pages は 1 以上の整数を指定してください")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    W, H, templates = load_templates(args.input)

    if args.sequence is not None:
        blocks, page_modes, sequence_str = parse_sequence(args.sequence)
        total_pages = len(page_modes)
        pages_arg_ignored = args.pages
    else:
        total_pages = args.pages
        blocks, page_modes = build_single_mode_blocks(args.mode, total_pages)
        sequence_str = None
        pages_arg_ignored = None

    drawn = draw_templates(
        templates,
        pages=total_pages,
        seed=args.seed,
        genre_mode=args.mode,
        page_modes=page_modes,
    )
    check_res = verify_constraints(drawn, page_modes=page_modes, blocks=blocks)

    args.out.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    board_path = args.out / "board.html"
    spec_path = args.out / "layout_spec.md"
    log_path = args.out / "draw_log.json"

    thumb_mode = write_board_html(
        board_path,
        drawn,
        args.seed,
        args.mode,
        blocks,
        page_modes,
        sequence_str,
        args.templates,
        W,
        H,
        check_res,
        generated_at,
    )
    write_layout_spec_md(
        spec_path,
        drawn,
        args.seed,
        args.mode,
        blocks,
        page_modes,
        sequence_str,
        thumb_mode,
        check_res,
    )
    panel_guide_check = verify_layout_spec_panel_guides(
        spec_path,
        drawn,
        page_modes=page_modes,
        sequence_str=sequence_str,
    )
    check_res["checks"]["layout_spec_all_panels_guided"] = panel_guide_check
    check_res["passed"] = check_res["passed"] and panel_guide_check["passed"]

    spec_v2_check = verify_layout_spec_v2(
        spec_path,
        drawn,
        blocks=blocks,
        page_modes=page_modes,
    )
    check_res["checks"]["layout_spec_v2_annotations"] = spec_v2_check
    check_res["passed"] = check_res["passed"] and spec_v2_check["passed"]

    write_draw_log_json(
        log_path,
        drawn,
        args.seed,
        args.mode,
        blocks,
        page_modes,
        sequence_str,
        pages_arg_ignored,
        args.templates,
        thumb_mode,
        check_res,
        generated_at,
    )

    # 実行サマリ出力
    print(f"Loaded templates : {len(templates)} (T01..T{len(templates):02d})")
    if sequence_str is not None:
        ignored_note = f" (ignored --pages={pages_arg_ignored})" if pages_arg_ignored is not None else ""
        print(
            f"Draw params      : pages={total_pages}{ignored_note}, seed={args.seed}, "
            f"sequence=\"{sequence_str}\", thumb_mode={thumb_mode}"
        )
        print("Note (sequence)  :", SEQUENCE_NOTE)
    else:
        mode_info = GENRE_MODES[args.mode]
        print(
            f"Draw params      : pages={total_pages}, seed={args.seed}, "
            f"genre_mode={args.mode} ({mode_info['label']}), thumb_mode={thumb_mode}"
        )
    print(f"Outputs          : {board_path}, {spec_path}, {log_path}")
    print("Note (mode)      :", MODE_WEIGHT_NOTE)
    print("Note (area)      :", AREA_RATIO_NOTE)
    print("Note (energy)    :", ENERGY_NOTE)
    print("Note (panels)    :", PANEL_GUIDE_NOTE)
    print("Note (capacity)  :", PANEL_CAPACITY_NOTE)
    print("Note (spread)    :", SPREAD_PAIR_NOTE)
    print("")
    print("=== Mechanical Constraint Check ===")
    checks = check_res["checks"]
    check_labels = [
        ("no_repeat_within_3_pages", "型の近接反復なし（3ページ以内重複禁止）"),
        ("no_3_consecutive_same_band", "コマ数帯の3連続なし（密/中/開）"),
        ("final_page_max_area_ge_50pct", "最終ページ条件（最大コマ面積比50%以上）"),
        ("sequence_page_and_mode_match", "シーケンス通りのページ数・モード割当"),
        ("cross_boundary_constraints", "ブロック境界またぎの近接反復・帯3連続なし"),
        ("layout_spec_all_panels_guided", "全コマ形クラス・向く絵指示文・モード併記（layout_spec.md）"),
        ("layout_spec_v2_annotations", "仕様v2注釈（固定テーブル3点・見開き・収容・★位置/副★・役割ラベル/見せないフラグ）"),
    ]
    for key, label in check_labels:
        if key in checks:
            st = "PASS" if checks[key]["passed"] else "FAIL"
            print(f"  [{st}] {label}: {checks[key]['detail']}")
    overall = "PASS" if check_res["passed"] else "FAIL"
    print(f"OVERALL CHECK: {overall}")
    return 0 if check_res["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
