"""リポジトリの検査。標準ライブラリだけで動きます。

    python tools/check_repo.py

調べること:
- 置いてよい場所に、置いてよいファイルだけがある。シンボリックリンクは置けない
  - リポジトリの直下は README.md・LICENSE・CHANGELOG.md・.editorconfig・.gitattributes・.gitignore だけ。
    .github/ は .md・.yml・.yaml、tools/ と tests/ は .py だけ
  - assets/ には、アバターのフォルダだけ。アバターのフォルダは、README の「アセット構成」のとおり。
    必ず置くのは README.md・*_mouthless_h264.mp4（1 つ）・mouth_track.json・mouth/closed.png・
    mouth/open.png。ほかに置けるのは preview.png、mouth/ の half.png・e.png・u.png、説明の文書（*.md）だけ
- PNG が壊れていない（全部のチャンクの CRC、画像のデータの展開と長さ、終わりの後ろに余りがない）
- 動画が途中で切れていない MP4 で、映像が 1 本・H.264（avc1）・CFR・画素の縦横比 1:1
- mouth_track.json が JSON として読めて（ブラウザで読めない NaN・Infinity もない）、項目と型が
  MotionPNGTuber の convert_npz_to_json.py の書くとおり
- 動画と mouth_track.json の fps・大きさ・フレームの数が合う
- 文書・設定・スクリプト（.md・.yml・.yaml・.py）が UTF-8 として読める
- アバターの README.md に、作者・ライセンス・利用条件が書いてある
- README.md のアバター一覧と assets/ のフォルダが、過不足なく合う。一覧の作者・ライセンスが、
  アバターの README.md と合う
- 文書の中の、リポジトリ内へのリンク（画像を含む）の先が、大文字小文字まで同じ名前である
  （Windows では大文字小文字が違っても開けるが、GitHub とプレイヤーでは開けない）

動画を最後までデコードできるか（映像のデータの中身）までは見ません。

ファイルを読むだけで、書き込みや通信はしません。git があれば、ファイルの一覧を git から取ります
（git に入っている物と、これから入れる物。.gitignore で無視される手元の物は調べない）。git が
使えない時（ZIP で落とした時など）は、.git の外を全部調べます。
"""
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.parse
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# assets/ の外に置いてよい物
ROOT_FILES = ("README.md", "LICENSE", "CHANGELOG.md", ".editorconfig", ".gitattributes", ".gitignore")
OTHER_DIRS = {
    ".github": (".md", ".yml", ".yaml"),
    "tools": (".py",),
    "tests": (".py",),
}
TEXT_EXTENSIONS = (".md", ".yml", ".yaml", ".py")

# アバターのフォルダ（README の「アセット構成」）
VIDEO_SUFFIX = "_mouthless_h264.mp4"
REQUIRED_MOUTH = ("closed.png", "open.png")
OPTIONAL_MOUTH = ("half.png", "e.png", "u.png")
AVATAR_FILES = "README.md・preview.png・*" + VIDEO_SUFFIX + "・mouth_track.json・mouth/ と、説明の文書（*.md）"
README_HEADINGS = ("作者", "ライセンス", "利用条件")
TRACK_KEYS = ("fps", "width", "height", "frames")

# 動画と mouth_track.json の fps の違いを、どこまで同じと見るか（計算の誤差の分）
FPS_TOLERANCE = 0.005
# mouth_track.json のフレームが、動画より多くてもよい数。MotionPNGTuber は、動画とトラックの短い方の
# 長さで口消しの動画を書く（erase_mouth_offline.py の n_out = min(動画のフレーム数, トラックの長さ)）ので、
# 公式の手順でも、トラックの方が長くなることがある（2026011902 は動画 165・mouth_track.json 166）。
# Player は動画の再生位置からフレームを引くので、余りのフレームは使わない。それより多い時は、別の動画の
# データを組み合わせた見込みが高いので知らせる（少ない時は、口がずれるので必ず知らせる）
EXTRA_TRACK_FRAMES = 1

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CRITICAL = (b"IHDR", b"PLTE", b"IDAT", b"IEND")
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
# インターレース（Adam7）の 7 回の、始まりの位置と間隔（x, y, dx, dy）
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


class Broken(Exception):
    """ファイルの作りが壊れている（メッセージに理由を書く）。"""


