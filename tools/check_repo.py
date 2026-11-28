"""リポジトリの検査。標準ライブラリだけで動きます。

    python tools/check_repo.py

調べること:
- 置いてよい場所に、置いてよい種類のファイルだけがある（素材は assets/<アバター>/ の中だけ。
  実行ファイルやシンボリックリンクが混ざっていない）
- assets/ の各アバターのフォルダに、必要なファイルがそろっている
- PNG・MP4 が名前どおりの形式で、JSON・Markdown などが UTF-8 として読める
- mouth_track.json の中身の形（MotionPNGTuber の convert_npz_to_json.py が書く項目と型）
- README.md のアバター一覧と assets/ のフォルダが、過不足なく一致している
- 文書の中の、リポジトリ内へのリンクと画像が、大文字小文字まで同じ名前で実際にある
  （Windows では大文字小文字が違っても開けるが、GitHub とプレイヤーでは開けない）

ファイルを読むだけで、書き込みや通信はしません（git があれば、ファイルの一覧を git から取ります）。
"""
import fnmatch
import json
import math
import os
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REQUIRED_MOUTH = ("closed.png", "open.png")
TRACK_KEYS = ("fps", "width", "height", "frames")
ASSET_EXTENSIONS = (".md", ".png", ".mp4", ".json")
TEXT_EXTENSIONS = (".md", ".json", ".yml", ".yaml", ".py")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# assets/ の外に置いてよい物
ROOT_FILES = ("README.md", "LICENSE", "CHANGELOG.md", ".editorconfig", ".gitattributes", ".gitignore")
OTHER_DIRS = {
    ".github": (".md", ".yml", ".yaml"),
    "tools": (".py",),
    "tests": (".py",),
}
LINK = re.compile(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"")
MAX_FRAME_PROBLEMS = 3


def head(path, size):
    with open(path, "rb") as f:
        return f.read(size)


def read_text(root, path, problems):
    try:
        with open(os.path.join(root, *path.split("/")), encoding="utf-8") as f:
            return f.read()
    except UnicodeDecodeError as e:
        problems.append(path + ": UTF-8 として読めません（" + str(e) + "）")
        return None


