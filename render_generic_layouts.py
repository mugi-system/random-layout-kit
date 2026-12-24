# 汎用コマ割りテンプレート（空白の枠線画像）を描く。MOSSのレイアウト集のような一般形の束。
# 出力: panel_layout_templates_generic/ に T01〜T24 の PNG＋一覧シート＋README、ZIPも作る。
import os, zipfile
from PIL import Image, ImageDraw, ImageFont

BASE = os.path.expanduser("~/workspace/manga_editor")
OUT = os.path.join(BASE, "panel_layout_templates_generic")
os.makedirs(OUT, exist_ok=True)

W, H = 1024, 1536
GAP = 14
BW = 4
CAP = 64

# spec: [("r", pct) 全幅段 / ("s", pct) 左右分割段 / ("v", [幅%...]) 縦分割 /
#        ("tallL",) 左縦長+右2段 / ("tallR",) 右縦長+左2段 / ("diag",) 斜め大+下2段]
TEMPLATES = [
    ("T01", "3段均等", "導入・安定した提示", [("r", 33), ("r", 33), ("r", 34)]),
    ("T02", "4段均等", "日常・情報の多い場面", [("r", 25), ("r", 25), ("r", 25), ("r", 25)]),
    ("T03", "2段均等", "ゆっくり・重く進む場面", [("r", 50), ("r", 50)]),
    ("T04", "上大＋下2段", "提示→反応へ寄る", [("r", 50), ("r", 25), ("r", 25)]),
    ("T05", "上2段＋下大", "溜めて→下の決めへ", [("r", 25), ("r", 25), ("r", 50)]),
    ("T06", "大→中→小", "加速・畳みかけ", [("r", 50), ("r", 30), ("r", 20)]),
    ("T07", "小→中→大", "溜めて解放", [("r", 20), ("r", 30), ("r", 50)]),
    ("T08", "上大＋下・左右", "提示＋寄り・反応2つ", [("r", 55), ("s", 45)]),
    ("T09", "上・左右＋下大", "移行→体位・全体の提示", [("s", 45), ("r", 55)]),
    ("T10", "上大＋中・左右＋下", "見せ場を置いて細かく刻む", [("r", 40), ("s", 30), ("r", 30)]),
    ("T11", "縦2分割", "対峙・全身・縦の緊張", [("v", [50, 50])]),
    ("T12", "縦3分割", "3人の並列・視線の行き交い", [("v", [33, 33, 34])]),
    ("T13", "左縦長＋右2段", "全身を置いて反応2つ", [("tallL",)]),
    ("T14", "右縦長＋左2段", "全身から入って反応2つ", [("tallR",)]),
    ("T15", "全ページ大ゴマ", "決め・絶頂・転換", [("r", 100)]),
    ("T16", "大ゴマ＋下の帯", "決め＋余韻の小コマ", [("r", 85), ("r", 15)]),
    ("T17", "小・大・小", "見せ場を真ん中に挟む", [("r", 25), ("r", 50), ("r", 25)]),
    ("T18", "中段・左右", "応酬・対比をはさむ", [("r", 35), ("s", 30), ("r", 35)]),
    ("T19", "左右＋中段＋左右", "6コマ・会話や反応の応酬", [("s", 30), ("r", 40), ("s", 30)]),
    ("T20", "斜め大＋下2段", "速度感・場面転換", [("diag", 1)]),
    ("T21", "3段×左右（6コマ）", "情報の多い場面", [("s", 33), ("s", 33), ("s", 34)]),
    ("T22", "帯3連＋下大", "時間経過の連なり→提示", [("r", 20), ("r", 20), ("r", 20), ("r", 40)]),
    ("T23", "2段＋下・左右", "流れ→寄り2つで締める", [("r", 40), ("r", 30), ("s", 30)]),
    ("T24", "上大＋細部3段", "提示→パーツ・細部を刻む", [("r", 40), ("r", 20), ("r", 20), ("r", 20)]),
    ("T25", "斜め2段（平行）", "傾いた流れ・不安定さ", [("slant", [50, 50], 1)]),
    ("T26", "斜め3段（平行）", "畳みかける速度感", [("slant", [33, 33, 34], 1)]),
    ("T27", "中段・斜め", "通常の流れに速度のアクセント", [("midslant",)]),
    ("T28", "斜め大＋下・左右", "動きの提示＋反応2つ", [("slanttop_split", 1)]),
    ("T29", "斜め縦割り", "対峙・すれ違い・落下感", [("vdiag",)]),
    ("T30", "全ページ斜め2分割", "大きな転換・衝撃", [("fulldiag",)]),
    ("T31", "斜め2段（逆傾斜）", "逆向きの流れ・上昇感", [("slant", [50, 50], -1)]),
    ("T32", "斜め大（逆傾斜）＋下2段", "逆向きの速度・場面転換", [("diag", -1)]),
    ("T33", "大ゴマ＋左下インセット", "全体＋反応・細部の差し込み", [("inset_lb",)]),
    ("T34", "上大＋食い込み小コマ＋下段", "提示→差し込み→続き", [("inset_straddle",)]),
    ("T35", "大ゴマ＋左上・顔インセット", "全身・全体＋顔の決め", [("inset_tl",)]),
    ("T36", "2段＋段またぎ縦インセット", "流れの途中に細部を差す", [("inset_vstraddle",)]),
    ("T37", "上・断ち切り大ゴマ＋下2段", "抜けのある提示→反応", [("bleed_top",)]),
    ("T38", "全面断ち切り大ゴマ＋下の帯", "決め＋余韻（断ち切り）", [("bleed_full",)]),
    ("T39", "左・断ち切り縦大ゴマ＋右2段", "反応2つ→全体へ抜ける", [("bleed_left",)]),
    ("T40", "大ゴマ＋小刻み6（7コマ）", "見せ場＋細かい刻み", [("r", 40), ("sx", 30, [33, 33, 34]), ("sx", 30, [33, 33, 34])]),
    ("T41", "上3連＋中大＋下3連（7コマ）", "刻み→見せ場→刻み", [("sx", 20, [33, 33, 34]), ("r", 45), ("sx", 35, [33, 33, 34])]),
    ("T42", "小刻み6連→下大（7コマ）", "畳みかけて決めへ", [("sx", 16, [33, 33, 34]), ("sx", 16, [33, 33, 34]), ("r", 68)]),
    ("T43", "応酬8コマ（幅交互）", "会話・反応の応酬", [("sx", 25, [60, 40]), ("sx", 25, [40, 60]), ("sx", 25, [60, 40]), ("sx", 25, [40, 60])]),
    ("T44", "主70・反応30＋下大", "見せる側と反応の格差", [("sx", 45, [70, 30]), ("r", 55)]),
    ("T45", "小30→主70＋下段", "小さい反応から主へ", [("sx", 50, [30, 70]), ("r", 50)]),
    ("T46", "主50・反応25・25＋下段", "主＋反応2つを小さく", [("sx", 55, [50, 25, 25]), ("r", 45)]),
    ("T47", "不等2段（70:30／30:70）", "段ごとに主が入れ替わる", [("sx", 50, [70, 30]), ("sx", 50, [30, 70])]),
    ("T48", "通常段＋目の帯＋通常段", "目だけの帯を挟む", [("r", 40), ("r", 12), ("r", 48)]),
    ("T49", "会話段＋無音の細帯＋寄り段", "沈黙の間を挟む", [("r", 38), ("r", 10), ("r", 24), ("r", 28)]),
    ("T50", "上段＋細帯＋下・左右", "細部を挟んで寄り2つ", [("r", 42), ("r", 12), ("s", 46)]),
]

