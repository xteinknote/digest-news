# ダイジェストニュース (Digest News)

Xteink X4 Pro の InkApp「ダイジェストニュース」向けダイジェスト配信リポジトリ。

- `digest.json` — アプリが取得する当日のダイジェストニュース（見出し＋短い要約、川崎の天気、ドル円）
- `gen_digest.py` — RSS (NHK経済／日経ビジネス／東洋経済オンライン／ダイヤモンド・オンライン／ITmediaビジネス) + Open-Meteo+Frankfurter から `digest.json` を生成（標準ライブラリのみ）
- `.github/workflows/daily.yml` — 毎朝6時 (JST) に自動生成してコミット

配信URL:
https://xteinknote.github.io/digest-news/digest.json

見出しと要約は各配信元のRSSをもとにしています。本文は各社のサイトでご覧ください。
