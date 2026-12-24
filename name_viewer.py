#!/usr/bin/env python3
"""ネームビューア (name_viewer.py)

Grok 形式のネームを、ランダムコマ割りキットの盤面の形のまま視覚的に読める
単一 HTML に変換し、各コマに「簡易 Krea プロンプト」を機械生成して表示する。

検品と生成準備のための道具であり、盤面・仕様書・ネーム・既存出力は一切変更しない。
Python 3 標準ライブラリのみで動作する。
"""

from __future__ import annotations

import argparse
import ast
import datetime
import html
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 同ディレクトリの random_layout_board.py から PanelGeom・テンプレート読込を再利用
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import random_layout_board as rlb  # noqa: E402
from random_layout_board import PanelGeom, TemplateMeta  # noqa: E402

# ==============================================================================
# 定数（簡易 Krea プロンプト生成ルール・既定値）
# ==============================================================================

# 既存の白黒漫画スタイル文（gen_manga1.py が近傍にあれば BW 定数を自動参照、無ければ既定値を使用）
DEFAULT_BW = (
    "白黒の漫画イラスト、モノクローム、グレースケール。"
    "Gペンで引いた黒い線画、肌は紙の白、影はスクリーントーンとベタで描く。色は一切ない。"
)

DEFAULT_LIGHTING = "夜の室内、電球色の照明だけが明かり。"

DEFAULT_CAST = "彼女は長い黒髪を下ろした成人女性、彼は黒髪ショートの成人男性。"

FACE_KEYWORDS: tuple[str, ...] = ("顔", "目", "視線", "表情", "唇", "頬")
FACE_SUFFIX = "detailed expression and emotion"

# 挿入・結合の語（決定的キーワード判定）
INSERTION_KEYWORDS: tuple[str, ...] = (
    "挿入",
    "結合",
    "セックス",
    "交わり",
    "繋がる",
    "繋がっ",
    "沈み込",
    "突き上げ",
    "腰を動か",
    "腰を下ろ",
    "腰を落と",
    "跨り",
    "跨る",
    "ペニス",
)
INSERTION_SUFFIX = (
    "prvpns. 二人はセックスしている。彼のペニスは根元まで入っている。二人の腰は密着して隙間がない。"
)

BASE_LORA_LIST: tuple[str, ...] = ("SNOFS", "Refusal v2", "Emotions 0.8", "Skin")

# 固定テーブルの未記入プレースホルダ判定用
PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "ここに1行で記入",
    "ここに記入",
    "未記入",
    "（空欄）",
    "(空欄)",
)


# ==============================================================================
# データ構造
# ==============================================================================

@dataclass
class NamePanel:
    letter: str
    raw_text: str
    has_star: bool


@dataclass
class NamePage:
    page_no: int
    role_line: str
    panels: list[NamePanel] = field(default_factory=list)


@dataclass
class ParsedName:
    title: str
    preamble_lines: list[str]
    pages: dict[int, NamePage]


@dataclass
class FixedTableData:
    present: bool = False
    lighting_raw: str = ""
    lighting_effective: str = DEFAULT_LIGHTING
    lighting_from_spec: bool = False
    relationship_raw: str = ""
    costume_headers: list[str] = field(default_factory=list)
    costume_rows: list[list[str]] = field(default_factory=list)


@dataclass
class SpecPanelInfo:
    letter: str
    shape_class: str = ""
    shape_guide: str = ""
    capacity_text: str = ""
    star_badge: str = ""


@dataclass
class SpecPageInfo:
    page_no: int
    role_label_line: str = ""
    no_show_flag: str = ""
    spread_note: str = ""
    panels: dict[str, SpecPanelInfo] = field(default_factory=dict)


@dataclass
class ParsedSpec:
    fixed_table: FixedTableData = field(default_factory=FixedTableData)
    pages: dict[int, SpecPageInfo] = field(default_factory=dict)


@dataclass
class GeneratedPrompt:
    prompt_text: str
    lora_note: str
    has_face: bool
    has_insertion: bool
    face_hits: list[str] = field(default_factory=list)
    insertion_hits: list[str] = field(default_factory=list)


# ==============================================================================
# BW 定数取得（gen_manga1.py が存在すれば AST で安全に読み取り、無ければ DEFAULT_BW）
# ==============================================================================

def resolve_bw_constant(override: str | None = None) -> tuple[str, str]:
    """(bw_text, source_desc) を返す。"""
    if override is not None and override.strip():
        return override.strip(), "--bw オプション指定"

    candidate_paths = [
        SCRIPT_DIR / "gen_manga1.py",
        SCRIPT_DIR / "input" / "gen_manga1.py",
        SCRIPT_DIR.parent / "gen_manga1.py",
    ]
    for cand in candidate_paths:
        if not cand.is_file():
            continue
        try:
            tree = ast.parse(cand.read_text(encoding="utf-8"), filename=str(cand))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name) and tgt.id == "BW":
                            val = ast.literal_eval(node.value)
                            if isinstance(val, str) and val.strip():
                                return val.strip(), f"{cand} の BW 定数"
        except Exception:
            continue

    return DEFAULT_BW, "既定の白黒漫画スタイル文（DEFAULT_BW）"


# ==============================================================================
# 入力ファイル解析（draw_log.json / layout_spec.md / name.md）
# ==============================================================================

def load_draw_log(board_dir: Path) -> dict[str, Any]:
    log_path = board_dir / "draw_log.json"
    if not log_path.is_file():
        raise FileNotFoundError(f"draw_log.json が見つかりません: {log_path}")
    data = json.loads(log_path.read_text(encoding="utf-8"))
    if "draws" not in data or not isinstance(data["draws"], list):
        raise ValueError(f"draw_log.json の形式が不正です（'draws' 配列がありません）: {log_path}")
    return data


