#!/usr/bin/env python3
"""
フィルムカメラの日付焼き込み（クォーツデート）再現スクリプト

使い方:
  python3 film_date_stamp.py photo.jpg                 # EXIF撮影日で 26 12 27
  python3 film_date_stamp.py photo.jpg --date 2026-12-27
  python3 film_date_stamp.py *.jpg --style orange      # amber(黄橙) / orange(橙赤)
  python3 film_date_stamp.py photo.jpg --height 0.032 --right 0.08 --bottom 0.075

出力は元ファイル名 + _dated.jpg（元画像は変更しない）。
フォント不要: 7セグメントを図形として描画する。
合成はリニアRGBでの加算＋フィルム肩のソフトクリップ。
明るい背景では自然に消え、暗い背景では芯が白っぽく飛ぶ。
"""
import argparse, math, os, sys
from datetime import datetime
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# 7セグメント: a b c d e f g
SEG = {
    '0': 'abcdef', '1': 'bc', '2': 'abged', '3': 'abgcd', '4': 'fgbc',
    '5': 'afgcd', '6': 'afgedc', '7': 'abc', '8': 'abcdefg', '9': 'abfgcd',
    ' ': '', "'": 'a',  # アポストロフィは上部セグメントのみ（短く描く）
}
STYLES = {
    # 添付1・2枚目の黄橙系 / 3・4枚目の橙赤系（スキャンの褪せ込みの実測寄り）
    'amber':  dict(glow=(255, 138, 10),  core=(255, 226, 160), strength=1.05),
    'orange': dict(glow=(255, 82, 22),   core=(255, 196, 160), strength=1.0),
}

def seg_polygons(x, y, w, h, t, ch):
    """1桁分のセグメント多角形（先端が尖り、継ぎ目に隙間がある形）"""
    g = t * 0.42                      # 継ぎ目の隙間
    hh = h / 2
    polys = {}
    # 横セグメント (a, g, d)
    for name, cy in (('a', y + t/2), ('g', y + hh), ('d', y + h - t/2)):
        polys[name] = [(x+g, cy), (x+t*0.7, cy-t/2), (x+w-t*0.7, cy-t/2),
                       (x+w-g, cy), (x+w-t*0.7, cy+t/2), (x+t*0.7, cy+t/2)]
    # 縦セグメント (f, b, e, c)
    for name, cx, cy0, cy1 in (('f', x+t/2, y, y+hh), ('b', x+w-t/2, y, y+hh),
                               ('e', x+t/2, y+hh, y+h), ('c', x+w-t/2, y+hh, y+h)):
        polys[name] = [(cx, cy0+g), (cx+t/2, cy0+t*0.7), (cx+t/2, cy1-t*0.7),
                       (cx, cy1-g), (cx-t/2, cy1-t*0.7), (cx-t/2, cy0+t*0.7)]
    if ch == "'":  # 短い斜めバー
        return [[(x+t*0.2, y+t*1.1), (x+t*1.1, y), (x+t*1.7, y), (x+t*0.8, y+t*1.1)]]
    return [polys[s] for s in SEG.get(ch, '')]

def render_mask(text, digit_h, slant_deg=3.0, ss=4, spacing=0.72):
    """テキスト全体のマスク（0..1 float）。固定幅セル＋空白セルで字間を作る"""
    cell_w = digit_h * spacing        # 桁送り（桁幅0.54に対して既定0.72、字間は桁高の18%）
    digit_w = digit_h * 0.54
    t = digit_h * 0.145               # セグメント太さ（実測 12-18%）
    W = int(cell_w * len(text) + digit_h * 0.3)
    H = int(digit_h * 1.25)
    img = Image.new('L', (W*ss, H*ss), 0)
    dr = ImageDraw.Draw(img)
    rng = np.random.default_rng(7)
    for i, ch in enumerate(text):
        if ch == ' ':
            continue
        x = (i * cell_w + digit_h * 0.12) * ss
        y = digit_h * 0.12 * ss
        # 桁ごとの明るさムラ ±6%
        v = int(255 * rng.uniform(0.94, 1.0))
        for poly in seg_polygons(x, y, digit_w*ss, digit_h*ss, t*ss, ch):
            dr.polygon(poly, fill=v)
    # 前傾スラント（上部が右へ）。PILのAFFINEは逆写像なので符号に注意:
    # 出力(x,y) ← 入力(x + shear*y, y) で、下部ほど左へ寄る＝上部が右へ倒れる
    shear = math.tan(math.radians(slant_deg))
    img = img.transform(img.size, Image.AFFINE,
                        (1, shear, 0, 0, 1, 0),
                        resample=Image.BILINEAR)
    img = img.resize((W, H), Image.LANCZOS)
    return np.asarray(img).astype(np.float32) / 255.0

def blur_mask(mask, sigma):
    if sigma <= 0.05:
        return mask
    im = Image.fromarray((np.clip(mask, 0, 1)*255).astype(np.uint8))
    im = im.filter(ImageFilter.GaussianBlur(sigma))
    return np.asarray(im).astype(np.float32) / 255.0

def srgb_to_lin(a):
    return np.where(a <= 0.04045, a/12.92, ((a+0.055)/1.055)**2.4)

def lin_to_srgb(a):
    a = np.clip(a, 0, 1)
    return np.where(a <= 0.0031308, a*12.92, 1.055*a**(1/2.4)-0.055)

