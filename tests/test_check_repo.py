"""tools/check_repo.py の検査。標準ライブラリだけで動きます。

    python -B -m unittest discover -s tests -v

一時フォルダに、リポジトリの写しを作ります。動画と画像は、形式だけ本物の小さな物を組み立てます
（映像のデータは中身なし）。違反を 1 つずつ入れて、check_repo.py がそれを、トレースバックではなく
分かる文で知らせることを確かめます。写しには .git が無いので、git が無い時の調べ方（.git の外を
全部調べる）で調べます。git を使う時の調べ方は、test_committed_files_in_ignored_folders_are_checked で見ます。
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location("check_repo", os.path.join(REPO, "tools", "check_repo.py"))
check_repo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_repo)

# 写しのアバターは、本物と同じ名前にする（README.md のアバター一覧が、そのまま使える）
AVATARS = sorted(
    name for name in os.listdir(os.path.join(REPO, "assets")) if os.path.isdir(os.path.join(REPO, "assets", name))
)
AVATAR = AVATARS[0]
WHERE = "assets/" + AVATAR
VIDEO = WHERE + "/loop_mouthless_h264.mp4"
TRACK = WHERE + "/mouth_track.json"
COPIED = ("README.md", "CHANGELOG.md", "LICENSE", ".editorconfig", ".gitattributes", ".gitignore", ".github")
MOUTH = ("closed.png", "open.png", "half.png", "e.png", "u.png")
FRAMES = 3
SIZE = 16
QUAD = [[4.0, 4.0], [12.0, 4.0], [12.0, 12.0], [4.0, 12.0]]


def frames(count=FRAMES, first=None):
    """count 個のフレーム。first を渡すと、最初のフレームを差し替える。"""
    result = [{"quad": QUAD, "valid": True} for _ in range(count)]
    if first is not None:
        result[0] = first
    return result


def track_data(**changes):
    data = {
        "fps": 24.0,
        "width": SIZE,
        "height": SIZE,
        "refSpriteSize": [128, 85],
        "calibration": {"offset": [0.0, 0.0], "scale": 1.0, "rotation": 0.0},
        "calibrationApplied": False,
        "frames": frames(),
    }
    data.update(changes)
    return data


# ---- 小さな PNG ----

# インターレース（Adam7）の 7 回の、始まりの位置と間隔（x, y, dx, dy）。PNG の仕様のとおり
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def make_png(width=2, height=2, interlace=0, rows=None, chunks=()):
    """RGBA・8 ビットの PNG。rows で展開後の画像のデータを、chunks で IHDR の後ろのチャンクを足せる。"""
    if rows is None:
        rows = b""
        for x0, y0, dx, dy in ADAM7 if interlace else ((0, 0, 1, 1),):
            columns = len(range(x0, width, dx))
            lines = len(range(y0, height, dy))
            if columns and lines:
                rows += (b"\x00" + b"\x00" * (4 * columns)) * lines
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, interlace))
        + b"".join(png_chunk(kind, data) for kind, data in chunks)
        + png_chunk(b"IDAT", zlib.compress(rows))
        + png_chunk(b"IEND", b"")
    )


# ---- 小さな MP4 ----

MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def full_box(kind, payload, flags=0):
    return box(kind, struct.pack(">I", flags) + payload)


def visual_entry(codec, width, height, pasp):
    children = box(b"avcC", b"\x01\x64\x00\x1f\xff\xe0\x00")
    if pasp:
        children += box(b"pasp", struct.pack(">II", *pasp))
    return box(
        codec,
        b"\x00" * 6
        + struct.pack(">H", 1)
        + b"\x00" * 16
        + struct.pack(">HH", width, height)
        + struct.pack(">II", 0x480000, 0x480000)
        + b"\x00" * 4
        + struct.pack(">H", 1)
        + b"\x00" * 32
        + struct.pack(">Hh", 0x18, -1)
        + children,
    )


def trak(handler, timescale, entry, deltas, sizes, offset, display=(0, 0)):
    runs = []
    for delta in deltas:
        if runs and runs[-1][1] == delta:
            runs[-1][0] += 1
        else:
            runs.append([1, delta])
    if sizes:
        stsc = struct.pack(">IIII", 1, 1, len(sizes), 1)  # チャンク 1 つに、全部のフレーム
        stco = struct.pack(">II", 1, offset)
    else:
        stsc = stco = struct.pack(">I", 0)
    stbl = box(
        b"stbl",
        full_box(b"stsd", struct.pack(">I", 1) + entry)
        + full_box(b"stts", struct.pack(">I", len(runs)) + b"".join(struct.pack(">II", *run) for run in runs))
        + full_box(b"stsc", stsc)
        + full_box(b"stsz", struct.pack(">II", 0, len(sizes)) + b"".join(struct.pack(">I", s) for s in sizes))
        + full_box(b"stco", stco),
    )
    duration = sum(deltas)
    tkhd = full_box(
        b"tkhd",
        struct.pack(">IIIII", 0, 0, 1, 0, duration)
        + b"\x00" * 8
        + struct.pack(">hhhH", 0, 0, 0, 0)
        + MATRIX
        + struct.pack(">II", int(display[0] * 65536), int(display[1] * 65536)),
        flags=3,
    )
    mdhd = full_box(b"mdhd", struct.pack(">IIIIHH", 0, 0, timescale, duration, 0x55C4, 0))
    hdlr = full_box(b"hdlr", struct.pack(">I4s", 0, handler) + b"\x00" * 12 + b"Handler\x00")
    return box(b"trak", tkhd + box(b"mdia", mdhd + hdlr + box(b"minf", stbl)))


def make_mp4(
    width=SIZE,
    height=SIZE,
    timescale=12288,
    deltas=(512,) * FRAMES,
    codec=b"avc1",
    display=None,
    pasp=(1, 1),
    audio=False,
    video_tracks=1,
    moov_first=False,
    shift=0,
):
    """ffmpeg が書くのと同じ並び（ftyp・mdat・moov）の MP4。12288 と 512 で 24fps。"""
    sample = 10
    video = b"\x01" * (sample * len(deltas))
    sound = b"\x02" * 16 if audio else b""
    ftyp = box(b"ftyp", b"isom" + struct.pack(">I", 512) + b"isomiso2avc1mp41")

    def moov(base):
        traks = b""
        for _ in range(video_tracks):
            entry = visual_entry(codec, width, height, pasp)
            traks += trak(b"vide", timescale, entry, deltas, [sample] * len(deltas), base + shift, display or (width, height))
        if audio:
            traks += trak(b"soun", 44100, box(b"mp4a", b"\x00" * 28), (1024,), [len(sound)], base + len(video))
        return box(b"moov", traks)

    if moov_first:
        base = len(ftyp) + len(moov(0)) + 8
        return ftyp + moov(base) + box(b"mdat", video + sound)
    base = len(ftyp) + 8
    return ftyp + box(b"mdat", video + sound) + moov(base)


class CheckRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="check_repo_test_")
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(self.root)
        for name in COPIED:
            source = os.path.join(REPO, name)
            if os.path.isdir(source):
                shutil.copytree(source, os.path.join(self.root, name))
            else:
                shutil.copyfile(source, os.path.join(self.root, name))
        for name in AVATARS:
            self.make_avatar(name)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- 写しを書き換える ----

    def path(self, relative):
        return os.path.join(self.root, *relative.split("/"))

    def write(self, relative, data):
        path = self.path(relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, bytes):
            with open(path, "wb") as f:
                f.write(data)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(data)

    def read(self, relative):
        with open(self.path(relative), encoding="utf-8", newline="") as f:
            return f.read()

    def edit(self, relative, old, new):
        text = self.read(relative)
        self.assertIn(old, text)
        self.write(relative, text.replace(old, new, 1))

    def append(self, relative, text):
        self.write(relative, self.read(relative) + text)

    def remove(self, relative):
        if os.path.isdir(self.path(relative)):
            shutil.rmtree(self.path(relative))
        else:
            os.remove(self.path(relative))

    def reset(self, relative):
        shutil.copyfile(os.path.join(REPO, *relative.split("/")), self.path(relative))

    def make_avatar(self, name, readme_from=None):
        where = "assets/" + name
        with open(os.path.join(REPO, "assets", readme_from or name, "README.md"), encoding="utf-8") as f:
            self.write(where + "/README.md", f.read())
        self.write(where + "/preview.png", make_png())
        self.write(where + "/loop_mouthless_h264.mp4", make_mp4())
        self.write(where + "/mouth_track.json", json.dumps(track_data()))
        for image in MOUTH:
            self.write(where + "/mouth/" + image, make_png())

    def reset_avatar(self):
        shutil.rmtree(self.path(WHERE))
        self.make_avatar(AVATAR)

    def video(self, **options):
        self.write(VIDEO, make_mp4(**options))

    def track(self, **changes):
        self.write(TRACK, json.dumps(track_data(**changes)))

    # ---- 調べる ----

    def problems(self):
        return check_repo.Checker(self.root).run()

    def assertFinds(self, fragment, about=None):
        """fragment を含む問題があるか。about を渡すと、その「about: …」の問題の中だけを探す。"""
        problems = self.problems()
        self.assertTrue(
            any(fragment in message and (about is None or message.startswith(about + ": ")) for message in problems),
            "「%s」が見つからない（%s）:\n  %s" % (fragment, about or "全体", "\n  ".join(problems) or "（問題なし）"),
        )

    def assertClean(self):
        self.assertEqual(self.problems(), [])

    # ---- 元のまま ----

    def test_repository_passes(self):
        problems, checked = check_repo.check(REPO)
        self.assertEqual(problems, [])
        self.assertEqual(checked, len(AVATARS))

    def test_copy_passes(self):
        self.assertClean()

    def test_main_reports_without_a_traceback(self):
        self.write(TRACK, "42")
        original = check_repo.ROOT
        check_repo.ROOT = self.root
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = check_repo.main()
        finally:
            check_repo.ROOT = original
        self.assertEqual(code, 1)
        self.assertIn("NG: 1 件", out.getvalue())
        self.assertIn(TRACK + ": { } で囲んだデータではありません", out.getvalue())

    # ---- 調べるファイルの一覧 ----

    def test_without_git_every_file_is_checked(self):
        # git が無い時（ZIP で落とした時など）は、.gitignore に合う名前でも調べる（ZIP の中の物は全部 git に入っていた）
        self.write(".venv/Scripts/python.exe", b"MZ")
        self.write(WHERE + "/.venv/evil.exe", b"MZ")
        self.assertFinds("置けない場所です", about=".venv/Scripts/python.exe")
        self.assertFinds("アバターのフォルダに置けるのは", about=WHERE + "/.venv/evil.exe")

    def test_committed_files_in_ignored_folders_are_checked(self):
        # .gitignore に合う名前でも、git に入れた物（git add -f）は CI で取り出されるので調べる。
        # 手元だけにあって、git が無視する物は調べない
        git = shutil.which("git")
        if git is None:
            self.skipTest("git が入っていない")

        def run(*args):
            subprocess.run([git, "-C", self.root, *args], capture_output=True, check=True)

        run("-c", "init.defaultBranch=main", "init", "-q")
        self.write(".venv/Scripts/python.exe", b"MZ")  # 手元だけで、無視される
        self.write(WHERE + "/.venv/evil.exe", b"MZ")  # .gitignore に合うが、git に入れる
        run("add", "-A")
        run("add", "-f", WHERE + "/.venv/evil.exe")
        problems = self.problems()
        self.assertTrue(any(p.startswith(WHERE + "/.venv/evil.exe: ") for p in problems), problems)
        self.assertFalse(any(p.startswith(".venv/") for p in problems), problems)

    # ---- assets/ の外に置けるファイル ----

    def test_files_outside_assets(self):
        for relative, fragment in (
            ("tool.exe", "リポジトリの直下に置けるのは"),
            ("notes.txt", "リポジトリの直下に置けるのは"),
            ("tools/run.bat", "tools/ に置けるのは"),
            ("tests/data.json", "tests/ に置けるのは"),
            (".github/run.exe", ".github/ に置けるのは"),
            ("docs/notes.md", "置けない場所です"),
        ):
            with self.subTest(relative=relative):
                self.write(relative, b"MZ")
                self.assertFinds(fragment, about=relative)
                self.remove(relative)

    def test_text_files_that_are_not_utf8(self):
        for relative in (".github/workflows/extra.yml", "tools/extra.py", ".github/NOTES.md"):
            with self.subTest(relative=relative):
                self.write(relative, "# 作者\n".encode("cp932"))
                self.assertFinds(relative + ": UTF-8 の文字として読めません")
                self.remove(relative)

    # ---- assets/ に置けるファイル ----

    def test_files_that_cannot_be_placed(self):
        for label, relative, data, fragment in (
            ("2 本目の .mp4（中身は ZIP）", WHERE + "/extra.mp4", b"PK\x03\x04" + b"\x00" * 32, "extra.mp4: アバターのフォルダに置けるのは"),
            ("ほかの .json", WHERE + "/notes.json", "{ not json", "notes.json: アバターのフォルダに置けるのは"),
            ("決まっていない名前の .png", WHERE + "/thumb.png", make_png(), "thumb.png: アバターのフォルダに置けるのは"),
            ("実行ファイル", WHERE + "/tool.exe", b"MZ\x90\x00", "tool.exe: アバターのフォルダに置けるのは"),
            ("assets/ の直下のファイル", "assets/tool.exe", b"MZ\x90\x00", "assets/tool.exe: assets/ の直下には"),
            ("mouth/ の .mp4", WHERE + "/mouth/x.mp4", b"MZ\x90\x00", "mouth/x.mp4: 口の画像は"),
            ("決まっていない名前の口", WHERE + "/mouth/smile.png", make_png(), "mouth/smile.png: 口の画像は"),
            ("mouth/ の中のフォルダ", WHERE + "/mouth/old/closed.png", make_png(), "mouth/old/closed.png: 口の画像は"),
            ("動画の名前のフォルダ", WHERE + "/x_mouthless_h264.mp4/a.md", "x", "x_mouthless_h264.mp4/a.md: アバターのフォルダに置けるのは"),
        ):
            with self.subTest(label=label):
                self.reset_avatar()
                self.write(relative, data)
                self.assertFinds(fragment)
                self.remove(relative if not relative.endswith("/a.md") else relative[: -len("/a.md")])

    def test_names_in_other_case(self):
        # 大文字小文字を区別しない Windows では、上書きになって別のファイルができないので、元のファイルを先に消す
        for original, renamed, fragment in (
            ("mouth/e.png", "mouth/e.PNG", "mouth/e.PNG: 口の画像は"),
            ("preview.png", "Preview.png", "Preview.png: アバターのフォルダに置けるのは"),
        ):
            with self.subTest(renamed=renamed):
                self.reset_avatar()
                self.remove(WHERE + "/" + original)
                self.write(WHERE + "/" + renamed, make_png())
                self.assertFinds(fragment)

    def test_extra_documents_are_fine(self):
        self.write(WHERE + "/LICENSE.md", "# License\n\nCC0 1.0\n")
        self.assertClean()

    def test_required_files(self):
        for relative, fragment in (
            (WHERE + "/README.md", AVATAR + ": README.md がありません"),
            (TRACK, AVATAR + ": mouth_track.json がありません"),
            (VIDEO, "は 1 つだけ置きます（今は 0 個）"),
            (WHERE + "/mouth/closed.png", "mouth: closed.png がありません"),
            (WHERE + "/mouth", "mouth: open.png がありません"),
        ):
            with self.subTest(relative=relative):
                self.reset_avatar()
                self.remove(relative)
                self.assertFinds(fragment)

    def test_required_file_names_are_case_sensitive(self):
        # Windows は「closed.png」で「Closed.png」を開けるが、GitHub と Player では開けない
        os.rename(self.path(WHERE + "/mouth/closed.png"), self.path(WHERE + "/mouth/Closed.png"))
        self.assertFinds("mouth: closed.png がありません")

    def test_a_folder_with_the_name_of_a_required_file_is_not_enough(self):
        # ファイルと同じ名前のフォルダ（中に、置けそうなファイル）を、そのファイルと見てはいけない
        for relative, inner, data, fragment in (
            (WHERE + "/mouth/closed.png", "x.png", make_png(), "mouth: closed.png がありません"),
            (TRACK, "x.json", "{}", AVATAR + ": mouth_track.json がありません"),
            (WHERE + "/README.md", "x.md", "## 作者\n", AVATAR + ": README.md がありません"),
            (VIDEO, "x.mp4", make_mp4(), "は 1 つだけ置きます（今は 0 個）"),
        ):
            with self.subTest(relative=relative):
                self.reset_avatar()
                self.remove(relative)
                self.write(relative + "/" + inner, data)
                self.assertFinds(fragment)

    def test_two_videos(self):
        self.write(WHERE + "/second_mouthless_h264.mp4", make_mp4())
        self.assertFinds("は 1 つだけ置きます（今は 2 個）")

    def test_no_avatars(self):
        for name in AVATARS:
            self.remove("assets/" + name)
        self.assertFinds("assets/ に、アバターのフォルダがありません")

    def test_symlink_in_assets(self):
        target = self.path(WHERE + "/mouth/closed.png")
        link = self.path(WHERE + "/mouth/u.png")
        os.remove(link)
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("この環境では、シンボリックリンクを作れない（Windows は権限が要る）")
        self.assertFinds("u.png: シンボリックリンクは置けません")

    # ---- アバターの README.md ----

    def test_avatar_readme(self):
        for label, old, new, fragment in (
            ("見出しが ###", "## 作者", "### 作者", "「## 作者」の見出しがありません"),
            ("見出しがない", "## 利用条件", "利用条件", "「## 利用条件」の見出しがありません"),
            ("中身が空", "CC0 1.0 Universal (Public Domain)", "", "「## ライセンス」の下が空です"),
        ):
            with self.subTest(label=label):
                self.reset_avatar()
                self.edit(WHERE + "/README.md", old, new)
                self.assertFinds(fragment, about=WHERE + "/README.md")

    def test_avatar_readme_heading_with_more_words(self):
        self.edit(WHERE + "/README.md", "## 作者", "## 作者（Author）")
        self.assertClean()

    def test_documents_that_are_not_utf8(self):
        for relative in (WHERE + "/README.md", WHERE + "/NOTES.md"):
            with self.subTest(relative=relative):
                self.reset_avatar()
                self.write(relative, "# 作者\n".encode("cp932"))
                self.assertFinds(relative + ": UTF-8 の文字として読めません")

    # ---- PNG ----

    def test_png(self):
        good = make_png()
        broken = bytearray(good)
        broken[good.index(b"IDAT") + 4] ^= 0xFF  # IDAT の中身を 1 バイト変える
        for label, data, fragment in (
            ("PNG でない", b"GIF89a" + b"\x00" * 16, "PNG のファイルではありません"),
            ("先頭の 8 バイトだけ", good[:8], "途中で切れています"),
            ("途中で切れている", good[:-5], "途中で切れています"),
            ("IEND がない", good[:-12], "途中で切れています"),
            ("CRC が合わない", bytes(broken), "IDAT の CRC が合いません"),
            ("終わりの後ろに余り", good + b"PK\x03\x04", "IEND）の後ろに"),
            ("IHDR が最初でない", good[:8] + png_chunk(b"tEXt", b"a\x00b") + good[8:], "IHDR ではありません"),
            ("読めない種類のチャンク", make_png(chunks=[(b"CgBI", b"\x00" * 4)]), "チャンク（CgBI）"),
            ("画像のデータが短い", make_png(width=3, rows=(b"\x00" + b"\x00" * 8) * 2), "長さが、大きさ（IHDR）と合いません"),
            ("画像のデータが長い", make_png(rows=(b"\x00" + b"\x00" * 8) * 3), "大きさ（IHDR）より長いです"),
        ):
            with self.subTest(label=label):
                self.write(WHERE + "/mouth/open.png", data)
                self.assertFinds(fragment, about=WHERE + "/mouth/open.png")

    def test_png_variants_that_are_fine(self):
        for label, data in (
            ("インターレース", make_png(width=5, height=5, interlace=1)),
            ("説明のチャンク付き", make_png(chunks=[(b"tEXt", b"Software\x00x")])),
        ):
            with self.subTest(label=label):
                self.write(WHERE + "/preview.png", data)
                self.assertClean()

    # ---- 動画 ----

    def test_video_format(self):
        good = make_mp4()
        for label, data, fragment in (
            ("MP4 でない", b"PK\x03\x04" + b"\x00" * 60, "MP4 のファイルではありません"),
            ("ftyp の箱だけ", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12, "moov の箱がありません"),
            ("ftyp の箱の後ろに半端なバイト", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 16, "箱の頭が途中で切れています"),
            ("途中で切れている", good[:-7], "箱（moov）が途中で切れています"),
            ("データの場所が外", make_mp4(shift=1000), "mdat の箱の外"),
            ("H.265", make_mp4(codec=b"hvc1"), "H.264（avc1）にします（今は hvc1）"),
            ("映像が 2 本", make_mp4(video_tracks=2), "映像のトラックは 1 本にします（今は 2 本）"),
            ("映像がない", make_mp4(video_tracks=0, audio=True), "映像のトラックは 1 本にします（今は 0 本）"),
            ("フレームがない", make_mp4(deltas=()), "映像のフレームがありません"),
            ("VFR", make_mp4(deltas=(512, 1024, 512)), "CFR にします"),
            ("画素が正方形でない", make_mp4(pasp=(2, 1)), "画素の縦横比が 1:1 ではありません"),
            ("表示の大きさが違う", make_mp4(display=(32, 16)), "表示の大きさ（32x16）が、画素の数（16x16）と違います"),
        ):
            with self.subTest(label=label):
                self.write(VIDEO, data)
                self.assertFinds(fragment, about=VIDEO)

    def test_video_and_track_disagree(self):
        for label, video, track, fragment in (
            ("fps", {}, {"fps": 30}, "動画の fps（24）と、mouth_track.json の fps（30）が違います"),
            ("大きさ", {"width": 32}, {}, "動画の大きさ（32x16）と、mouth_track.json の width・height（16x16）が違います"),
            ("JSON が少ない", {}, {"frames": frames(FRAMES - 1)}, "より少ないです"),
            ("JSON が 2 つ多い", {}, {"frames": frames(FRAMES + 2)}, "より多すぎます"),
        ):
            with self.subTest(label=label):
                self.video(**video)
                self.track(**track)
                self.assertFinds(fragment, about=WHERE)

    def test_video_variants_that_are_fine(self):
        for label, video, track in (
            ("JSON が 1 つ多い（2026011902 と同じ）", {}, {"frames": frames(FRAMES + 1)}),
            ("音声のトラック付き（2026011902 と同じ）", {"audio": True}, {}),
            ("moov が前（faststart）", {"moov_first": True}, {}),
            ("時間の単位で割り切れない fps", {"timescale": 90000, "deltas": (3753, 3754, 3754)}, {"fps": 24000 / 1001}),
            ("pasp の箱なし", {"pasp": None}, {}),
        ):
            with self.subTest(label=label):
                self.video(**video)
                self.track(**track)
                self.assertClean()

    # ---- mouth_track.json ----

    def test_track_root_is_not_an_object(self):
        for text in ("[]", "null", "1", '"fps width height frames"'):
            with self.subTest(text=text):
                self.write(TRACK, text)
                self.assertFinds("{ } で囲んだデータではありません")

    def test_track_not_json(self):
        for label, data in (
            ("途中で切れている", "{"),
            ("BOM 付き", "﻿" + json.dumps(track_data())),
        ):
            with self.subTest(label=label):
                self.write(TRACK, data)
                self.assertFinds("JSON として読めません")

    def test_track_with_values_browsers_cannot_read(self):
        nan_quad = [[float("nan"), 4.0]] + QUAD[1:]
        for label, data, fragment in (
            ("座標に NaN", track_data(frames=frames(first={"quad": nan_quad, "valid": True})), "NaN は JSON の値ではありません"),
            ("知らない項目に Infinity", track_data(note=float("inf")), "Infinity は JSON の値ではありません"),
            ("fps に -Infinity", track_data(fps=float("-inf")), "-Infinity は JSON の値ではありません"),
        ):
            with self.subTest(label=label):
                self.write(TRACK, json.dumps(data))  # json.dumps は既定で NaN・Infinity を書く
                self.assertFinds(fragment)

    def test_track_types(self):
        for changes, fragment in (
            ({"fps": "abc"}, "fps は正の数"),
            ({"fps": 0}, "fps は正の数"),
            ({"fps": -24}, "fps は正の数"),
            ({"fps": True}, "fps は正の数"),
            ({"fps": None}, "fps は正の数"),
            ({"width": 0}, "width は正の整数"),
            ({"width": 16.5}, "width は正の整数"),
            ({"height": "16"}, "height は正の整数"),
            ({"frames": []}, "frames は、空でない配列"),
            ({"frames": "x"}, "frames は、空でない配列"),
            ({"frames": {"a": 1}}, "frames は、空でない配列"),
            ({"frames": frames(first="x")}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"quad": QUAD})}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"quad": QUAD, "valid": "true"})}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"quad": QUAD, "valid": 1})}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"valid": True})}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"valid": False})}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"quad": QUAD[:3], "valid": True})}, "形の正しくないフレームが 1 個"),
            ({"frames": frames(first={"quad": [["4", 4]] + QUAD[1:], "valid": True})}, "形の正しくないフレームが 1 個"),
            ({"calibration": {}}, "calibration は"),
            ({"calibration": {"offset": [0], "scale": 1, "rotation": 0}}, "calibration は"),
            ({"calibration": {"offset": [0, 0], "scale": 0, "rotation": 0}}, "calibration は"),
            ({"calibrationApplied": "yes"}, "calibrationApplied は"),
            ({"refSpriteSize": [0, 85]}, "refSpriteSize は"),
            ({"refSpriteSize": [128.5, 85]}, "refSpriteSize は"),
            ({"refSpriteSize": [128]}, "refSpriteSize は"),
        ):
            with self.subTest(changes=changes):
                self.track(**changes)
                self.assertFinds(fragment)

    def test_many_bad_frames_are_reported_once(self):
        self.track(frames=[1] * 10)
        found = [p for p in self.problems() if "形の正しくないフレーム" in p]
        self.assertEqual(len(found), 1, found)
        self.assertIn("10 個あります（0, 1, 2, 3, 4 … 番目", found[0])

    def test_track_missing_key(self):
        data = track_data()
        del data["width"]
        self.write(TRACK, json.dumps(data))
        self.assertFinds("「width」がありません")

    def test_track_variants_that_are_fine(self):
        for label, data in (
            ("valid が false（口を出さないフレーム）", track_data(frames=frames(first={"quad": QUAD, "valid": False}))),
            ("知らない項目", track_data(note="x")),
            ("fps が整数", track_data(fps=24)),
            ("refSpriteSize・calibration・calibrationApplied なし", {k: v for k, v in track_data().items() if k in check_repo.TRACK_KEYS}),
        ):
            with self.subTest(label=label):
                self.write(TRACK, json.dumps(data))
                self.assertClean()

    # ---- README.md のアバター一覧 ----

    def row(self):
        return next(line for line in self.read("README.md").split("\n") if line.startswith("| [" + AVATAR + "]"))

    def test_avatar_list(self):
        row = self.row()
        link = "[%s](assets/%s/)" % (AVATAR, AVATAR)
        for label, change, fragment in (
            ("行を消す", lambda: self.edit("README.md", row + "\n", ""), "アバター一覧に " + WHERE + "/ が載っていません"),
            (
                "行を消し、本文にパスだけ書く",
                lambda: (self.edit("README.md", row + "\n", ""), self.append("README.md", "\n" + WHERE + "/ を参照\n")),
                "アバター一覧に " + WHERE + "/ が載っていません",
            ),
            ("リンクを外し、画像だけ残す", lambda: self.edit("README.md", link, AVATAR), "assets/…/ へのリンクがありません"),
            ("同じ行が 2 回", lambda: self.edit("README.md", row, row + "\n" + row), WHERE + "/ が 2 回載っています"),
            ("フォルダを消し、行を残す", lambda: self.remove(WHERE), "アバター一覧の " + WHERE + "/ は、フォルダがありません"),
            ("作者が違う", lambda: self.edit("README.md", row, row.replace("| rotejin |", "| someone |")), "作者「someone」が"),
            ("ライセンスが違う", lambda: self.edit("README.md", row, row.replace("| CC0 1.0 |", "| CC BY 4.0 |")), "ライセンス「CC BY 4.0」が"),
            ("見出しがない", lambda: self.edit("README.md", "## アバター一覧", "## 一覧"), "「## アバター一覧」の見出しがありません"),
        ):
            with self.subTest(label=label):
                self.reset("README.md")
                if not os.path.isdir(self.path(WHERE)):
                    self.make_avatar(AVATAR)
                change()
                self.assertFinds(fragment, about="README.md")

    def test_avatar_list_with_encoded_folder_name(self):
        self.make_avatar("my avatar", readme_from=AVATAR)
        row = self.row()
        self.edit(
            "README.md",
            row,
            row + '\n| [my avatar](assets/my%20avatar/) | <img src="assets/my%20avatar/preview.png" width="120" alt=""> | rotejin | CC0 1.0 |',
        )
        self.assertClean()

    def test_root_readme_missing(self):
        self.remove("README.md")
        self.assertFinds("README.md がありません")

    # ---- 文書のリンク ----

    def test_document_links(self):
        outside = os.path.join(self.tmp, "outside.md")
        with open(outside, "w", encoding="utf-8") as f:
            f.write("x")
        for link in (
            "[x](changelog.md)",
            "[x](../outside.md)",
            "[x](missing.md)",
            "[x](/missing.md)",
            '<img src="%s/missing.png">' % WHERE,
            "<img src='%s/Preview.png'>" % WHERE,
        ):
            with self.subTest(link=link):
                self.reset("README.md")
                self.append("README.md", "\n" + link + "\n")
                self.assertFinds("README.md: リンクの先がありません")

    def test_missing_preview_breaks_the_list(self):
        self.remove(WHERE + "/preview.png")
        self.assertFinds("README.md: リンクの先がありません（大文字小文字も見ます・リポジトリの外は指せません）: " + WHERE + "/preview.png")

    def test_links_in_every_document(self):
        # アバターの説明の文書（NOTES.md）は、この時に作る
        for relative in (WHERE + "/README.md", WHERE + "/NOTES.md", ".github/SUPPORT.md", "CHANGELOG.md"):
            with self.subTest(relative=relative):
                self.reset_avatar()
                for document in (".github/SUPPORT.md", "CHANGELOG.md"):
                    self.reset(document)
                text = self.read(relative) if os.path.exists(self.path(relative)) else ""
                self.write(relative, text + "\n[x](missing.md)\n")
                self.assertFinds(relative + ": リンクの先がありません")

    def test_document_links_that_are_fine(self):
        self.append("README.md", "\n[x](CHANGELOG.md#2026-11-28)\n")
        self.append(".github/SUPPORT.md", "\n[x](/README.md)\n")
        self.append("CHANGELOG.md", "\n```\n[例](missing.md)\n```\n")  # コードの例の中は見ない
        self.assertClean()


if __name__ == "__main__":
    unittest.main()