class NotJsonValue(ValueError):
    """JSON の値ではない NaN・Infinity が書いてある。"""


def reject_constant(name):
    raise NotJsonValue(name)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_point(value):
    return isinstance(value, list) and len(value) == 2 and all(is_number(v) for v in value)


def is_quad(quad):
    return isinstance(quad, list) and len(quad) == 4 and all(is_point(point) for point in quad)


def plain(text):
    """Markdown の飾り（リンク・タグ・強調）を外し、空白をそろえた文字。"""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"\*\*|__|`", "", text)
    return " ".join(text.split())


def table_cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [cell.strip() for cell in line.split("|")]


# ---- 調べるファイルの一覧 ----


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
    # git が使えない時（ZIP で落とした時など）は、.git の外を全部調べる。ZIP の中の物は全部
    # git に入っていた物なので、.gitignore に合う名前でも飛ばさない（手元で作った .venv
    # などがあれば、それも知らせる）。
    files, links = [], []
    for current, dirs, names in os.walk(root):
        rel = os.path.relpath(current, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel + "/"
        keep = []
        for name in sorted(dirs):
            if not rel and name == ".git":
                continue
            if os.path.islink(os.path.join(current, name)):
                links.append(rel + name)
            else:
                keep.append(name)
        dirs[:] = keep
        for name in sorted(names):
            if os.path.islink(os.path.join(current, name)):
                links.append(rel + name)
            else:
                files.append(rel + name)
    return files, links


# ---- PNG ----


def png_rows_length(width, height, bits):
    """展開した画像のデータの長さ（各行の先頭の、フィルタの 1 バイトを含む）。"""
    return height * (1 + (width * bits + 7) // 8) if width and height else 0


def png_data_length(width, height, bits, interlace):
    if not interlace:
        return png_rows_length(width, height, bits)
    total = 0
    for x0, y0, dx, dy in ADAM7:
        w = (width - x0 + dx - 1) // dx if width > x0 else 0
        h = (height - y0 + dy - 1) // dy if height > y0 else 0
        total += png_rows_length(w, h, bits)
    return total


def png_problem(data):
    """PNG として正しくなければ、理由を返す（正しければ None）。"""
    if data[:8] != PNG_SIGNATURE:
        return "PNG のファイルではありません"
    pos = 8
    header = None
    idat = []
    after_idat = False
    has_palette = False
    while True:
        if len(data) - pos < 12:
            return "PNG が途中で切れています"
        length, kind = struct.unpack_from(">I4s", data, pos)
        body_end = pos + 8 + length
        if length > 0x7FFFFFFF or body_end + 4 > len(data):
            return "PNG が途中で切れています"
        if not kind.isalpha():
            return "PNG のチャンクの名前が正しくありません"
        name = kind.decode("ascii")
        body = data[pos + 8:body_end]
        (crc,) = struct.unpack_from(">I", data, body_end)
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            return "PNG が壊れています（" + name + " の CRC が合いません）"
        if header is None and kind != b"IHDR":
            return "PNG の最初のチャンクが IHDR ではありません"
        if kind == b"IHDR":
            if header is not None or length != 13:
                return "PNG の IHDR が正しくありません"
            header = struct.unpack(">IIBBBBB", body)
        elif kind[:1].isupper() and kind not in PNG_CRITICAL:
            # 大文字で始まるチャンクは、読めないと画像を表示できない（Apple の CgBI など）
            return "PNG に、ブラウザで読めない種類のチャンク（" + name + "）があります"
        elif kind == b"PLTE":
            has_palette = True
        if kind == b"IDAT":
            if after_idat:
                return "PNG の画像のデータ（IDAT）が、間をあけて置かれています"
            idat.append(body)
        elif idat:
            after_idat = True
        pos = body_end + 4
        if kind == b"IEND":
            break
    if pos != len(data):
        return "PNG の終わり（IEND）の後ろに、ほかのデータがあります"
    width, height, depth, color, compression, filtering, interlace = header
    if not (
        width
        and height
        and depth in PNG_DEPTHS.get(color, ())
        and compression == 0
        and filtering == 0
        and interlace in (0, 1)
    ):
        return "PNG の IHDR の値が正しくありません"
    if color == 3 and not has_palette:
        return "PNG にパレット（PLTE）がありません"
    if not idat:
        return "PNG に画像のデータ（IDAT）がありません"
    # 展開した物は捨てて、長さだけを数える（大きな画像でも、メモリを使いすぎない）
    expected = png_data_length(width, height, PNG_CHANNELS[color] * depth, interlace)
    inflater = zlib.decompressobj()
    pending = b"".join(idat)
    total = 0
    try:
        while not inflater.eof:
            out = inflater.decompress(pending, 1 << 20)
            pending = inflater.unconsumed_tail
            total += len(out)
            if total > expected:
                return "PNG の画像のデータが、大きさ（IHDR）より長いです"
            if not out and not pending:
                break
    except zlib.error as e:
        return "PNG の画像のデータを展開できません（" + str(e) + "）"
    if not inflater.eof:
        return "PNG の画像のデータが途中で切れています"
    if total != expected:
        return "PNG の画像のデータの長さが、大きさ（IHDR）と合いません"
    return None


# ---- MP4 ----


def printable(kind):
    return "".join(chr(b) if 32 <= b < 127 else "?" for b in kind)


def iter_boxes(read, start, end):
    """read(位置, 長さ) で読める [start, end) の中の箱を、(種類, 中身の始まり, 終わり) で返す。"""
    pos = start
    while pos < end:
        header = read(pos, min(16, end - pos))
        if len(header) < 8:
            raise Broken("箱の頭が途中で切れています")
        size, kind = struct.unpack(">I4s", header[:8])
        head = 8
        if size == 1:
            if len(header) < 16:
                raise Broken("箱の頭が途中で切れています")
            (size,) = struct.unpack(">Q", header[8:16])
            head = 16
        elif size == 0:
            size = end - pos  # 終わりまで
        if size < head or size > end - pos:
            raise Broken("箱（" + printable(kind) + "）が途中で切れています")
        yield kind, pos + head, pos + size
        pos += size


def memory_reader(data):
    return lambda pos, size: data[pos:pos + size]


def find_box(data, start, end, *kinds, required=True):
    """data[start:end] の中を、kinds の順にたどった箱の (始まり, 終わり)。"""
    for kind in kinds:
        for found, s, e in iter_boxes(memory_reader(data), start, end):
            if found == kind:
                start, end = s, e
                break
        else:
            if required:
                raise Broken(printable(kind) + " の箱がありません")
            return None
    return start, end


def fields(fmt, data, box, offset=0):
    start, end = box
    if offset + struct.calcsize(fmt) > end - start:
        raise Broken("箱の中身が短すぎます")
    return struct.unpack_from(fmt, data, start + offset)


def table(fmt, data, box, offset):
    """箱の offset から、数（4 バイト）と、その数だけ並ぶ fmt の表を読む。"""
    (count,) = fields(">I", data, box, offset)
    size = struct.calcsize(fmt)
    start, end = box
    if offset + 4 + count * size > end - start:
        raise Broken("表が箱に入りきっていません")
    return [struct.unpack_from(fmt, data, start + offset + 4 + i * size) for i in range(count)]


def read_track(data, trak):
    """trak の箱から、種類・時間の単位・フレームの表・データの場所を読む。"""
    handler = fields(">4s", data, find_box(data, *trak, b"mdia", b"hdlr"), 8)[0]
    mdhd = find_box(data, *trak, b"mdia", b"mdhd")
    (version,) = fields(">B", data, mdhd)
    (timescale,) = fields(">I", data, mdhd, 20 if version == 1 else 12)
    stbl = find_box(data, *trak, b"mdia", b"minf", b"stbl")
    deltas = table(">II", data, find_box(data, *stbl, b"stts"), 4)

    stsz = find_box(data, *stbl, b"stsz")
    sample_size, sample_count = fields(">II", data, stsz, 4)
    if sample_size == 0:
        if 12 + 4 * sample_count > stsz[1] - stsz[0]:
            raise Broken("stsz の表が箱に入りきっていません")
        prefix = [0]
        for size in struct.unpack_from(">%dI" % sample_count, data, stsz[0] + 12):
            prefix.append(prefix[-1] + size)

        def span(first, last):
            return prefix[last] - prefix[first]

    else:

        def span(first, last):
            return (last - first) * sample_size

    runs = [(first, per) for first, per, _ in table(">III", data, find_box(data, *stbl, b"stsc"), 4)]
    stco = find_box(data, *stbl, b"stco", required=False)
    if stco is not None:
        offsets = [offset for (offset,) in table(">I", data, stco, 4)]
    else:
        offsets = [offset for (offset,) in table(">Q", data, find_box(data, *stbl, b"co64"), 4)]

    # チャンクごとの、ファイルの中のデータの場所
    ranges = []
    sample = 0
    for i, (first, per) in enumerate(runs):
        last = runs[i + 1][0] - 1 if i + 1 < len(runs) else len(offsets)
        if first < 1 or per < 1 or last < first or last > len(offsets):
            raise Broken("フレームの表（stsc）が正しくありません")
        for chunk in range(first, last + 1):
            if sample + per > sample_count:
                raise Broken("フレームの表（stsc と stsz）の数が合いません")
            begin = offsets[chunk - 1]
            ranges.append((begin, begin + span(sample, sample + per)))
            sample += per
    if sample != sample_count:
        raise Broken("フレームの表（stsc と stsz）の数が合いません")
    if sum(count for count, _ in deltas) != sample_count:
        raise Broken("フレームの表（stts と stsz）の数が合いません")

    stsd = find_box(data, *stbl, b"stsd")
    entries = list(iter_boxes(memory_reader(data), stsd[0] + 8, stsd[1]))
    if not entries:
        raise Broken("stsd に中身がありません")
    codec, entry_start, entry_end = entries[0]
    track = {
        "handler": handler,
        "timescale": timescale,
        "deltas": deltas,
        "frames": sample_count,
        "ranges": ranges,
        "codec": codec,
    }
    if handler == b"vide":
        tkhd = find_box(data, *trak, b"tkhd")
        (tkhd_version,) = fields(">B", data, tkhd)
        width, height = fields(">II", data, tkhd, 88 if tkhd_version == 1 else 76)
        track["display"] = (width / 65536.0, height / 65536.0)
        if codec == b"avc1":
            # 画像の形の項目（VisualSampleEntry）は 78 バイト。その後ろに avcC・pasp などの箱が続く
            track["size"] = fields(">HH", data, (entry_start, entry_end), 24)
            children = {}
            if entry_end - entry_start > 78:
                for kind, s, e in iter_boxes(memory_reader(data), entry_start + 78, entry_end):
                    children.setdefault(kind, (s, e))
            track["avcC"] = b"avcC" in children
            if b"pasp" in children:
                track["pasp"] = fields(">II", data, children[b"pasp"])
    return track


class Checker:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.problems = []
        self.avatars = []
        self.documents = []  # リンクを調べる文書（.md）
        self.sections = {}  # アバター → {見出し: 中身の文字}
        self.texts = {}

    def problem(self, message):
        self.problems.append(message)

    def path(self, relative):
        return os.path.join(self.root, *relative.split("/"))

    def read_text(self, relative):
        """UTF-8 の文字として読む。読めなければ知らせて None（同じファイルは 1 回だけ知らせる）。"""
        if relative not in self.texts:
            try:
                with open(self.path(relative), encoding="utf-8") as f:
                    self.texts[relative] = f.read()
            except FileNotFoundError:
                self.problem(relative + " がありません")
                self.texts[relative] = None
            except UnicodeDecodeError:
                self.problem(relative + ": UTF-8 の文字として読めません")
                self.texts[relative] = None
            except OSError as e:
                self.problem(relative + ": 読めません（" + str(e.strerror) + "）")
                self.texts[relative] = None
        return self.texts[relative]

    def read_bytes(self, relative):
        try:
            with open(self.path(relative), "rb") as f:
                return f.read()
        except OSError as e:
            self.problem(relative + ": 読めません（" + str(e.strerror) + "）")
            return None

    def exists_exact(self, relative):
        """リポジトリの中にあるか（大文字小文字も同じか。Windows でも区別する）。外を指す時は False。"""
        full = os.path.normpath(os.path.join(self.root, relative))
        try:
            rest = os.path.relpath(full, self.root)
        except ValueError:  # Windows で、別のドライブを指している
            return False
        if rest == ".":
            return True
        current = self.root
        # 名前を 1 つずつ、フォルダの中の一覧と比べる。リポジトリの外（..）は、一覧に無いので見つからない
        for part in rest.split(os.sep):
            try:
                names = os.listdir(current)
            except OSError:
                return False
            if part not in names:
                return False
            current = os.path.join(current, part)
        return True

    # ---- 置いてよいファイル ----

    def check_layout(self):
        """全部のファイルを場所で分けて調べ、アバターのフォルダの中身を {アバター: {フォルダからのパス}} で返す。"""
        files, links = repo_files(self.root)
        for link in links:
            self.problem(link + ": シンボリックリンクは置けません")
        avatars = {}
        for path in files:
            parts = path.split("/")
            extension = os.path.splitext(path)[1].lower()
            if parts[0] == "assets":
                if len(parts) == 2:
                    self.problem(path + ": assets/ の直下には、アバターのフォルダだけを置けます")
                else:
                    avatars.setdefault(parts[1], set()).add("/".join(parts[2:]))
                continue
            if len(parts) == 1:
                if path not in ROOT_FILES:
                    self.problem(path + ": リポジトリの直下に置けるのは " + "・".join(ROOT_FILES) + " だけです")
                    continue
            elif parts[0] in OTHER_DIRS:
                allowed = OTHER_DIRS[parts[0]]
                if extension not in allowed:
                    self.problem(path + ": " + parts[0] + "/ に置けるのは " + "・".join(allowed) + " だけです")
                    continue
            else:
                self.problem(path + ": 置けない場所です（素材は assets/<アバター>/ に置きます）")
                continue
            if extension in TEXT_EXTENSIONS:
                self.read_text(path)
            if extension == ".md":
                self.documents.append(path)
        return avatars

    # ---- assets/ ----

    def check_assets(self, avatars):
        if not avatars:
            self.problem("assets/ に、アバターのフォルダがありません")
        for name in sorted(avatars):
            self.avatars.append(name)
            self.check_avatar(name, avatars[name])

    def check_avatar(self, name, entries):
        """entries は、アバターのフォルダの中の全部のファイル（フォルダからの相対パス。区切りは /）。"""
        where = "assets/" + name
        videos = []
        for entry in sorted(entries):
            shown = where + "/" + entry
            folder, _, base = entry.rpartition("/")
            if entry in ("README.md", "mouth_track.json"):
                continue  # 下で調べる
            if entry == "preview.png":
                self.check_png(shown)
            elif not folder and entry.endswith(VIDEO_SUFFIX):
                videos.append(entry)
            elif not folder and entry.endswith(".md"):
                self.documents.append(shown)
                self.read_text(shown)
            elif folder == "mouth" and base in REQUIRED_MOUTH + OPTIONAL_MOUTH:
                self.check_png(shown)
            elif entry.startswith("mouth/"):
                self.problem(shown + ": 口の画像は closed・open・half・e・u の .png（小文字）だけです")
            else:
                self.problem(shown + ": アバターのフォルダに置けるのは " + AVATAR_FILES + " だけです")

        # ファイルと同じ名前のフォルダは、一覧に入らない（中のファイルが、置けない物として上で出る）
        if "README.md" not in entries:
            self.problem(where + ": README.md がありません（作者・ライセンス・利用条件を書きます）")
        else:
            self.documents.append(where + "/README.md")
            self.check_avatar_readme(name)

        if len(videos) != 1:
            self.problem(where + ": *" + VIDEO_SUFFIX + " は 1 つだけ置きます（今は %d 個）" % len(videos))
        video = None
        for entry in videos:
            video = self.check_video(where + "/" + entry)

        track = None
        if "mouth_track.json" not in entries:
            self.problem(where + ": mouth_track.json がありません")
        else:
            track = self.check_track(where + "/mouth_track.json")

        if len(videos) == 1 and video is not None and track is not None:
            self.check_sync(where, video, track)

        for image in REQUIRED_MOUTH:
            if "mouth/" + image not in entries:
                self.problem(where + "/mouth: " + image + " がありません（名前は小文字）")

    def check_avatar_readme(self, name):
        shown = "assets/" + name + "/README.md"
        text = self.read_text(shown)
        if text is None:
            return
        sections = {}
        current = None
        for line in text.split("\n"):
            heading = re.match(r"^##[ \t]+(\S.*?)\s*$", line)
            if heading:
                current = heading.group(1)
                sections[current] = []
            elif re.match(r"^#[ \t]", line):
                current = None
            elif current is not None:
                sections[current].append(line)
        found = {}
        for heading in README_HEADINGS:
            titles = [title for title in sections if title.startswith(heading)]
            if not titles:
                self.problem(shown + ": 「## " + heading + "」の見出しがありません")
                continue
            content = plain(" ".join(sections[titles[0]]))
            if not content:
                self.problem(shown + ": 「## " + heading + "」の下が空です")
                continue
            found[heading] = content
        self.sections[name] = found

    def check_png(self, shown):
        data = self.read_bytes(shown)
        if data is None:
            return
        message = png_problem(data)
        if message:
            self.problem(shown + ": " + message)

    def check_video(self, shown):
        """動画を調べて、映像の fps・大きさ・フレームの数を返す。調べられなければ None。"""
        try:
            size = os.path.getsize(self.path(shown))
            with open(self.path(shown), "rb") as f:

                def read(pos, length):
                    f.seek(pos)
                    return f.read(length)

                if read(4, 4) != b"ftyp":
                    self.problem(shown + ": MP4 のファイルではありません")
                    return None
                boxes = list(iter_boxes(read, 0, size))
                moov = [(s, e) for kind, s, e in boxes if kind == b"moov"]
                if not moov:
                    raise Broken("moov の箱がありません")
                if len(moov) > 1:
                    raise Broken("moov の箱が 2 つ以上あります")
                data = read(moov[0][0], moov[0][1] - moov[0][0])
            mdats = [(s, e) for kind, s, e in boxes if kind == b"mdat"]
            tracks = [read_track(data, (s, e)) for kind, s, e in iter_boxes(memory_reader(data), 0, len(data)) if kind == b"trak"]
            for track in tracks:
                for begin, end in track["ranges"]:
                    if not any(s <= begin and end <= e for s, e in mdats):
                        raise Broken("フレームのデータの場所が、mdat の箱の外です")
        except OSError as e:
            self.problem(shown + ": 読めません（" + str(e.strerror) + "）")
            return None
        except Broken as e:
            self.problem(shown + ": MP4 が壊れています（" + str(e) + "）")
            return None

        # 音声のトラックは、あってよい。MotionPNGTuber の GUI は、口消しで元の音声を残し（--keep-audio）、
        # H.264 への変換でもそのまま残る（2026011902 は AAC の音声付き）。Player は音を消して再生する
        videos = [track for track in tracks if track["handler"] == b"vide"]
        if len(videos) != 1:
            self.problem(shown + ": 映像のトラックは 1 本にします（今は %d 本）" % len(videos))
            return None
        video = videos[0]
        if video["codec"] != b"avc1":
            self.problem(shown + ": 映像を H.264（avc1）にします（今は " + printable(video["codec"]) + "）")
            return None
        if not video["avcC"]:
            self.problem(shown + ": H.264 の設定（avcC）がありません")
        if video["frames"] == 0:
            self.problem(shown + ": 映像のフレームがありません（fragmented MP4 は使えません）")
            return None

        fps = None
        used = [delta for count, delta in video["deltas"] if count]
        ticks = sum(count * delta for count, delta in video["deltas"])
        if video["timescale"] == 0 or min(used) == 0:
            self.problem(shown + ": MP4 が壊れています（フレームの時間が 0 です）")
        elif max(used) - min(used) > 1:  # 1 の違いは、時間の単位で割り切れない時の端数
            self.problem(shown + ": フレームの間隔がそろっていません（CFR にします）")
        else:
            fps = video["timescale"] * video["frames"] / ticks

        width, height = video["size"]
        display_width, display_height = video["display"]
        if "pasp" in video and video["pasp"][0] != video["pasp"][1]:
            self.problem(shown + ": 画素の縦横比が 1:1 ではありません（pasp %d:%d）" % video["pasp"])
        elif (round(display_width), round(display_height)) != (width, height):
            self.problem(
                shown
                + ": 表示の大きさ（%gx%g）が、画素の数（%dx%d）と違います（画素の縦横比を 1:1 にします）"
                % (display_width, display_height, width, height)
            )
        return {"fps": fps, "width": width, "height": height, "frames": video["frames"]}

    def check_track(self, shown):
        """mouth_track.json を調べて、fps・大きさ・フレームの数を返す（正しくない項目は None）。"""
        text = self.read_text(shown)
        if text is None:
            return None
        try:
            data = json.loads(text, parse_constant=reject_constant)
        except NotJsonValue as e:
            self.problem(shown + ": " + str(e) + " は JSON の値ではありません（ブラウザで読めません）")
            return None
        except (ValueError, RecursionError) as e:
            self.problem(shown + ": JSON として読めません（" + str(e) + "）")
            return None
        if not isinstance(data, dict):  # 配列・数・null など
            self.problem(shown + ": { } で囲んだデータではありません")
            return None
        summary = {"fps": None, "width": None, "height": None, "frames": None}
        for key in TRACK_KEYS:
            if key not in data:
                self.problem(shown + ": 「" + key + "」がありません")
        if "fps" in data:
            if is_number(data["fps"]) and data["fps"] > 0:
                summary["fps"] = data["fps"]
            else:
                self.problem(shown + ": fps は正の数にします")
        for key in ("width", "height"):
            if key in data:
                if is_positive_int(data[key]):
                    summary[key] = data[key]
                else:
                    self.problem(shown + ": " + key + " は正の整数にします")
        if "frames" in data:
            frames = data["frames"]
            if not isinstance(frames, list) or not frames:
                self.problem(shown + ": frames は、空でない配列にします")
            else:
                summary["frames"] = len(frames)
                # convert_npz_to_json.py は、どのフレームにも quad（[x, y] の 4 点）と valid（true・false）を書く
                bad = [
                    i
                    for i, frame in enumerate(frames)
                    if not (isinstance(frame, dict) and is_quad(frame.get("quad")) and isinstance(frame.get("valid"), bool))
                ]
                if bad:
                    shown_bad = ", ".join(str(i) for i in bad[:5]) + (" …" if len(bad) > 5 else "")
                    self.problem(
                        shown
                        + ": 形の正しくないフレームが %d 個あります（%s 番目。quad は [x, y] の 4 点、valid は true か false）"
                        % (len(bad), shown_bad)
                    )
        if "calibration" in data:
            calibration = data["calibration"]
            if not (
                isinstance(calibration, dict)
                and is_point(calibration.get("offset"))
                and is_number(calibration.get("scale"))
                and calibration["scale"] > 0
                and is_number(calibration.get("rotation"))
            ):
                self.problem(shown + ": calibration は { offset: [x, y], scale: 正の数, rotation: 数 } にします")
        if "calibrationApplied" in data and not isinstance(data["calibrationApplied"], bool):
            self.problem(shown + ": calibrationApplied は true か false にします")
        if "refSpriteSize" in data:
            size = data["refSpriteSize"]
            if not (isinstance(size, list) and len(size) == 2 and all(is_positive_int(v) for v in size)):
                self.problem(shown + ": refSpriteSize は [幅, 高さ] の正の整数にします")
        return summary

    def check_sync(self, where, video, track):
        """動画と mouth_track.json の fps・大きさ・フレームの数を比べる。"""
        if video["fps"] is not None and track["fps"] is not None and abs(video["fps"] - track["fps"]) > FPS_TOLERANCE:
            self.problem(where + ": 動画の fps（%g）と、mouth_track.json の fps（%g）が違います" % (video["fps"], track["fps"]))
        if track["width"] is not None and track["height"] is not None:
            if (track["width"], track["height"]) != (video["width"], video["height"]):
                self.problem(
                    where
                    + ": 動画の大きさ（%dx%d）と、mouth_track.json の width・height（%dx%d）が違います"
                    % (video["width"], video["height"], track["width"], track["height"])
                )
        if track["frames"] is not None:
            if track["frames"] < video["frames"]:
                self.problem(
                    where
                    + ": mouth_track.json のフレーム（%d 個）が、動画のフレーム（%d 個）より少ないです"
                    % (track["frames"], video["frames"])
                )
            elif track["frames"] > video["frames"] + EXTRA_TRACK_FRAMES:
                self.problem(
                    where
                    + ": mouth_track.json のフレーム（%d 個）が、動画のフレーム（%d 個）より多すぎます（%d 個多いまで）"
                    % (track["frames"], video["frames"], EXTRA_TRACK_FRAMES)
                )

    # ---- README.md のアバター一覧 ----

    def check_avatar_list(self):
        text = self.read_text("README.md")
        if text is None:
            return
        lines = text.split("\n")
        start = next((i for i, line in enumerate(lines) if re.match(r"^##[ \t]+アバター一覧", line)), None)
        if start is None:
            self.problem("README.md: 「## アバター一覧」の見出しがありません")
            return
        rows = []
        for line in lines[start + 1:]:
            if re.match(r"^#{1,2}[ \t]", line):
                break
            if line.strip().startswith("|"):
                cells = table_cells(line)
                if not all(re.match(r"^:?-+:?$", cell) for cell in cells):  # 見出しの下の |---| の行
                    rows.append(cells)
        if not rows:
            self.problem("README.md: アバター一覧の表がありません")
            return
        header = rows[0]
        if not all(column in header for column in ("アバター名", "作者", "ライセンス")):
            self.problem("README.md: アバター一覧の表に「アバター名」「作者」「ライセンス」の列がありません")
            return
        name_column = header.index("アバター名")
        listed = []
        for row in rows[1:]:
            cell = row[name_column] if name_column < len(row) else ""
            targets = [urllib.parse.unquote(t) for t in re.findall(r"\]\(([^)\s]+)\)", cell)]
            names = [m.group(1) for m in (re.match(r"^(?:\./)?assets/([^/]+)/?$", t) for t in targets) if m]
            if len(names) != 1:
                self.problem("README.md: アバター一覧の行に、assets/…/ へのリンクがありません: " + cell)
                continue
            name = names[0]
            if name in listed:
                self.problem("README.md: アバター一覧に assets/" + name + "/ が 2 回載っています")
                continue
            listed.append(name)
            if name not in self.avatars:
                self.problem("README.md: アバター一覧の assets/" + name + "/ は、フォルダがありません")
                continue
            for heading in ("作者", "ライセンス"):
                column = header.index(heading)
                value = plain(row[column]) if column < len(row) else ""
                content = self.sections.get(name, {}).get(heading)
                if content is None:
                    continue  # アバターの README.md の見出しがない（上で知らせた）
                parts = [part.strip() for part in re.split(r"[、,，/／]", value) if part.strip()]
                if not parts:
                    self.problem("README.md: アバター一覧の assets/" + name + "/ の" + heading + "が空です")
                elif not all(part in content for part in parts):
                    self.problem(
                        "README.md: アバター一覧の assets/" + name + "/ の" + heading + "「" + value
                        + "」が、assets/" + name + "/README.md の「## " + heading + "」に書いてありません"
                    )
        for name in self.avatars:
            if name not in listed:
                self.problem("README.md: アバター一覧に assets/" + name + "/ が載っていません")

    # ---- 文書のリンク ----

    def check_links(self):
        for document in self.documents:
            text = self.read_text(document)
            if text is None:
                continue
            text = re.sub(r"(```|~~~).*?\1", "", text, flags=re.S)  # コードの例の中は見ない
            base = os.path.dirname(document)
            targets = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r"""\b(?:src|href)\s*=\s*["']([^"']+)["']""", text)
            for target in targets:
                # 外のサイト・メール・ページの中の見出しへのリンクは見ない
                if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith(("#", "//")):
                    continue
                relative = urllib.parse.unquote(target.split("#", 1)[0].split("?", 1)[0])
                if not relative:
                    continue
                # GitHub では、/ で始まるリンクは、リポジトリの一番上から数える
                relative = relative.lstrip("/") if relative.startswith("/") else os.path.normpath(os.path.join(base, relative))
                if not self.exists_exact(relative):
                    self.problem(document + ": リンクの先がありません（大文字小文字も見ます・リポジトリの外は指せません）: " + target)

    def run(self):
        avatars = self.check_layout()
        self.check_assets(avatars)
        self.check_avatar_list()
        self.check_links()
        return self.problems


def check(root=ROOT):
    """見つけた問題の一覧と、調べたアバターの数を返す。"""
    checker = Checker(root)
    return checker.run(), len(checker.avatars)


def main():
    checker = Checker(ROOT)
    problems = checker.run()
    if problems:
        print("NG: %d 件" % len(problems))
        for message in problems:
            print("  - " + message)
        return 1
    print("OK: アバター %d 体と、文書 %d 本のリンクを調べました" % (len(checker.avatars), len(checker.documents)))
    return 0


if __name__ == "__main__":
    # Windows のコンソールでも、日本語がそのまま出るようにする
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
