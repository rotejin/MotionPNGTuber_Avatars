# セキュリティポリシー / Security Policy

## 対象のバージョン

`main` ブランチを対象に修正します。

## 脆弱性の報告

**脆弱性の詳しい内容を、公開の Issue に書かないでください。**

このリポジトリの **Security** タブ → **Report a vulnerability** から、非公開で報告してください（GitHub の Private vulnerability reporting）。

この方法が使えない場合は、作者の X（[@rotejin](https://x.com/rotejin)）に DM で連絡してください。

書いてほしいこと:

- 影響のあるファイル
- 再現の手順
- 期待した動作と、実際の動作
- OS と、ブラウザのバージョン

## このリポジトリの中身（安全面）

- 入っているのは、アバターの素材だけです: 動画（MP4）、画像（PNG）、口の位置のデータ（`mouth_track.json`）、説明の文書（Markdown）。
- **プログラムは、素材には入っていません。** 実行ファイルやスクリプトを、アバターのフォルダに置くことはありません（`tools/check_repo.py` が、リポジトリ全体で、置いてよい場所に置いてよい名前・種類のファイルだけか、シンボリックリンクが無いかと、PNG・MP4・JSON が壊れていない名前どおりの中身か、文書などが UTF-8 の文字かを調べます）。
- `tools/check_repo.py` は、リポジトリの中身を調べるための道具です。Python の標準ライブラリだけで動き、ファイルを読むだけで、通信や書き込みはしません（git があれば、ファイルの一覧を git から取ります）。素材を使うだけなら、動かす必要はありません。
- 素材を読み込んで動かすのは [MotionPNGTuber Player](https://github.com/rotejin/MotionPNGTuber_Player) です。プレイヤーの不具合や脆弱性は、プレイヤーのリポジトリへ報告してください。

## English

Please do not post vulnerability details in public issues. Use **Security → Report a vulnerability** (GitHub private vulnerability reporting) in this repository. If that is not possible, send a direct message to [@rotejin](https://x.com/rotejin) on X.

This repository contains avatar assets only: videos (MP4), images (PNG), mouth tracking data (`mouth_track.json`) and documents. No programs are included in the assets. `tools/check_repo.py` only reads the files in the repository to check them (only the allowed files in the allowed places, no symbolic links, PNG, MP4 and JSON files that are complete and what their names say, and documents in UTF-8); it uses the Python standard library (and git, if available, to list the files) and makes no network connections. The assets are played by [MotionPNGTuber Player](https://github.com/rotejin/MotionPNGTuber_Player); report problems in the player to its repository.
