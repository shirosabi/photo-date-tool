# photo-date-tool

写真にフィルムカメラのクォーツ日付風スタンプ（7セグメントLED表示）を焼き込むツール。

- `index.html` — ブラウザ版。画像を選ぶとEXIF撮影日を読み取り、その場で適用して保存できる。処理はブラウザ内で完結し、画像は外に送信されない
- `film_date_stamp.py` — Python版（Pillow）。`python3 film_date_stamp.py photo.jpg --style orange`

仕様: 桁高さは短辺の3.2%、前傾3°、字間0.72×桁高、アポストロフィなし（`26 12 27`）。縦長画像では右上・長辺に沿って回転配置。黄橙（amber）/橙赤（orange）切替可。
