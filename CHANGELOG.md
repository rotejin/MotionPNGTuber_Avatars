# 変更履歴 / Changelog

このリポジトリの主な変更を記録します。
All notable changes to this repository are recorded here.

## Unreleased

- リポジトリの検査（`tools/check_repo.py`）の抜け穴を直した。`assets/` の直下やリポジトリの直下の想定外のファイル、シンボリックリンク、主の動画以外の MP4・PNG の中身、壊れた JSON、`mouth_track.json` の型（`fps` が文字列や `NaN`、`frames` が辞書など）、README の一覧に残った古いアバター、大文字小文字が違うファイル名やリンク（Windows では開けても、GitHub とプレイヤーでは開けない）を見つけられなかった。`mouth_track.json` の全体が配列だったり、README が UTF-8 でなかったりすると、トレースバックで止まっていた。
- 検査そのものの自動テスト（`tests/test_check_repo.py`）を足し、CI で動かすようにした。
- Issue の案内に、自分のアバターの作り方（MotionPNGTuber）の Issue へのリンクを足した。

Fixed the holes in the repository checks (`tools/check_repo.py`): unexpected files directly under `assets/` or the repository root, symbolic links, the contents of MP4 and PNG files other than the main video, broken JSON, the types in `mouth_track.json` (such as `fps` as a string or `NaN`, or `frames` as an object), avatars still listed in the README after removal, and file names or links whose case differs (they open on Windows but not on GitHub or in the player). A `mouth_track.json` that is an array or a README that is not UTF-8 used to stop the check with a traceback. Added tests for the checks, run by CI, and a link to the MotionPNGTuber issues for making your own avatar.

## 2026-11-28

- README のアバター一覧に、同梱の 3 体を載せた。
- セキュリティポリシー、サポートの案内、Issue のテンプレートを足した。
- リポジトリの検査（`tools/check_repo.py`）と、GitHub Actions での自動検査を足した。

Listed the three bundled avatars in the README, and added a security policy, a support guide, an issue template, repository checks (`tools/check_repo.py`) and CI.

## 2026-01-19

- アバター `20260119` と `2026011902` を追加。 / Added the avatars `20260119` and `2026011902`.

## 2026-01-18

- 最初の公開。アバター `20260118` を追加。 / First public version, with the avatar `20260118`.