def _strip_md_code_ticks(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and s.startswith("`") and s.endswith("`"):
        s = s[1:-1].strip()
    return s


def _is_placeholder_value(val: str) -> bool:
    s = _strip_md_code_ticks(val)
    if not s:
        return True
    for marker in PLACEHOLDER_MARKERS:
        if marker in s:
            return True
    return False


def _ensure_period(text: str) -> str:
    s = text.strip()
    if not s:
        return s
    if s[-1] in ("。", ".", "！", "!", "？", "?"):
        return s
    return s + "。"


def parse_layout_spec(spec_path: Path) -> ParsedSpec:
    """layout_spec.md（v2形式および旧形式の両対応）から固定テーブル・ページ注釈を抽出する。"""
    if not spec_path.is_file():
        raise FileNotFoundError(f"layout_spec.md が見つかりません: {spec_path}")

    text = spec_path.read_text(encoding="utf-8")
    parsed = ParsedSpec()

    # 1. 固定設定テーブルセクションの抽出（v2形式）
    fixed_match = re.search(
        r"^##\s*固定設定テーブル[^\n]*\n(.*?)(?=^##\s+|\Z)",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    if fixed_match:
        sec = fixed_match.group(1)
        ft = parsed.fixed_table
        ft.present = True

        m_light = re.search(
            r"^\s*-\s*\*\*光源・部屋の固定\*\*\s*[:：]\s*(.+?)\s*$",
            sec,
            flags=re.MULTILINE,
        )
        if m_light:
            ft.lighting_raw = _strip_md_code_ticks(m_light.group(1))
            if not _is_placeholder_value(ft.lighting_raw):
                ft.lighting_effective = _ensure_period(ft.lighting_raw)
                ft.lighting_from_spec = True

        m_rel = re.search(
            r"^\s*-\s*\*\*関係性・許可の取り方\*\*\s*[:：]\s*(.+?)\s*$",
            sec,
            flags=re.MULTILINE,
        )
        if m_rel:
            ft.relationship_raw = _strip_md_code_ticks(m_rel.group(1))

        # 服装遷移テーブル（Markdown テーブル）
        table_lines = [
            ln.strip()
            for ln in sec.splitlines()
            if ln.strip().startswith("|") and ln.strip().endswith("|")
        ]
        if len(table_lines) >= 2:
            headers = [c.strip() for c in table_lines[0].strip("|").split("|")]
            ft.costume_headers = headers
            for row_ln in table_lines[2:]:
                cells = [c.strip() for c in row_ln.strip("|").split("|")]
                # 区切り行を念のため除外
                if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    continue
                if len(cells) < len(headers):
                    cells.extend([""] * (len(headers) - len(cells)))
                ft.costume_rows.append(cells[: len(headers)])

    # 2. ページ別割り付け詳細セクションの抽出
    detail_marker = "## ページ別割り付け詳細"
    if detail_marker in text:
        detail_section = text.split(detail_marker, 1)[1]
    else:
        detail_section = text

    page_blocks = re.split(r"(?=^###\s*ページ\s*\d+)", detail_section, flags=re.MULTILINE)
    page_head_re = re.compile(r"^###\s*ページ\s*(\d+)")
    panel_re = re.compile(
        r"^\s*-\s*コマ([A-Z])（([^）]*(?:（[^）]*）[^）]*)*)）"
        r"(【[^】]+】)?\s*[:：]\s*\*\*(.+?)\*\*\s*(?:—|-)\s*(.+?)\s*$"
    )

    for block in page_blocks:
        mh = page_head_re.match(block.strip())
        if not mh:
            continue
        pno = int(mh.group(1))
        pinfo = SpecPageInfo(page_no=pno)

        for ln in block.splitlines():
            s = ln.strip()
            m_role = re.match(r"^-\s*\*\*大ゴマ役割ラベル\*\*\s*[:：]\s*(.+)$", s)
            if m_role:
                pinfo.role_label_line = m_role.group(1).strip()
                continue

            m_noshow = re.match(r"^-\s*\*\*見せないフラグ(?:（[^）]*）)?\*\*\s*[:：]\s*(.+)$", s)
            if m_noshow:
                pinfo.no_show_flag = _strip_md_code_ticks(m_noshow.group(1))
                continue

            m_spread = re.match(r"^-\s*\*\*見開きペア(?:（[^）]*）)?\*\*\s*[:：]\s*(.+)$", s)
            if m_spread:
                pinfo.spread_note = m_spread.group(1).strip()
                continue

            mp = panel_re.match(ln)
            if mp:
                ltr = mp.group(1)
                meta_inner = mp.group(2)
                star_badge = (mp.group(3) or "").strip()
                shape_cls = mp.group(4).strip()
                shape_guide = mp.group(5).strip()

                cap_txt = ""
                m_cap = re.search(r"収容\s*[:：]\s*([^｜]+)", meta_inner)
                if m_cap:
                    cap_txt = m_cap.group(1).strip()

                pinfo.panels[ltr] = SpecPanelInfo(
                    letter=ltr,
                    shape_class=shape_cls,
                    shape_guide=shape_guide,
                    capacity_text=cap_txt,
                    star_badge=star_badge,
                )

        parsed.pages[pno] = pinfo

    return parsed


def parse_name_md(name_path: Path) -> ParsedName:
    """Grok 形式のネーム Markdown を解析する。"""
    if not name_path.is_file():
        raise FileNotFoundError(f"ネームファイルが見つかりません: {name_path}")

    text = name_path.read_text(encoding="utf-8")
    page_re = re.compile(r"^P(\d+)\s*[:：]\s*(.+?)\s*$")
    panel_re = re.compile(r"^([A-Z])\s*[:：]\s*(.+?)\s*$")

    title = name_path.stem
    preamble: list[str] = []
    pages: dict[int, NamePage] = {}
    cur_page: NamePage | None = None

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        s = raw_line.strip()
        if not s:
            continue

        mp = page_re.match(s)
        if mp:
            pno = int(mp.group(1))
            role = mp.group(2).strip()
            if pno in pages:
                raise ValueError(f"ネームのページ番号が重複しています: P{pno:02d} (line {lineno})")
            cur_page = NamePage(page_no=pno, role_line=role)
            pages[pno] = cur_page
            continue

        mk = panel_re.match(s)
        if mk and cur_page is not None:
            ltr = mk.group(1)
            body = mk.group(2).strip()
            cur_page.panels.append(
                NamePanel(
                    letter=ltr,
                    raw_text=body,
                    has_star=("★" in body),
                )
            )
            continue

        if cur_page is None:
            if s.startswith("# "):
                title = s[2:].strip()
            else:
                preamble.append(s)
        else:
            # コマ行の直後に改行継続がある場合に備えて結合せず警告なく安全に連結
            if cur_page.panels:
                last = cur_page.panels[-1]
                last.raw_text = f"{last.raw_text} {s}"
                last.has_star = last.has_star or ("★" in s)

    if not pages:
        raise ValueError(f"ネームからページ見出し（例: 'P01: ...'）を検出できませんでした: {name_path}")

    return ParsedName(title=title, preamble_lines=preamble, pages=pages)


def validate_board_and_name(draw_log: dict[str, Any], parsed_name: ParsedName) -> None:
    """盤面とネームのページ数・コマ記号が過不足なく一致するか検証し、不一致時は詳細エラーを送出する。"""
    draws: list[dict[str, Any]] = draw_log["draws"]
    board_pages = [int(d["page"]) for d in draws]
    board_page_set = set(board_pages)
    name_page_set = set(parsed_name.pages.keys())

    errors: list[str] = []

    if board_page_set != name_page_set or len(board_pages) != len(parsed_name.pages):
        missing_pages = sorted(board_page_set - name_page_set)
        extra_pages = sorted(name_page_set - board_page_set)
        msg_parts = [
            f"ページ数が盤面と一致しません（盤面: {len(board_pages)}ページ / ネーム: {len(parsed_name.pages)}ページ）"
        ]
        if missing_pages:
            msg_parts.append("不足ページ: " + ", ".join(f"P{p:02d}" for p in missing_pages))
        if extra_pages:
            msg_parts.append("余剰ページ: " + ", ".join(f"P{p:02d}" for p in extra_pages))
        errors.append(" ／ ".join(msg_parts))

    # 共通して存在するページのコマ記号を検証
    for dr in draws:
        pno = int(dr["page"])
        if pno not in parsed_name.pages:
            continue
        expected_order: list[str] = list(dr["reading_order"])
        actual_order: list[str] = [p.letter for p in parsed_name.pages[pno].panels]

        # 重複コマの検出
        if len(actual_order) != len(set(actual_order)):
            seen: set[str] = set()
            dups = []
            for ch in actual_order:
                if ch in seen and ch not in dups:
                    dups.append(ch)
                seen.add(ch)
            errors.append(f"P{pno:02d}: コマ記号が重複しています ({', '.join(dups)})")
            continue

        if set(expected_order) != set(actual_order):
            missing_k = [k for k in expected_order if k not in actual_order]
            extra_k = [k for k in actual_order if k not in expected_order]
            parts = [f"P{pno:02d} ({dr['tid']}): コマ構成が不一致（盤面: {''.join(expected_order)} / ネーム: {''.join(actual_order)}）"]
            if missing_k:
                parts.append(f"不足コマ: {', '.join(missing_k)}")
            if extra_k:
                parts.append(f"余剰コマ: {', '.join(extra_k)}")
            errors.append(" ／ ".join(parts))

    if errors:
        raise ValueError("盤面とネームの整合性エラー:\n  - " + "\n  - ".join(errors))


# ==============================================================================
# 簡易 Krea プロンプトの機械生成（決定的文字列処理のみ）
# ==============================================================================

def strip_dialogue_and_markers(raw_text: str) -> str:
    """ネーム本文から ★ と「…」の台詞部分を取り除き、不自然な残骸を最小限整形する。"""
    s = raw_text.replace("★", "")
    # 「…」の台詞部分を削除
    s = re.sub(r"「[^」]*」", "", s)
    # 台詞除去で生じる典型的な引用助詞の孤立のみ決定的に整理
    s = re.sub(r"(^|[。、\s])と(?=[^\s、。])", r"\1", s)
    s = re.sub(r"(?<=[でてく])と(?=[^\s、。])", "", s)
    # 連続句点・空白の整理
    s = re.sub(r"。{2,}", "。", s)
    s = re.sub(r"、{2,}", "、", s)
    s = re.sub(r"^\s*[、。]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def build_simple_krea_prompt(
    raw_panel_text: str,
    bw_text: str,
    lighting_text: str,
    cast_text: str,
) -> GeneratedPrompt:
    """仕様3に従い、1コマ分の簡易 Krea プロンプトと表示用 LoRA 注記を決定的に生成する。"""
    body = strip_dialogue_and_markers(raw_panel_text)

    face_hits = [w for w in FACE_KEYWORDS if w in body]
    insertion_hits = [w for w in INSERTION_KEYWORDS if w in body]
    has_face = len(face_hits) > 0
    has_insertion = len(insertion_hits) > 0

    parts: list[str] = [
        bw_text.strip(),
        lighting_text.strip(),
        cast_text.strip(),
    ]
    if body:
        parts.append(body)
    if has_insertion:
        parts.append(INSERTION_SUFFIX)
    if has_face:
        parts.append(FACE_SUFFIX)

    prompt_text = " ".join(p for p in parts if p)

    loras = list(BASE_LORA_LIST)
    if has_insertion:
        loras.append("prvpns")
    lora_note = "［" + " / ".join(loras) + "］"

    return GeneratedPrompt(
        prompt_text=prompt_text,
        lora_note=lora_note,
        has_face=has_face,
        has_insertion=has_insertion,
        face_hits=face_hits,
        insertion_hits=insertion_hits,
    )


# ==============================================================================
# 盤面図 SVG 生成（PanelGeom を再利用し、コマ内にネーム本文を折り返し表示）
# ==============================================================================

def _panel_raw_bbox(p: PanelGeom) -> tuple[float, float, float, float]:
    """PanelGeom から (x0, y0, x1, y1) を返す。"""
    if p.shape in ("rect", "bleed_rect"):
        x, y, w, h = p.coords
        return (float(x), float(y), float(x + w), float(y + h))
    xs = [float(pt[0]) for pt in p.coords]
    ys = [float(pt[1]) for pt in p.coords]
    return (min(xs), min(ys), max(xs), max(ys))


def _poly_inner_rect(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    """4頂点の斜め台形パネルに対して、多角形内側に収まる安全なテキスト矩形を算出する。"""
    xs = [float(pt[0]) for pt in pts]
    ys = [float(pt[1]) for pt in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    w, h = x1 - x0, y1 - y0

    # 上辺2点・下辺2点に分かれる横長系（diag, slant, midslant, slanttop_split）
    if len(pts) == 4 and w >= h * 0.7:
        top_pts = sorted(pts, key=lambda p: p[1])[:2]
        bot_pts = sorted(pts, key=lambda p: p[1])[2:]
        inner_y0 = max(p[1] for p in top_pts)
        inner_y1 = min(p[1] for p in bot_pts)
        if inner_y1 - inner_y0 >= 90:
            return (x0, float(inner_y0), x1, float(inner_y1))
        # 中段斜め帯など上下が狭い場合は横を少し絞って平均上下端を取る
        avg_y0 = sum(p[1] for p in top_pts) / 2.0
        avg_y1 = sum(p[1] for p in bot_pts) / 2.0
        return (x0 + w * 0.10, avg_y0, x1 - w * 0.10, avg_y1)

    # 縦長系斜め割り（vdiag, fulldiag）
    if len(pts) == 4:
        left_pts = sorted(pts, key=lambda p: p[0])[:2]
        right_pts = sorted(pts, key=lambda p: p[0])[2:]
        inner_x0 = max(p[0] for p in left_pts)
        inner_x1 = min(p[0] for p in right_pts)
        if inner_x1 - inner_x0 >= 140:
            return (float(inner_x0), y0, float(inner_x1), y1)
        avg_x0 = sum(p[0] for p in left_pts) / 2.0
        avg_x1 = sum(p[0] for p in right_pts) / 2.0
        return (avg_x0, y0 + h * 0.08, avg_x1, y1 - h * 0.08)

    return (x0 + w * 0.1, y0 + h * 0.1, x1 - w * 0.1, y1 - h * 0.1)


def compute_safe_text_rect(
    panel: PanelGeom,
    all_panels: list[PanelGeom],
) -> tuple[float, float, float, float]:
    """パネル内の文字配置矩形 (x, y, w, h) を算出する。上層インセットとの重複を回避する。"""
    if panel.shape == "poly":
        rx0, ry0, rx1, ry1 = _poly_inner_rect(panel.coords)
    else:
        rx0, ry0, rx1, ry1 = _panel_raw_bbox(panel)

    # 上位 z_index のインセット領域を回避して最大面積の空き矩形を選択
    for other in all_panels:
        if other.z_index <= panel.z_index:
            continue
        ox0, oy0, ox1, oy1 = _panel_raw_bbox(other)
        # 交差判定
        if ox1 <= rx0 or ox0 >= rx1 or oy1 <= ry0 or oy0 >= ry1:
            continue
        candidates: list[tuple[float, float, float, float]] = []
        if oy0 > ry0 + 60:
            candidates.append((rx0, ry0, rx1, oy0))
        if oy1 < ry1 - 60:
            candidates.append((rx0, oy1, rx1, ry1))
        if ox0 > rx0 + 80:
            candidates.append((rx0, ry0, ox0, ry1))
        if ox1 < rx1 - 80:
            candidates.append((ox1, ry0, rx1, ry1))
        if candidates:
            rx0, ry0, rx1, ry1 = max(candidates, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))

    pad = 16.0
    w = max(40.0, (rx1 - rx0) - pad * 2)
    h = max(40.0, (ry1 - ry0) - pad * 2)
    return (rx0 + pad, ry0 + pad, w, h)


def _choose_font_size(box_w: float, box_h: float, text_len: int) -> int:
    """1024x1536 座標空間でパネル矩形と文字数に応じた読みやすいフォントサイズ(px)を返す。"""
    area = box_w * box_h
    min_dim = min(box_w, box_h)

    # 面積と文字数から概算（1文字あたり約 1.25 * fs * 1.45 * fs ≈ 1.8 * fs^2）
    effective_chars = max(12, text_len + 6)
    fs_area = (area * 0.72 / (effective_chars * 1.85)) ** 0.5

    # パネル高さ・幅の上限
    if box_h < 220:  # 細帯
        fs_cap = min(38.0, box_h * 0.24)
    elif min_dim < 320:  # 縦長・小ゴマ
        fs_cap = 36.0
    elif area > 500000:  # 大ゴマ
        fs_cap = 50.0
    else:
        fs_cap = 42.0

    fs = min(fs_area, fs_cap)
    return max(22, min(50, int(round(fs))))


def render_page_board_svg(
    page_no: int,
    template: TemplateMeta,
    panel_texts: dict[str, NamePanel],
    reading_order: list[str],
    W: int,
    H: int,
) -> str:
    """PanelGeom を使って盤面図 SVG を生成する（各コマにネーム本文と隅のコマ記号を描画）。"""
    panel_by_letter = {p.letter: p for p in template.panels}
    order_index = {ltr: i for i, ltr in enumerate(reading_order)}

    # 描画順は z_index 昇順、同一 z_index 内は reading_order 順
    ordered_panels = sorted(
        [panel_by_letter[ltr] for ltr in reading_order if ltr in panel_by_letter],
        key=lambda p: (p.z_index, order_index.get(p.letter, 999)),
    )

    defs_elems: list[str] = []
    body_elems: list[str] = []

    # ページ外枠ガイド（断ち切り型でも外縁が分かるように薄い破線枠）
    body_elems.append(
        f'<rect x="0" y="0" width="{W}" height="{H}" fill="#f8fafc" '
        f'stroke="#cbd5e1" stroke-width="6" stroke-dasharray="18,14"/>'
    )

    for p in ordered_panels:
        np = panel_texts[p.letter]
        is_star = np.has_star
        fill = "#fff7ed" if is_star else "#ffffff"
        stroke_color = "#ea580c" if is_star else "#1e293b"
        stroke_w = 14 if is_star else 8
        clip_id = f"clip-p{page_no:02d}-{p.letter}"

        # clipPath とパネル枠
        if p.shape == "rect":
            x, y, w, h = p.coords
            defs_elems.append(
                f'<clipPath id="{clip_id}"><rect x="{x}" y="{y}" width="{w}" height="{h}"/></clipPath>'
            )
            body_elems.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" '
                f'fill="{fill}" stroke="{stroke_color}" stroke-width="{stroke_w}"/>'
            )
        elif p.shape == "bleed_rect":
            x, y, w, h = p.coords
            defs_elems.append(
                f'<clipPath id="{clip_id}"><rect x="{x}" y="{y}" width="{w}" height="{h}"/></clipPath>'
            )
            body_elems.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="none"/>'
            )
            edges = {
                "top": (x, y, x + w, y),
                "bottom": (x, y + h, x + w, y + h),
                "left": (x, y, x, y + h),
                "right": (x + w, y, x + w, y + h),
            }
            for edge_name, (x1, y1, x2, y2) in edges.items():
                if edge_name not in p.bleed_open_edges:
                    body_elems.append(
                        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                        f'stroke="{stroke_color}" stroke-width="{stroke_w}"/>'
                    )
                else:
                    # 断ち切り端は薄い点線で示す
                    body_elems.append(
                        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                        f'stroke="{stroke_color}" stroke-width="5" stroke-dasharray="16,14" opacity="0.45"/>'
                    )
        else:  # poly
            pts_str = " ".join(f"{px},{py}" for px, py in p.coords)
            defs_elems.append(
                f'<clipPath id="{clip_id}"><polygon points="{pts_str}"/></clipPath>'
            )
            body_elems.append(
                f'<polygon points="{pts_str}" fill="{fill}" '
                f'stroke="{stroke_color}" stroke-width="{stroke_w}" stroke-linejoin="miter"/>'
            )

        # コマ内テキスト領域（上層インセット回避済み）
        tx, ty, tw, th = compute_safe_text_rect(p, template.panels)
        fs = _choose_font_size(tw, th, len(np.raw_text))
        badge_fs = max(24, min(38, int(fs * 0.92)))
        badge_bg = "#ea580c" if is_star else "#1e293b"
        badge_txt = f"★{p.letter}" if is_star else p.letter
        text_color = "#7c2d12" if is_star else "#0f172a"

        # 隅のコマ記号＋折り返しネーム本文（XHTML foreignObject、clipPath適用）
        body_elems.append(
            f'<g clip-path="url(#{clip_id})">'
            f'<foreignObject x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{th:.1f}">'
            f'<div xmlns="http://www.w3.org/1999/xhtml" '
            f'style="width:100%;height:100%;box-sizing:border-box;padding:6px 8px;'
            f'font-family:-apple-system,BlinkMacSystemFont,\'Hiragino Kaku Gothic ProN\',\'Noto Sans JP\',Meiryo,sans-serif;'
            f'font-size:{fs}px;line-height:1.38;color:{text_color};'
            f'word-break:break-all;overflow-wrap:anywhere;overflow:hidden;">'
            f'<span style="display:inline-block;float:right;margin:0 0 6px 10px;'
            f'padding:2px 12px;border-radius:8px;background:{badge_bg};color:#ffffff;'
            f'font-size:{badge_fs}px;font-weight:800;line-height:1.25;">'
            f'{html.escape(badge_txt)}</span>'
            f'<span>{html.escape(np.raw_text)}</span>'
            f'</div>'
            f'</foreignObject>'
            f'</g>'
        )

    return (
        f'<svg class="board-svg" viewBox="-10 -10 {W + 20} {H + 20}" '
        f'role="img" aria-label="P{page_no:02d} {html.escape(template.tid)} {html.escape(template.name)}">'
        f'<defs>{"".join(defs_elems)}</defs>'
        f'{"".join(body_elems)}'
        f'</svg>'
    )


# ==============================================================================
# HTML 出力生成
# ==============================================================================

def _render_fixed_table_html(ft: FixedTableData) -> str:
    """冒頭の固定設定テーブル（光源・部屋／関係性／服装遷移）HTML を生成する。"""
    if not ft.present:
        return f"""
  <section class="fixed-section" aria-label="固定設定テーブル">
    <h2>固定設定テーブル（光源・部屋／関係性／服装遷移）</h2>
    <p class="fixed-empty-note">
      ※ 入力の <code>layout_spec.md</code> には固定設定テーブル（v2形式）の記載がありません。
      光源は既定値「<strong>{html.escape(ft.lighting_effective)}</strong>」を簡易プロンプトに使用しています。
    </p>
  </section>"""

    light_display = ft.lighting_raw if ft.lighting_raw else "（未記入）"
    rel_display = ft.relationship_raw if ft.relationship_raw else "（未記入）"
    light_badge = (
        '<span class="pill pill-ok">spec指定を採用</span>'
        if ft.lighting_from_spec
        else f'<span class="pill pill-muted">未記入のため既定値を使用：{html.escape(ft.lighting_effective)}</span>'
    )

    costume_html = ""
    if ft.costume_headers and ft.costume_rows:
        th_html = "".join(f"<th>{html.escape(h)}</th>" for h in ft.costume_headers)
        tr_list: list[str] = []
        for row in ft.costume_rows:
            tds = "".join(f"<td>{html.escape(c)}</td>" for c in row)
            tr_list.append(f"<tr>{tds}</tr>")
        costume_html = f"""
    <div class="costume-wrap">
      <h3>3. 服装遷移テーブル（ページ単位）</h3>
      <div class="table-scroll">
        <table class="fixed-table">
          <thead><tr>{th_html}</tr></thead>
          <tbody>{"".join(tr_list)}</tbody>
        </table>
      </div>
    </div>"""

    return f"""
  <section class="fixed-section" aria-label="固定設定テーブル">
    <h2>固定設定テーブル（layout_spec.md 冒頭）</h2>
    <div class="fixed-kv-grid">
      <div class="fixed-kv">
        <div class="fixed-k">1. 光源・部屋の固定</div>
        <div class="fixed-v">{html.escape(light_display)} {light_badge}</div>
      </div>
      <div class="fixed-kv">
        <div class="fixed-k">2. 関係性・許可の取り方</div>
        <div class="fixed-v">{html.escape(rel_display)}</div>
      </div>
    </div>
    {costume_html}
  </section>"""


def generate_viewer_html(
    draw_log: dict[str, Any],
    parsed_spec: ParsedSpec,
    parsed_name: ParsedName,
    templates_by_tid: dict[str, TemplateMeta],
    W: int,
    H: int,
    bw_text: str,
    bw_source: str,
    cast_text: str,
    board_dir: Path,
    spec_path: Path,
    name_path: Path,
) -> tuple[str, dict[str, Any]]:
    """完全な単一 HTML と検証サマリ辞書を返す。"""
    draws: list[dict[str, Any]] = draw_log["draws"]
    meta: dict[str, Any] = draw_log.get("meta", {})
    ft = parsed_spec.fixed_table
    lighting_text = ft.lighting_effective
    generated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    total_panels = 0
    total_star_panels = 0
    empty_prompts = 0
    face_prompt_count = 0
    insertion_prompt_count = 0
    no_show_flag_pages: list[int] = []

    nav_links: list[str] = []
    page_cards: list[str] = []

    for dr in draws:
        pno = int(dr["page"])
        tid = str(dr["tid"])
        t_name = str(dr["name"])
        mode = str(dr.get("mode", "uniform"))
        mode_sym = str(dr.get("mode_symbol", rlb.MODE_TO_SYMBOL.get(mode, "U")))
        density_band = str(dr.get("density_band", ""))
        energy_level = int(dr.get("energy_level", 0))
        reading_order: list[str] = list(dr["reading_order"])

        if tid not in templates_by_tid:
            raise KeyError(f"テンプレート {tid} のジオメトリが見つかりません（P{pno:02d}）")
        template = templates_by_tid[tid]
        geom_by_letter = {p.letter: p for p in template.panels}
        draw_panel_by_letter = {p["letter"]: p for p in dr.get("panels", [])}

        name_page = parsed_name.pages[pno]
        name_panel_by_letter = {p.letter: p for p in name_page.panels}
        spec_page = parsed_spec.pages.get(pno, SpecPageInfo(page_no=pno))

        if spec_page.no_show_flag:
            no_show_flag_pages.append(pno)

        # ナビリンク
        noshow_dot = '<span class="nav-noshow" title="見せないフラグあり">!</span>' if spec_page.no_show_flag else ""
        nav_links.append(
            f'<a class="nav-chip mode-{html.escape(mode)}" href="#page-{pno:02d}">'
            f'P{pno:02d}<small>{html.escape(mode_sym)}</small>{noshow_dot}</a>'
        )

        # 盤面図 SVG
        board_svg = render_page_board_svg(
            page_no=pno,
            template=template,
            panel_texts=name_panel_by_letter,
            reading_order=reading_order,
            W=W,
            H=H,
        )

        # コマ一覧（1コマ1行、reading_order 順）
        panel_rows_html: list[str] = []
        for ltr in reading_order:
            np = name_panel_by_letter[ltr]
            gp = geom_by_letter[ltr]
            dp = draw_panel_by_letter.get(ltr, {})
            sp = spec_page.panels.get(ltr)

            total_panels += 1
            if np.has_star:
                total_star_panels += 1

            shape_cls = (sp.shape_class if sp and sp.shape_class else "") or str(dp.get("shape_class", gp.shape_class))
            ar_val = dp.get("aspect_ratio", gp.aspect_ratio)
            area_val = dp.get("area_ratio_approx", gp.area_ratio_approx)

            # 収容注釈：spec(v2) にあればそれを優先、無ければ draw_log / PanelGeom から補完
            if sp and sp.capacity_text:
                cap_text = sp.capacity_text
            elif dp.get("capacity_label"):
                cap_lbl = str(dp["capacity_label"])
                cap_note = str(dp.get("capacity_note", ""))
                cap_text = f"{cap_lbl}（{cap_note}）" if cap_lbl == "1人のみ" and cap_note else cap_lbl
            else:
                cap_text = (
                    f"{gp.capacity_label}（{gp.capacity_note}）"
                    if gp.capacity_max_chars == 1
                    else gp.capacity_label
                )
            cap_cls = "cap-2p" if cap_text.startswith("2人可") else "cap-1p"

            gen = build_simple_krea_prompt(
                raw_panel_text=np.raw_text,
                bw_text=bw_text,
                lighting_text=lighting_text,
                cast_text=cast_text,
            )
            if not gen.prompt_text.strip():
                empty_prompts += 1
            if gen.has_face:
                face_prompt_count += 1
            if gen.has_insertion:
                insertion_prompt_count += 1

            row_cls = "panel-row is-star" if np.has_star else "panel-row"
            letter_disp = f"★{ltr}" if np.has_star else ltr
            letter_cls = "ltr-badge ltr-star" if np.has_star else "ltr-badge"
            prompt_id = f"prompt-p{pno:02d}-{ltr}"

            extra_tags: list[str] = []
            if gen.has_face:
                extra_tags.append('<span class="mini-tag tag-face">表情</span>')
            if gen.has_insertion:
                extra_tags.append('<span class="mini-tag tag-ins">挿入/prvpns</span>')
            extra_tags_html = "".join(extra_tags)

            panel_rows_html.append(f"""
              <tr class="{row_cls}" data-page="{pno}" data-panel="{html.escape(ltr)}" data-star="{'1' if np.has_star else '0'}">
                <td class="col-ltr"><span class="{letter_cls}">{html.escape(letter_disp)}</span></td>
                <td class="col-shape">
                  <div class="shape-name">{html.escape(shape_cls)}</div>
                  <div class="shape-sub">比 {ar_val:.2f} / 約{area_val * 100:.1f}%</div>
                </td>
                <td class="col-cap"><span class="cap-badge {cap_cls}">{html.escape(cap_text)}</span></td>
                <td class="col-name">{html.escape(np.raw_text)}</td>
                <td class="col-prompt">
                  <div class="prompt-box">
                    <code class="prompt-text" id="{prompt_id}">{html.escape(gen.prompt_text)}</code>
                    <button type="button" class="copy-btn" data-target="{prompt_id}" title="プロンプト本文のみをコピー（LoRA注記は含めません）">コピー</button>
                  </div>
                  <div class="lora-row">
                    <span class="lora-note">{html.escape(gen.lora_note)}</span>
                    {extra_tags_html}
                  </div>
                </td>
              </tr>""")

        # ページ見出しの見せないフラグ（赤字）と役割ラベル
        noshow_html = ""
        if spec_page.no_show_flag:
            noshow_html = (
                f'<div class="no-show-flag">'
                f'見せないフラグ：{html.escape(spec_page.no_show_flag)}'
                f'</div>'
            )

        spec_role_html = ""
        if spec_page.role_label_line:
            spec_role_html = (
                f'<div class="spec-role-meta">'
                f'spec大ゴマ役割：{html.escape(spec_page.role_label_line)}'
                f'</div>'
            )

        dots = ("●" * energy_level) + ("○" * max(0, 5 - energy_level))

        page_cards.append(f"""
  <article class="page-card" id="page-{pno:02d}" data-page="{pno}" data-mode="{html.escape(mode)}">
    <header class="page-head">
      <div class="page-head-top">
        <div class="page-ident">
          <span class="page-num">P{pno:02d}</span>
          <span class="mode-pill mode-{html.escape(mode)}">{html.escape(mode_sym)} ({html.escape(mode)})</span>
          <span class="tpl-id">{html.escape(tid)}</span>
          <span class="tpl-name">{html.escape(t_name)}</span>
        </div>
        <div class="page-stats">
          <span class="stat-chip">{len(reading_order)}コマ（{html.escape(density_band)}）</span>
          <span class="stat-chip">読み順: {html.escape('→'.join(reading_order))}</span>
          <span class="stat-chip energy-chip" title="熱量目安">{dots} ({energy_level}/5)</span>
        </div>
      </div>
      <div class="page-role">
        <span class="role-label">このページの役割</span>
        <span class="role-text">{html.escape(name_page.role_line)}</span>
      </div>
      {noshow_html}
      {spec_role_html}
    </header>

    <div class="board-stage">
      {board_svg}
    </div>

    <div class="panel-list-wrap">
      <table class="panel-table">
        <thead>
          <tr>
            <th class="col-ltr">コマ</th>
            <th class="col-shape">形クラス</th>
            <th class="col-cap">収容注釈</th>
            <th class="col-name">ネーム本文</th>
            <th class="col-prompt">簡易Kreaプロンプト（クリックでコピー可／下の［…］は表示専用LoRA注記）</th>
          </tr>
        </thead>
        <tbody>
          {"".join(panel_rows_html)}
        </tbody>
      </table>
    </div>
  </article>""")

    fixed_table_html = _render_fixed_table_html(ft)
    seq_label = str(meta.get("sequence_effective") or meta.get("sequence") or meta.get("genre_mode_label") or "")
    seed_val = meta.get("seed", "")
    preamble_html = "".join(f"<div>{html.escape(ln)}</div>" for ln in parsed_name.preamble_lines)

    html_doc = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>ネームビューア — {html.escape(parsed_name.title)}（全{len(draws)}P・{total_panels}コマ）</title>
<style>
  :root {{
    --bg: #f1f5f9;
    --card: #ffffff;
    --border: #cbd5e1;
    --border-soft: #e2e8f0;
    --ink: #0f172a;
    --muted: #475569;
    --star-bg: #fff7ed;
    --star-border: #ea580c;
    --star-ink: #9a3412;
    --danger: #dc2626;
    --danger-bg: #fef2f2;
    --danger-border: #fecaca;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 20px;
    background: var(--bg);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Hiragino Kaku Gothic ProN", "Noto Sans JP", Meiryo, sans-serif;
    line-height: 1.55;
  }}
  .wrap {{ max-width: 1380px; margin: 0 auto; }}
  .doc-header {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 22px;
    margin-bottom: 18px;
  }}
  .doc-header h1 {{
    margin: 0 0 8px 0;
    font-size: 1.42rem;
  }}
  .summary-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px 18px;
    font-size: 0.9rem;
    color: var(--muted);
    margin-bottom: 10px;
  }}
  .preamble {{
    font-size: 0.84rem;
    color: #334155;
    background: #f8fafc;
    border-left: 4px solid #64748b;
    padding: 8px 12px;
    border-radius: 4px;
    margin: 8px 0 12px 0;
  }}
  .prompt-defaults {{
    font-size: 0.82rem;
    color: #334155;
    background: #f8fafc;
    border: 1px solid var(--border-soft);
    border-radius: 8px;
    padding: 10px 12px;
    display: grid;
    gap: 4px;
  }}
  .prompt-defaults code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
    font-size: 0.8rem;
    color: #0f172a;
    background: #e2e8f0;
    padding: 1px 5px;
    border-radius: 4px;
  }}
  .page-nav {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--border-soft);
  }}
  .nav-chip {{
    display: inline-flex;
    align-items: center;
    gap: 4px;
    text-decoration: none;
    font-size: 0.8rem;
    font-weight: 700;
    padding: 3px 8px;
    border-radius: 6px;
    border: 1px solid rgba(15, 23, 42, 0.12);
  }}
  .nav-chip small {{ font-weight: 600; opacity: 0.85; }}
  .nav-noshow {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 15px;
    height: 15px;
    border-radius: 999px;
    background: var(--danger);
    color: #ffffff;
    font-size: 0.7rem;
    font-weight: 800;
  }}
  .mode-nichijou {{ background: #e0f2fe; color: #0369a1; }}
  .mode-ero {{ background: #fce7f3; color: #9d174d; }}
  .mode-uniform {{ background: #e2e8f0; color: #1e293b; }}

  /* 固定設定テーブル */
  .fixed-section {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 20px;
    margin-bottom: 22px;
  }}
  .fixed-section h2 {{
    margin: 0 0 12px 0;
    font-size: 1.12rem;
  }}
  .fixed-section h3 {{
    margin: 14px 0 8px 0;
    font-size: 0.95rem;
    color: var(--muted);
  }}
  .fixed-empty-note {{
    margin: 0;
    font-size: 0.9rem;
    color: var(--muted);
  }}
  .fixed-kv-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 12px;
  }}
  .fixed-kv {{
    background: #f8fafc;
    border: 1px solid var(--border-soft);
    border-radius: 8px;
    padding: 10px 14px;
  }}
  .fixed-k {{
    font-size: 0.8rem;
    font-weight: 700;
    color: var(--muted);
    margin-bottom: 4px;
  }}
  .fixed-v {{
    font-size: 0.92rem;
    color: var(--ink);
  }}
  .pill {{
    display: inline-block;
    font-size: 0.74rem;
    font-weight: 700;
    padding: 1px 8px;
    border-radius: 999px;
    margin-left: 6px;
  }}
  .pill-ok {{ background: #dcfce7; color: #166534; }}
  .pill-muted {{ background: #e2e8f0; color: #475569; }}
  .table-scroll {{ overflow-x: auto; }}
  .fixed-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.84rem;
  }}
  .fixed-table th, .fixed-table td {{
    border: 1px solid var(--border-soft);
    padding: 5px 8px;
    text-align: left;
  }}
  .fixed-table th {{
    background: #f1f5f9;
    font-weight: 700;
  }}

  /* ページカード */
  .page-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 20px;
    margin-bottom: 24px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
  }}
  .page-head {{
    border-bottom: 1px solid var(--border-soft);
    padding-bottom: 12px;
    margin-bottom: 16px;
  }}
  .page-head-top {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 8px 14px;
    margin-bottom: 8px;
  }}
  .page-ident {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }}
  .page-num {{
    font-size: 1.28rem;
    font-weight: 900;
    color: var(--ink);
  }}
  .mode-pill {{
    display: inline-block;
    font-size: 0.78rem;
    font-weight: 800;
    padding: 2px 9px;
    border-radius: 999px;
    border: 1px solid rgba(15, 23, 42, 0.1);
  }}
  .tpl-id {{
    display: inline-block;
    background: #0f172a;
    color: #ffffff;
    font-size: 0.82rem;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 5px;
  }}
  .tpl-name {{
    font-size: 1.0rem;
    font-weight: 700;
  }}
  .page-stats {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    font-size: 0.8rem;
  }}
  .stat-chip {{
    background: #f1f5f9;
    color: #334155;
    padding: 2px 8px;
    border-radius: 6px;
    font-weight: 600;
  }}
  .energy-chip {{ color: #c2410c; background: #fff7ed; }}
  .page-role {{
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 8px;
    margin-top: 6px;
  }}
  .role-label {{
    font-size: 0.76rem;
    font-weight: 700;
    background: #0f172a;
    color: #ffffff;
    padding: 2px 7px;
    border-radius: 4px;
    white-space: nowrap;
  }}
  .role-text {{
    font-size: 1.02rem;
    font-weight: 700;
    color: var(--ink);
  }}
  .no-show-flag {{
    margin-top: 8px;
    padding: 6px 12px;
    border-radius: 6px;
    background: var(--danger-bg);
    border: 1px solid var(--danger-border);
    color: var(--danger);
    font-weight: 800;
    font-size: 0.9rem;
  }}
  .spec-role-meta {{
    margin-top: 6px;
    font-size: 0.8rem;
    color: var(--muted);
  }}

  /* 盤面図 */
  .board-stage {{
    display: flex;
    justify-content: center;
    background: #f8fafc;
    border: 1px solid var(--border-soft);
    border-radius: 10px;
    padding: 14px;
    margin-bottom: 16px;
  }}
  .board-svg {{
    width: 100%;
    max-width: 560px;
    height: auto;
    display: block;
    background: #ffffff;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.08);
  }}

  /* コマ一覧テーブル */
  .panel-list-wrap {{
    overflow-x: auto;
  }}
  .panel-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.86rem;
    table-layout: auto;
  }}
  .panel-table th, .panel-table td {{
    border: 1px solid var(--border-soft);
    padding: 8px 10px;
    vertical-align: top;
    text-align: left;
  }}
  .panel-table th {{
    background: #f1f5f9;
    color: #334155;
    font-weight: 700;
    font-size: 0.8rem;
    white-space: nowrap;
  }}
  .panel-row.is-star {{
    background: var(--star-bg);
  }}
  .col-ltr {{ width: 58px; text-align: center !important; white-space: nowrap; }}
  .ltr-badge {{
    display: inline-block;
    min-width: 34px;
    padding: 2px 7px;
    border-radius: 6px;
    background: #1e293b;
    color: #ffffff;
    font-weight: 800;
    font-size: 0.86rem;
    text-align: center;
  }}
  .ltr-star {{
    background: var(--star-border);
  }}
  .col-shape {{ width: 120px; white-space: nowrap; }}
  .shape-name {{ font-weight: 700; color: var(--ink); }}
  .shape-sub {{ font-size: 0.74rem; color: var(--muted); }}
  .col-cap {{ width: 155px; }}
  .cap-badge {{
    display: inline-block;
    font-size: 0.75rem;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 6px;
    line-height: 1.35;
  }}
  .cap-2p {{ background: #dcfce7; color: #166534; }}
  .cap-1p {{ background: #fef3c7; color: #92400e; }}
  .col-name {{ min-width: 240px; max-width: 340px; }}
  .col-prompt {{ min-width: 380px; }}
  .prompt-box {{
    display: flex;
    align-items: flex-start;
    gap: 8px;
  }}
  .prompt-text {{
    flex: 1;
    display: block;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
    font-size: 0.79rem;
    line-height: 1.48;
    background: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 7px 9px;
    color: #0f172a;
    white-space: pre-wrap;
    word-break: break-word;
    user-select: all;
  }}
  .panel-row.is-star .prompt-text {{
    background: #ffffff;
    border-color: #fdba74;
  }}
  .copy-btn {{
    flex-shrink: 0;
    cursor: pointer;
    border: 1px solid #94a3b8;
    background: #ffffff;
    color: #0f172a;
    font-size: 0.75rem;
    font-weight: 700;
    padding: 5px 9px;
    border-radius: 6px;
  }}
  .copy-btn:hover {{ background: #f1f5f9; }}
  .copy-btn.copied {{
    background: #16a34a;
    border-color: #16a34a;
    color: #ffffff;
  }}
  .lora-row {{
    margin-top: 5px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }}
  .lora-note {{
    font-size: 0.76rem;
    font-weight: 700;
    color: #475569;
  }}
  .mini-tag {{
    font-size: 0.7rem;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 999px;
  }}
  .tag-face {{ background: #dbeafe; color: #1d4ed8; }}
  .tag-ins {{ background: #fce7f3; color: #9d174d; }}
  footer {{
    text-align: center;
    font-size: 0.8rem;
    color: var(--muted);
    margin: 24px 0 12px 0;
  }}
</style>
</head>
<body>
<div class="wrap">
  <header class="doc-header">
    <h1>ネームビューア — {html.escape(parsed_name.title)}</h1>
    <div class="summary-row">
      <span>ページ数: <strong>{len(draws)}P</strong></span>
      <span>総コマ数: <strong>{total_panels}コマ</strong></span>
      <span>★見せゴマ: <strong>{total_star_panels}コマ</strong></span>
      <span>シーケンス/モード: <strong>{html.escape(seq_label)}</strong></span>
      <span>シード: <strong>{html.escape(str(seed_val))}</strong></span>
      <span>生成日時: {html.escape(generated_at)}</span>
    </div>
    {f'<div class="preamble">{preamble_html}</div>' if preamble_html else ''}
    <div class="prompt-defaults">
      <div><strong>白黒漫画スタイル文（BW）</strong>: <code>{html.escape(bw_text)}</code> <small>（出典: {html.escape(bw_source)}）</small></div>
      <div><strong>適用光源文</strong>: <code>{html.escape(lighting_text)}</code></div>
      <div><strong>人物アンカー文（--cast）</strong>: <code>{html.escape(cast_text)}</code></div>
    </div>
    <nav class="page-nav" aria-label="ページジャンプ">
      {"".join(nav_links)}
    </nav>
  </header>

  {fixed_table_html}

  <main>
    {"".join(page_cards)}
  </main>

  <footer>
    name_viewer.py により生成（盤面: {html.escape(str(board_dir))} ／ 仕様: {html.escape(spec_path.name)} ／ ネーム: {html.escape(name_path.name)}）
  </footer>
</div>
<script>
document.addEventListener('click', function (ev) {{
  var btn = ev.target.closest('.copy-btn');
  if (!btn) return;
  var targetId = btn.getAttribute('data-target');
  var el = document.getElementById(targetId);
  if (!el) return;
  var txt = el.textContent || '';
  function done() {{
    var orig = btn.textContent;
    btn.textContent = '済';
    btn.classList.add('copied');
    setTimeout(function () {{
      btn.textContent = orig;
      btn.classList.remove('copied');
    }}, 1100);
  }}
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(txt).then(done, function () {{
      fallbackCopy(txt);
      done();
    }});
  }} else {{
    fallbackCopy(txt);
    done();
  }}
}});
function fallbackCopy(txt) {{
  var ta = document.createElement('textarea');
  ta.value = txt;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try {{ document.execCommand('copy'); }} catch (e) {{}}
  document.body.removeChild(ta);
}}
</script>
</body>
</html>
"""

    stats = {
        "pages": len(draws),
        "total_panels": total_panels,
        "total_star_panels": total_star_panels,
        "empty_prompts": empty_prompts,
        "face_prompts": face_prompt_count,
        "insertion_prompts": insertion_prompt_count,
        "no_show_flag_pages": no_show_flag_pages,
        "fixed_table_present": ft.present,
        "lighting_effective": lighting_text,
        "lighting_from_spec": ft.lighting_from_spec,
        "bw_source": bw_source,
    }
    return html_doc, stats


# ==============================================================================
# CLI エントリポイント
# ==============================================================================

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ネームビューア：Grok 形式ネームを盤面図＋簡易 Krea プロンプト付き HTML に変換する（標準ライブラリのみ）"
    )
    parser.add_argument(
        "--board",
        type=Path,
        required=True,
        help="キットの出力フォルダ（draw_log.json を読む）",
    )
    parser.add_argument(
        "--spec",
        type=Path,
        default=None,
        help="layout_spec.md のパス（省略時は --board 内の layout_spec.md）",
    )
    parser.add_argument(
        "--name",
        type=Path,
        required=True,
        help="Grok 形式のネーム Markdown ファイル",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="出力先 HTML ファイルパス",
    )
    parser.add_argument(
        "--cast",
        type=str,
        default=DEFAULT_CAST,
        help=f"人物アンカー文（既定: '{DEFAULT_CAST}'）",
    )
    parser.add_argument(
        "--bw",
        type=str,
        default=None,
        help="先頭の白黒漫画スタイル文（省略時は gen_manga1.py の BW 定数または既定値）",
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=SCRIPT_DIR / "input",
        help="render_generic_layouts.py / README.txt がある入力ディレクトリ（既定: スクリプト同階層の input/）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    board_dir: Path = args.board.expanduser().resolve()
    spec_path: Path = (
        args.spec.expanduser().resolve()
        if args.spec is not None
        else (board_dir / "layout_spec.md")
    )
    name_path: Path = args.name.expanduser().resolve()
    out_path: Path = args.out.expanduser().resolve()
    input_dir: Path = args.input_dir.expanduser().resolve()

    try:
        draw_log = load_draw_log(board_dir)
        parsed_spec = parse_layout_spec(spec_path)
        parsed_name = parse_name_md(name_path)
        validate_board_and_name(draw_log, parsed_name)
    except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    W, H, templates = rlb.load_templates(input_dir)
    templates_by_tid = {t.tid: t for t in templates}
    bw_text, bw_source = resolve_bw_constant(args.bw)

    html_doc, stats = generate_viewer_html(
        draw_log=draw_log,
        parsed_spec=parsed_spec,
        parsed_name=parsed_name,
        templates_by_tid=templates_by_tid,
        W=W,
        H=H,
        bw_text=bw_text,
        bw_source=bw_source,
        cast_text=args.cast,
        board_dir=board_dir,
        spec_path=spec_path,
        name_path=name_path,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_doc, encoding="utf-8")

    # 自己チェックサマリ出力
    name_star_count = sum(
        1 for pg in parsed_name.pages.values() for pn in pg.panels if pn.has_star
    )
    print(f"Output HTML      : {out_path}")
    print(f"Pages / Panels   : {stats['pages']} pages / {stats['total_panels']} panels")
    print(f"Star Panels      : {stats['total_star_panels']} (name ★ count: {name_star_count})")
    print(f"Prompts          : {stats['total_panels'] - stats['empty_prompts']}/{stats['total_panels']} non-empty (face: {stats['face_prompts']}, insertion/prvpns: {stats['insertion_prompts']})")
    print(f"Fixed Table      : {'present' if stats['fixed_table_present'] else 'absent (fallback lighting)'}")
    print(f"Lighting         : {stats['lighting_effective']}")
    print(f"No-show Flag Pgs : {stats['no_show_flag_pages'] if stats['no_show_flag_pages'] else 'none'}")
    print(f"BW Source        : {stats['bw_source']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