def font(sz, bold=True):
    p = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"
    if os.path.exists(p):
        return ImageFont.truetype(p, sz, index=0)
    return ImageFont.load_default()

F_LET, F_CAP = font(44), font(30)

def frame(dr, x, y, w, h, letter):
    dr.rectangle([x, y, x + w - 1, y + h - 1], fill="white", outline="black", width=BW)
    dr.text((x + 14, y + 8), letter, fill=(110, 110, 110), font=F_LET)

def line(dr, x0, y0, x1, y1):
    dr.line([x0, y0, x1, y1], fill="black", width=BW)

def render_custom(dr, kind, letters):
    # インセット・食い込み系：土台のコマを描いてから、小コマを白塗りで重ねる
    if kind == "inset_lb":
        frame(dr, 0, 0, W, H, next(letters))
        frame(dr, 0, int(H * 0.66), int(W * 0.44), int(H * 0.34), next(letters))
        return True
    if kind == "inset_tl":
        frame(dr, 0, 0, W, H, next(letters))
        frame(dr, 0, 0, int(W * 0.40), int(H * 0.30), next(letters))
        # 土台Aの文字はインセットに隠れるため、右上に打ち直す
        dr.text((W - 60, 8), "A", fill=(110, 110, 110), font=F_LET)
        return True
    if kind == "inset_straddle":
        frame(dr, 0, 0, W, int(H * 0.56) - GAP, next(letters))
        frame(dr, 0, int(H * 0.58), W, H - int(H * 0.58) - GAP, "C")
        frame(dr, int(W * 0.58), int(H * 0.44), int(W * 0.42), int(H * 0.26), next(letters))
        return True
    if kind == "inset_vstraddle":
        frame(dr, 0, 0, W, int(H * 0.48) - GAP, next(letters))
        frame(dr, 0, int(H * 0.50), W, H - int(H * 0.50) - GAP, next(letters))
        frame(dr, 0, int(H * 0.36), int(W * 0.28), int(H * 0.30), "C")
        return True
    # 断ち切り系：ページ端に抜ける側は枠線を描かない（内側の仕切り線のみ）
    if kind == "bleed_top":
        yb = int(H * 0.52)
        line(dr, 0, yb, W, yb)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        frame(dr, 0, yb + GAP, W, int(H * 0.24) - GAP, next(letters))
        frame(dr, 0, yb + int(H * 0.24) + GAP, W, H - yb - int(H * 0.24) - GAP, next(letters))
        return True
    if kind == "bleed_full":
        yb = int(H * 0.85)
        line(dr, 0, yb, W, yb)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        frame(dr, 0, yb + GAP, W, H - yb - GAP, next(letters))
        return True
    if kind == "bleed_left":
        sw = (W - GAP) // 2
        frame(dr, W - sw, 0, sw, H // 2 - GAP, next(letters))
        frame(dr, W - sw, H // 2, sw, H // 2 - GAP, next(letters))
        # 左の縦大ゴマ：右辺だけ線を引き、外側（左・上・下）は抜ける
        line(dr, W - sw - GAP, 0, W - sw - GAP, H)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        return True
    return False

def render(spec):
    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    letters = iter("ABCDEFGHIJKLMNOP")
    if render_custom(dr, spec[0][0], letters):
        return img
    kind = spec[0][0]
    if kind == "v":
        widths = spec[0][1]
        # 右の列から読む
        xs = []
        x = W
        for wp in reversed(widths):
            wdt = int(W * wp / 100)
            x -= wdt
            xs.append((x, wdt))
        for (x, wdt) in xs:
            frame(dr, x + GAP // 2, 0, wdt - GAP, H, next(letters))
    elif kind in ("tallL", "tallR"):
        sw = (W - GAP) // 2
        if kind == "tallL":
            # 読み順: 右上→右下→左縦長
            frame(dr, W - sw, 0, sw, H // 2 - GAP, next(letters))
            frame(dr, W - sw, H // 2, sw, H // 2 - GAP, next(letters))
            frame(dr, 0, 0, W - sw - GAP, H, next(letters))
        else:
            # 読み順: 右縦長→左上→左下
            frame(dr, W - sw, 0, sw, H, next(letters))
            frame(dr, 0, 0, W - sw - GAP, H // 2 - GAP, next(letters))
            frame(dr, 0, H // 2, W - sw - GAP, H // 2 - GAP, next(letters))
    elif kind == "diag":
        # 斜めの大ゴマ＋下2段。dir=1: 下辺が左下がり / dir=-1: 右下がり
        d = spec[0][1]
        yl, yr = (int(H * 0.48), int(H * 0.40)) if d == 1 else (int(H * 0.40), int(H * 0.48))
        dr.polygon([(0, 0), (W, 0), (W, yr), (0, yl)], fill="white", outline="black", width=BW)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        y = max(yl, yr) + GAP
        frame(dr, 0, y, W, int(H * 0.26) - GAP, next(letters))
        y += int(H * 0.26)
        frame(dr, 0, y, W, H - y - GAP, next(letters))
    elif kind == "slant":
        # 平行に傾けた段の積み重ね。内部の仕切りが全部同じ向きに斜め
        pcts, d = spec[0][1], spec[0][2]
        m = 110 * d  # 右端での縦ずれ（+で右下がり）
        total = sum(pcts)
        bounds = [0]
        acc = 0
        for p in pcts:
            acc += p
            bounds.append(int(H * acc / total))
        for i in range(len(pcts)):
            yt, yb = bounds[i], bounds[i + 1]
            gt = GAP // 2 if i > 0 else 0
            gb = GAP // 2 if i < len(pcts) - 1 else 0
            # 仕切り線: y(x) = base + m * (x/W - 0.5)
            t_l, t_r = yt - m // 2 + gt, yt + m // 2 + gt
            b_l, b_r = yb - m // 2 - gb, yb + m // 2 - gb
            if i == 0:
                t_l, t_r = 0, 0
            if i == len(pcts) - 1:
                b_l, b_r = H, H
            dr.polygon([(0, t_l), (W, t_r), (W, b_r), (0, b_l)], fill="white", outline="black", width=BW)
            dr.text((14, t_l + 8), next(letters), fill=(110, 110, 110), font=F_LET)
    elif kind == "midslant":
        # 上・通常／中・斜め（帯）／下・通常
        frame(dr, 0, 0, W, int(H * 0.32) - GAP, next(letters))
        yl, yr = int(H * 0.60), int(H * 0.52)
        dr.polygon([(0, int(H * 0.34)), (W, int(H * 0.42)), (W, yr), (0, yl)], fill="white", outline="black", width=BW)
        dr.text((14, int(H * 0.35)), next(letters), fill=(110, 110, 110), font=F_LET)
        y = yl + GAP
        frame(dr, 0, y, W, H - y - GAP, next(letters))
    elif kind == "slanttop_split":
        d = spec[0][1]
        yl, yr = (int(H * 0.52), int(H * 0.44)) if d == 1 else (int(H * 0.44), int(H * 0.52))
        dr.polygon([(0, 0), (W, 0), (W, yr), (0, yl)], fill="white", outline="black", width=BW)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        y = max(yl, yr) + GAP
        sw = (W - GAP) // 2
        frame(dr, W - sw, y, sw, H - y - GAP, next(letters))
        frame(dr, 0, y, W - sw - GAP, H - y - GAP, next(letters))
    elif kind == "vdiag":
        # 縦の仕切りが斜め（上では左寄り、下では右寄り）。右のコマが先
        xt, xb = int(W * 0.40), int(W * 0.60)
        dr.polygon([(xt, 0), (W, 0), (W, H), (xb, H)], fill="white", outline="black", width=BW)
        dr.text((W - 60, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        dr.polygon([(0, 0), (xt, 0), (xb, H), (0, H)], fill="white", outline="black", width=BW)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
    elif kind == "fulldiag":
        # ページ全体を斜めに2分割。右側のコマが先
        xt, xb = int(W * 0.28), int(W * 0.72)
        dr.polygon([(xt, 0), (W, 0), (W, H), (xb, H)], fill="white", outline="black", width=BW)
        dr.text((W - 60, 8), next(letters), fill=(110, 110, 110), font=F_LET)
        dr.polygon([(0, 0), (xt, 0), (xb, H), (0, H)], fill="white", outline="black", width=BW)
        dr.text((14, 8), next(letters), fill=(110, 110, 110), font=F_LET)
    else:
        total = sum(r[1] for r in spec)
        y = 0
        for r in spec:
            rh = int(H * r[1] / total)
            if r[0] == "r":
                frame(dr, 0, y, W, rh - GAP, next(letters))
            elif r[0] == "sx":  # 幅リストは読み順（右が先）。幅%はその順に右から並べる
                widths = r[2]
                x = W
                for wp in widths:
                    wdt = int(W * wp / 100)
                    frame(dr, x - wdt + GAP // 2, y, wdt - GAP, rh - GAP, next(letters))
                    x -= wdt
            else:  # "s": 右が先
                sw = (W - GAP) // 2
                frame(dr, W - sw, y, sw, rh - GAP, next(letters))
                frame(dr, 0, y, W - sw - GAP, rh - GAP, next(letters))
            y += rh
    return img

files = []
for tid, label, use, spec in TEMPLATES:
    page = Image.new("RGB", (W, H + CAP), "white")
    page.paste(render(spec), (0, 0))
    dr = ImageDraw.Draw(page)
    cap = f"{tid} ｜ {label}"
    bb = dr.textbbox((0, 0), cap, font=F_CAP)
    dr.text(((W - (bb[2] - bb[0])) / 2, H + 12), cap, fill="black", font=F_CAP)
    name = f"template_{tid}.png"
    page.save(os.path.join(OUT, name))
    files.append(name)

cols = 6
rows_n = (len(files) + cols - 1) // cols
tw = 256
th = int(tw * (H + CAP) / W)
sheet = Image.new("RGB", (cols * tw + (cols + 1) * 10, rows_n * th + (rows_n + 1) * 10), (230, 230, 230))
for i, name in enumerate(files):
    im = Image.open(os.path.join(OUT, name)).resize((tw, th))
    sheet.paste(im, (10 + (i % cols) * (tw + 10), 10 + (i // cols) * (th + 10)))
sheet.save(os.path.join(OUT, "templates_contact_sheet.png"))

lines = [f"汎用コマ割りテンプレート（空白の枠線画像）{len(TEMPLATES)}種", "",
         "特定の作品の割り付けではなく、一般形のパターン集。",
         "Grok へネーム・コマ割り設計を頼むとき、依頼文と一緒に画像を渡すための束。",
         "各コマ左上の A・B・C… は読み順（右→左、上→下）。", ""]
for tid, label, use, _ in TEMPLATES:
    lines.append(f"{tid} ｜ {label} ｜ {use}")
lines += ["", "使い方：新しい話の場面に合う型を Grok が選ぶための語彙として渡す。",
          "型そのものを全ページに強制するものではない。"]
with open(os.path.join(OUT, "README.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")

zpath = os.path.join(BASE, "panel_layout_templates_generic.zip")
with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
    z.write(os.path.join(OUT, "README.txt"), "README.txt")
    for name in files:
        z.write(os.path.join(OUT, name), name)
    z.write(os.path.join(OUT, "templates_contact_sheet.png"), "templates_contact_sheet.png")

print("templates:", len(files))
print("zip:", zpath, os.path.getsize(zpath), "bytes")
with zipfile.ZipFile(zpath) as z:
    print("entries:", len(z.namelist()))