def stamp(base_img, text, style='amber', height_ratio=0.032,
          right_ratio=0.08, bottom_ratio=0.075, grain=0.14, seed=1, spacing=0.72,
          rotate_portrait=True):
    W, H = base_img.size
    portrait = rotate_portrait and H > W
    # 桁高は短辺基準（フィルム枠の物理寸法に対応）。縦長では短辺=幅
    digit_h = max(10.0, (W if portrait else H) * height_ratio)
    mask = render_mask(text, digit_h, spacing=spacing)
    if portrait:
        # 反時計回りに90°回転: 右の長辺に沿って下から上へ読む向き
        mask = np.rot90(mask, 1)
    pad = int(digit_h * 0.8)          # ハレーションが切れないよう余白を足す
    mask = np.pad(mask, pad)
    mh, mw = mask.shape
    if portrait:
        # 右辺からの距離=横長時の下余白、上端の余白=横長時の右余白（右上に配置）
        x1 = int(W * (1 - bottom_ratio)) + pad; x0 = x1 - mw
        y0 = int(H * right_ratio) - pad; y1 = y0 + mh
    else:
        x1 = int(W * (1 - right_ratio)) + pad; x0 = x1 - mw
        y1 = int(H * (1 - bottom_ratio)) + pad; y0 = y1 - mh
    # 画像からはみ出す場合は切り取る
    cx0, cy0 = max(x0, 0), max(y0, 0)
    cx1, cy1 = min(x1, W), min(y1, H)
    mask = mask[cy0-y0:cy0-y0+(cy1-cy0), cx0-x0:cx0-x0+(cx1-cx0)]

    st = STYLES[style]
    # 2スケールのぼかし: 芯（狭い）とハレーション（広い、Rほど広がる）
    core = blur_mask(mask, digit_h * 0.020)
    core = np.clip(core * 1.9 - 0.55, 0, 1)          # 芯だけ残す（距離の近似）
    glow = np.stack([blur_mask(mask, digit_h * s)
                     for s in (0.115, 0.092, 0.070)], axis=-1)
    # 粒子感: マスクにノイズを掛けて背景の質感を透かす
    rng = np.random.default_rng(seed)
    noise = 1.0 - grain * rng.random(mask.shape).astype(np.float32)
    core *= noise
    glow *= noise[..., None]

    glow_col = srgb_to_lin(np.array(st['glow'], np.float32)/255.0)
    core_col = srgb_to_lin(np.array(st['core'], np.float32)/255.0)
    light = (glow * glow_col * 0.50 + core[..., None] * core_col * 1.15) * st['strength']

    arr = np.asarray(base_img.convert('RGB')).astype(np.float32) / 255.0
    roi = srgb_to_lin(arr[cy0:cy1, cx0:cx1])
    # 加算露光＋フィルム肩: out = 1 - (1-base) * exp(-light)
    out = 1.0 - (1.0 - roi) * np.exp(-light * 2.2)
    arr[cy0:cy1, cx0:cx1] = lin_to_srgb(out)
    return Image.fromarray((np.clip(arr, 0, 1)*255).astype(np.uint8))

def exif_date(img):
    try:
        ex = img.getexif()
        ifd = ex.get_ifd(0x8769)
        for tag in (36867, 36868):      # DateTimeOriginal / Digitized
            if tag in ifd:
                return datetime.strptime(str(ifd[tag])[:19], '%Y:%m:%d %H:%M:%S')
        if 306 in ex:
            return datetime.strptime(str(ex[306])[:19], '%Y:%m:%d %H:%M:%S')
    except Exception:
        pass
    return None

def format_date(dt):
    # YY␣MM␣DD（アポストロフィなし、1桁は十の位を空白にする固定幅セル）
    return "%02d %2d %2d" % (dt.year % 100, dt.month, dt.day)

def main():
    ap = argparse.ArgumentParser(description='フィルム風 日付焼き込み')
    ap.add_argument('files', nargs='+')
    ap.add_argument('--date', help='YYYY-MM-DD（省略時はEXIF撮影日）')
    ap.add_argument('--style', choices=STYLES, default='amber')
    ap.add_argument('--height', type=float, default=0.032, help='桁高/画像高')
    ap.add_argument('--right', type=float, default=0.08, help='右余白/画像幅')
    ap.add_argument('--bottom', type=float, default=0.075, help='下余白/画像高')
    ap.add_argument('--spacing', type=float, default=0.72, help='桁送り/桁高（大きいほど字間が開く）')
    ap.add_argument('--no-rotate-portrait', action='store_true',
                    help='縦長画像でも回転せず右下に横書きする')
    a = ap.parse_args()
    for path in a.files:
        img = Image.open(path)
        dt = (datetime.strptime(a.date, '%Y-%m-%d') if a.date
              else exif_date(img) or datetime.fromtimestamp(os.path.getmtime(path)))
        out = stamp(img, format_date(dt), a.style, a.height, a.right, a.bottom, spacing=a.spacing, rotate_portrait=not a.no_rotate_portrait)
        root, _ = os.path.splitext(path)
        dst = root + '_dated.jpg'
        out.save(dst, quality=92)
        print(dst, format_date(dt))

if __name__ == '__main__':
    main()