def ignore_patterns(root):
    """.gitignore の名前の型（手元で作られる物。git に入らないので調べない）"""
    dirs, files = [".git"], []
    try:
        with open(os.path.join(root, ".gitignore"), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.endswith("/"):
                    dirs.append(line.rstrip("/"))
                else:
                    files.append(line)
    except (OSError, UnicodeDecodeError):
        pass
    return dirs, files


def git_files(root):
    """git に入っている物と、これから入れる物（.gitignore で無視される手元の物は除く）。

    .gitignore に合う名前でも、git に入れてしまった物は調べる（CI では取り出される）。
    git が無い時・git のリポジトリでない時（ZIP で落とした時など）は None。
    """
    git = shutil.which("git")
    if git is None or not os.path.exists(os.path.join(root, ".git")):
        return None
    try:
        result = subprocess.run(
            [git, "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    paths = {p for p in result.stdout.decode("utf-8", "surrogateescape").split("\0") if p}
    # 作業ツリーで消したばかりの物も一覧に出るので、今ある物だけにする
    return sorted(p for p in paths if os.path.lexists(os.path.join(root, *p.split("/"))))


def repo_files(root):
    """リポジトリの中のファイル（root からの相対パス。区切りは /）と、シンボリックリンク"""
    listed = git_files(root)
    if listed is not None:
        files, links = [], []
        for path in listed:
            (links if os.path.islink(os.path.join(root, *path.split("/"))) else files).append(path)
        return files, links
    # git が使えない時: .gitignore の名前の型に合う物を飛ばして、フォルダを歩く
    dir_patterns, file_patterns = ignore_patterns(root)
    files, links = [], []
    for current, dirs, names in os.walk(root):
        rel = os.path.relpath(current, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel + "/"
        keep = []
        for name in sorted(dirs):
            if any(fnmatch.fnmatch(name, p) for p in dir_patterns):
                continue
            if os.path.islink(os.path.join(current, name)):
                links.append(rel + name)
            else:
                keep.append(name)
        dirs[:] = keep
        for name in sorted(names):
            if any(fnmatch.fnmatch(name, p) for p in file_patterns):
                continue
            if os.path.islink(os.path.join(current, name)):
                links.append(rel + name)
            else:
                files.append(rel + name)
    return files, links


def exists_exact(root, path):
    """大文字小文字まで同じ名前で、あるか（root からの相対パス。区切りは /）"""
    cur = root
    for part in path.split("/"):
        if part in ("", "."):
            continue
        try:
            if part not in os.listdir(cur):
                return False
        except OSError:
            return False
        cur = os.path.join(cur, part)
    return True


def check_layout(files, links, problems):
    for link in links:
        problems.append(link + ": シンボリックリンクは置けません")
    for path in files:
        parts = path.split("/")
        extension = os.path.splitext(path)[1].lower()
        if len(parts) == 1:
            if path not in ROOT_FILES:
                problems.append(path + ": リポジトリの直下に置けるのは " + " ".join(ROOT_FILES) + " だけです")
        elif parts[0] == "assets":
            if len(parts) == 2:
                problems.append(path + ": assets/ の直下にはファイルを置けません（アバターのフォルダに入れます）")
            elif extension not in ASSET_EXTENSIONS:
                problems.append(path + ": アバターのフォルダに置けるのは " + " ".join(ASSET_EXTENSIONS) + " だけです")
        elif parts[0] in OTHER_DIRS:
            allowed = OTHER_DIRS[parts[0]]
            if extension not in allowed:
                problems.append(path + ": " + parts[0] + "/ に置けるのは " + " ".join(allowed) + " だけです")
        else:
            problems.append(path + ": 置けない場所です（素材は assets/<アバター>/ に置きます）")


def _reject_constant(name):
    raise ValueError(name + " は JSON の数として使えません")


def load_json(root, path, problems):
    text = read_text(root, path, problems)
    if text is None:
        return None
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except ValueError as e:
        problems.append(path + ": JSON として読めません（" + str(e) + "）")
        return None


def check_contents(root, files, problems):
    for path in files:
        full = os.path.join(root, *path.split("/"))
        extension = os.path.splitext(path)[1].lower()
        if extension == ".png":
            if head(full, 8) != PNG_SIGNATURE:
                problems.append(path + ": PNG のファイルではありません")
        elif extension == ".mp4":
            # MP4 は、先頭から 4 バイト目に ftyp が入る
            if head(full, 12)[4:8] != b"ftyp":
                problems.append(path + ": MP4 のファイルではありません")
        elif extension == ".json":
            load_json(root, path, problems)
        elif extension in TEXT_EXTENSIONS:
            read_text(root, path, problems)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_point(value):
    return isinstance(value, list) and len(value) == 2 and all(is_number(v) for v in value)


def check_track(data, where, problems):
    """mouth_track.json の形（MotionPNGTuber の convert_npz_to_json.py が書く物）"""
    if not isinstance(data, dict):
        problems.append(where + ": 全体が { } のまとまり（オブジェクト）ではありません")
        return
    for key in TRACK_KEYS:
        if key not in data:
            problems.append(where + ": 「" + key + "」がありません")
    if "fps" in data and not (is_number(data["fps"]) and data["fps"] > 0):
        problems.append(where + ": fps は 0 より大きい数にします")
    for key in ("width", "height"):
        if key in data and not is_positive_int(data[key]):
            problems.append(where + ": " + key + " は 0 より大きい整数にします")
    if "refSpriteSize" in data:
        size = data["refSpriteSize"]
        if not (isinstance(size, list) and len(size) == 2 and all(is_positive_int(v) for v in size)):
            problems.append(where + ": refSpriteSize は [幅, 高さ]（0 より大きい整数 2 つ）にします")
    if "calibration" in data:
        calibration = data["calibration"]
        if not (isinstance(calibration, dict)
                and is_point(calibration.get("offset"))
                and is_number(calibration.get("scale")) and calibration["scale"] > 0
                and is_number(calibration.get("rotation"))):
            problems.append(where + ": calibration は offset（数 2 つ）・scale（0 より大きい数）・rotation（数）にします")
    if "calibrationApplied" in data and not isinstance(data["calibrationApplied"], bool):
        problems.append(where + ": calibrationApplied は true か false にします")
    if "frames" not in data:
        return
    frames = data["frames"]
    if not isinstance(frames, list) or not frames:
        problems.append(where + ": frames は、1 つ以上のフレームの並び（リスト）にします")
        return
    bad = []
    for i, frame in enumerate(frames):
        if not isinstance(frame, dict):
            bad.append("%d 番目が { } のまとまりではない" % i)
        elif not (isinstance(frame.get("quad"), list) and len(frame["quad"]) == 4
                  and all(is_point(p) for p in frame["quad"])):
            bad.append("%d 番目の quad が [x, y] の 4 点ではない" % i)
        elif "valid" in frame and not isinstance(frame["valid"], bool):
            bad.append("%d 番目の valid が true か false ではない" % i)
    if bad:
        more = "（ほか %d 件）" % (len(bad) - MAX_FRAME_PROBLEMS) if len(bad) > MAX_FRAME_PROBLEMS else ""
        problems.append(where + ": frames の " + "、".join(bad[:MAX_FRAME_PROBLEMS]) + more)


def check_avatar(root, name, problems):
    where = "assets/" + name
    folder = os.path.join(root, "assets", name)

    if not exists_exact(root, where + "/README.md"):
        problems.append(where + ": README.md がありません（作者・ライセンス・利用条件を書きます）")
    else:
        text = read_text(root, where + "/README.md", [])
        if text is not None:
            for heading in ("## 作者", "## ライセンス", "## 利用条件"):
                if heading not in text:
                    problems.append(where + "/README.md: 「" + heading + "」の見出しがありません")

    videos = [f for f in os.listdir(folder) if f.endswith("_mouthless_h264.mp4")]
    if len(videos) != 1:
        problems.append(where + ": *_mouthless_h264.mp4 は 1 つだけ置きます（今は %d 個）" % len(videos))

    if not exists_exact(root, where + "/mouth_track.json"):
        problems.append(where + ": mouth_track.json がありません")
    else:
        data = load_json(root, where + "/mouth_track.json", [])
        if data is not None:
            check_track(data, where + "/mouth_track.json", problems)

    for image in REQUIRED_MOUTH:
        if not exists_exact(root, where + "/mouth/" + image):
            problems.append(where + "/mouth: " + image + " がありません（名前は小文字）")


def check_readme_list(root, avatars, problems):
    text = read_text(root, "README.md", problems) if exists_exact(root, "README.md") else None
    if text is None:
        problems.append("README.md: アバター一覧を読めません")
        return
    listed = set(re.findall(r"assets/([^/\s)\"'`]+)/", text))
    for name in avatars:
        if name not in listed:
            problems.append("README.md: アバター一覧に assets/" + name + "/ が載っていません")
    for name in sorted(listed - set(avatars)):
        problems.append("README.md: assets/" + name + "/ が載っていますが、そのフォルダがありません")


def check_links(root, files, problems):
    for doc in files:
        if not doc.endswith(".md"):
            continue
        text = read_text(root, doc, [])
        if text is None:
            continue
        text = re.sub(r"```.*?```", "", text, flags=re.S)  # コードの例の中は見ない
        base = os.path.dirname(doc)
        for match in LINK.finditer(text):
            link = unquote((match.group(1) or match.group(2)).split("#", 1)[0])
            if not link or re.match(r"[a-z][a-z0-9+.\-]*:", link):  # ページ内のリンク、https: などは見ない
                continue
            target = os.path.normpath(os.path.join(base, link)).replace(os.sep, "/")
            if target.startswith("..") or not exists_exact(root, target):
                problems.append(doc + ": リンク先がありません（大文字小文字も同じにします）: " + link)


def check(root=ROOT):
    """見つけた問題の一覧と、調べたアバターの数を返す"""
    problems = []
    files, links = repo_files(root)
    check_layout(files, links, problems)
    check_contents(root, files, problems)

    assets = os.path.join(root, "assets")
    if not os.path.isdir(assets):
        problems.append("assets/ がありません")
        avatars = []
    else:
        avatars = sorted(
            d for d in os.listdir(assets)
            if os.path.isdir(os.path.join(assets, d)) and not os.path.islink(os.path.join(assets, d))
        )
    if not avatars:
        problems.append("assets/ に、アバターのフォルダがありません")
    for name in avatars:
        check_avatar(root, name, problems)

    check_readme_list(root, avatars, problems)
    check_links(root, files, problems)
    return problems, len(avatars)


def main():
    problems, checked = check(ROOT)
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
