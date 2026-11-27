"""リポジトリの検査。標準ライブラリだけで動きます。

    python tools/check_repo.py

調べること:
- assets/ の各アバターのフォルダに、必要なファイルがそろっている
- mouth_track.json が JSON として読めて、必要な項目がある
- PNG・MP4 が、名前どおりの形式のファイルである
- 置いてよい種類のファイルだけが入っている（実行ファイルなどが混ざっていない）
- README.md のアバター一覧に、全部のアバターが載っている
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")

REQUIRED_MOUTH = ("closed.png", "open.png")
TRACK_KEYS = ("fps", "width", "height", "frames")
ALLOWED_EXTENSIONS = (".md", ".png", ".mp4", ".json")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

problems = []
checked = 0


def problem(message):
    problems.append(message)


def head(path, size):
    with open(path, "rb") as f:
        return f.read(size)


def check_avatar(name):
    folder = os.path.join(ASSETS, name)
    where = "assets/" + name

    readme = os.path.join(folder, "README.md")
    if not os.path.isfile(readme):
        problem(where + ": README.md がありません（作者・ライセンス・利用条件を書きます）")
    else:
        with open(readme, encoding="utf-8") as f:
            text = f.read()
        for heading in ("## 作者", "## ライセンス", "## 利用条件"):
            if heading not in text:
                problem(where + "/README.md: 「" + heading + "」の見出しがありません")

    videos = [f for f in os.listdir(folder) if f.endswith("_mouthless_h264.mp4")]
    if len(videos) != 1:
        problem(where + ": *_mouthless_h264.mp4 は 1 つだけ置きます（今は %d 個）" % len(videos))
    for video in videos:
        # MP4 は、先頭から 4 バイト目に ftyp が入る
        if head(os.path.join(folder, video), 12)[4:8] != b"ftyp":
            problem(where + "/" + video + ": MP4 のファイルではありません")

    track = os.path.join(folder, "mouth_track.json")
    if not os.path.isfile(track):
        problem(where + ": mouth_track.json がありません")
    else:
        try:
            with open(track, encoding="utf-8") as f:
                data = json.load(f)
        except (ValueError, UnicodeDecodeError) as e:
            problem(where + "/mouth_track.json: JSON として読めません（" + str(e) + "）")
        else:
            for key in TRACK_KEYS:
                if key not in data:
                    problem(where + "/mouth_track.json: 「" + key + "」がありません")
            if not data.get("frames"):
                problem(where + "/mouth_track.json: frames が空です")

    for image in REQUIRED_MOUTH:
        if not os.path.isfile(os.path.join(folder, "mouth", image)):
            problem(where + "/mouth: " + image + " がありません")

    for current, _, files in os.walk(folder):
        for file in files:
            path = os.path.join(current, file)
            shown = os.path.relpath(path, ROOT).replace(os.sep, "/")
            extension = os.path.splitext(file)[1].lower()
            if extension not in ALLOWED_EXTENSIONS:
                problem(shown + ": 置けるのは " + " ".join(ALLOWED_EXTENSIONS) + " だけです")
            elif extension == ".png" and head(path, 8) != PNG_SIGNATURE:
                problem(shown + ": PNG のファイルではありません")


def main():
    global checked
    if not os.path.isdir(ASSETS):
        problem("assets/ がありません")
        avatars = []
    else:
        avatars = sorted(d for d in os.listdir(ASSETS) if os.path.isdir(os.path.join(ASSETS, d)))
    if not avatars:
        problem("assets/ に、アバターのフォルダがありません")

    for name in avatars:
        check_avatar(name)
        checked += 1

    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        readme = f.read()
    for name in avatars:
        if "assets/" + name + "/" not in readme:
            problem("README.md: アバター一覧に assets/" + name + "/ が載っていません")

    if problems:
        print("NG: %d 件" % len(problems))
        for message in problems:
            print("  - " + message)
        return 1
    print("OK: アバター %d 体を調べました" % checked)
    return 0


if __name__ == "__main__":
    # Windows のコンソールでも、日本語がそのまま出るようにする
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
