"""Tests for tools/check_repo.py. Standard library only.

    python -m unittest discover -s tests -v

Each test builds a small valid repository in a temporary folder, breaks one thing and
checks that tools/check_repo.py reports it (without a traceback).
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location("check_repo", os.path.join(REPO, "tools", "check_repo.py"))
check_repo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_repo)

PNG = check_repo.PNG_SIGNATURE + b"\x00" * 16
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16
TRACK = {
    "fps": 24.0,
    "width": 640,
    "height": 360,
    "refSpriteSize": [128, 85],
    "calibration": {"offset": [0.0, 0.0], "scale": 1.0, "rotation": 0.0},
    "calibrationApplied": False,
    "frames": [
        {"quad": [[10.0, 10.0], [50.0, 10.0], [50.0, 40.0], [10.0, 40.0]], "valid": True},
        {"quad": [[11.0, 10.0], [51.0, 10.0], [51.0, 40.0], [11.0, 40.0]], "valid": False},
    ],
}


class CheckRepoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.write("README.md",
                   "# Avatars\n\n"
                   "| [a1](assets/a1/) | <img src=\"assets/a1/preview.png\" width=\"120\"> |\n\n"
                   "[MIT License](LICENSE) / [support](.github/SUPPORT.md) / https://example.com/x\n")
        self.write("LICENSE", "MIT License\n")
        self.write("CHANGELOG.md", "# Changelog\n")
        self.write(".gitignore", "# local files\n.venv/\n__pycache__/\n*.tmp\n")
        self.write(".github/SUPPORT.md", "[README](../README.md#top)\n")
        self.write(".github/workflows/ci.yml", "name: CI\n")
        os.makedirs(os.path.join(self.root, "tools"))
        shutil.copy(os.path.join(REPO, "tools", "check_repo.py"), os.path.join(self.root, "tools", "check_repo.py"))
        self.write("assets/a1/README.md", "## 作者\nx\n## ライセンス\nCC0\n## 利用条件\nなし\n")
        self.write("assets/a1/loop_mouthless_h264.mp4", MP4)
        self.write("assets/a1/mouth_track.json", json.dumps(TRACK))
        self.write("assets/a1/preview.png", PNG)
        for name in ("closed", "open", "half"):
            self.write("assets/a1/mouth/%s.png" % name, PNG)

    def write(self, path, data):
        full = os.path.join(self.root, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))

    def track(self, **changes):
        data = json.loads(json.dumps(TRACK))
        data.update(changes)
        self.write("assets/a1/mouth_track.json", json.dumps(data))

    def problems(self):
        problems, checked = check_repo.check(self.root)
        self.assertEqual(checked, 1)
        return problems

    def assertProblem(self, text):
        problems = self.problems()
        self.assertTrue(any(text in p for p in problems), "%r not in %r" % (text, problems))

    def test_valid_repository_passes(self):
        self.assertEqual(self.problems(), [])

    def test_without_git_every_file_is_checked(self):
        # Without git (a downloaded ZIP), every file was in git, whatever .gitignore says.
        self.write(".venv/Scripts/python.exe", b"MZ")
        self.write("assets/a1/.venv/evil.exe", b"MZ")
        problems = self.problems()
        self.assertTrue(any(p.startswith(".venv/Scripts/python.exe:") for p in problems), problems)
        self.assertTrue(any(p.startswith("assets/a1/.venv/evil.exe:") for p in problems), problems)

    def test_committed_files_in_ignored_folders_are_checked(self):
        # A name that matches .gitignore can still be committed (git add -f), and CI
        # checks it out: only files that git ignores locally may be skipped.
        import subprocess

        git = shutil.which("git")
        if git is None:
            self.skipTest("git is not installed")

        def run(*args):
            subprocess.run([git, "-C", self.root, *args], capture_output=True, check=True)

        run("-c", "init.defaultBranch=main", "init", "-q")
        self.write(".venv/Scripts/python.exe", b"MZ")  # local and ignored: not checked
        self.write("assets/a1/.venv/evil.exe", b"MZ")  # matches .gitignore, but committed
        run("add", "-A")
        run("add", "-f", "assets/a1/.venv/evil.exe")
        problems = self.problems()
        self.assertTrue(any(p.startswith("assets/a1/.venv/evil.exe:") for p in problems), problems)
        self.assertFalse(any(p.startswith(".venv/") for p in problems), problems)

    def test_files_in_the_wrong_place(self):
        cases = {
            "assets/dummy.exe": "assets/ の直下",
            "assets/a1/run.bat": "アバターのフォルダに置けるのは",
            "tool.exe": "リポジトリの直下に置けるのは",
            "tools/run.bat": "tools/ に置けるのは",
            "docs/notes.md": "置けない場所",
        }
        for path, text in cases.items():
            with self.subTest(path=path):
                self.write(path, b"MZ")
                self.assertProblem(text)
                os.remove(os.path.join(self.root, *path.split("/")))

    def test_contents_must_match_the_extension(self):
        cases = {
            "assets/a1/extra.mp4": (b"not an mp4", "MP4 のファイルではありません"),
            "assets/a1/mouth/e.png": (b"GIF89a", "PNG のファイルではありません"),
            "assets/a1/notes.json": (b"{bad", "JSON として読めません"),
            "assets/a1/notes.md": ("## 作".encode("cp932"), "UTF-8 として読めません"),
        }
        for path, (data, text) in cases.items():
            with self.subTest(path=path):
                self.write(path, data)
                self.assertProblem(text)
                os.remove(os.path.join(self.root, *path.split("/")))

    def test_mouth_track_types(self):
        frame = TRACK["frames"][0]
        cases = [
            ({"fps": "24"}, "fps は"),
            ({"fps": 0}, "fps は"),
            ({"fps": True}, "fps は"),
            ({"width": 640.5}, "width は"),
            ({"height": -1}, "height は"),
            ({"frames": {"a": 1}}, "frames は"),
            ({"frames": []}, "frames は"),
            ({"frames": [1, 2]}, "0 番目が { } のまとまりではない"),
            ({"frames": [{"quad": [[0, 0], [1, 0], [1, 1]]}]}, "quad が"),
            ({"frames": [{"quad": [[0, 0], [1, 0], [1, "x"], [0, 1]]}]}, "quad が"),
            ({"frames": [dict(frame, valid=1)]}, "valid が"),
            ({"frames": [{"quad": frame["quad"]}]}, "valid が"),  # the tools always write valid
            ({"refSpriteSize": [128]}, "refSpriteSize は"),
            ({"calibration": {"offset": [0], "scale": 1.0, "rotation": 0.0}}, "calibration は"),
            ({"calibration": {"offset": [0, 0], "scale": 0, "rotation": 0.0}}, "calibration は"),
            ({"calibrationApplied": "no"}, "calibrationApplied は"),
        ]
        for changes, text in cases:
            with self.subTest(changes=changes):
                self.track(**changes)
                self.assertProblem(text)

    def test_mouth_track_shape(self):
        self.write("assets/a1/mouth_track.json", "[1, 2]")
        self.assertProblem("全体が { } のまとまり")
        self.write("assets/a1/mouth_track.json", "null")  # valid JSON, but not a track
        self.assertProblem("全体が { } のまとまり")
        self.write("assets/a1/mouth_track.json", '{"fps": NaN, "width": 1, "height": 1, "frames": []}')
        self.assertProblem("NaN は JSON の数として使えません")
        self.write("assets/a1/mouth_track.json", json.dumps({"fps": 24}))
        self.assertProblem("「frames」がありません")

    def test_many_bad_frames_are_summarised(self):
        self.track(frames=[1] * 10)
        problems = [p for p in self.problems() if "frames の" in p]
        self.assertEqual(len(problems), 1)
        self.assertIn("ほか 7 件", problems[0])

    def test_required_files(self):
        os.remove(os.path.join(self.root, "assets", "a1", "mouth", "open.png"))
        self.assertProblem("open.png がありません")

    def test_a_folder_with_the_name_of_a_required_file_is_not_enough(self):
        # A folder named like the file, holding an allowed file, used to count as the file.
        cases = {
            "assets/a1/mouth/closed.png": ("x.png", PNG, "closed.png がありません"),
            "assets/a1/mouth_track.json": ("x.json", "{}", "mouth_track.json がありません"),
            "assets/a1/README.md": ("x.md", "## 作者\n", "README.md がありません"),
            "assets/a1/loop_mouthless_h264.mp4": ("x.mp4", MP4, "*_mouthless_h264.mp4 は 1 つだけ置きます（今は 0 個）"),
        }
        for path, (inner, data, text) in cases.items():
            with self.subTest(path=path):
                full = os.path.join(self.root, *path.split("/"))
                with open(full, "rb") as f:
                    original = f.read()
                os.remove(full)
                self.write(path + "/" + inner, data)
                self.assertProblem(text)
                shutil.rmtree(full)
                self.write(path, original)

    def test_required_file_names_are_case_sensitive(self):
        # Windows finds "Closed.png" for "closed.png"; GitHub and the player do not.
        os.rename(os.path.join(self.root, "assets", "a1", "mouth", "closed.png"),
                  os.path.join(self.root, "assets", "a1", "mouth", "Closed.png"))
        self.assertProblem("closed.png がありません")

    def test_readme_list_matches_the_folders(self):
        self.write("assets/a2/README.md", "## 作者\n## ライセンス\n## 利用条件\n")
        self.write("assets/a2/loop_mouthless_h264.mp4", MP4)
        self.write("assets/a2/mouth_track.json", json.dumps(TRACK))
        self.write("assets/a2/mouth/closed.png", PNG)
        self.write("assets/a2/mouth/open.png", PNG)
        problems, _checked = check_repo.check(self.root)
        self.assertTrue(any("assets/a2/ が載っていません" in p for p in problems), problems)
        shutil.rmtree(os.path.join(self.root, "assets", "a2"))
        self.write("README.md", "[a1](assets/a1/) <img src=\"assets/a1/preview.png\"> [old](assets/gone/)\n")
        self.assertProblem("assets/gone/ が載っていますが、そのフォルダがありません")

    def test_links_and_images_must_exist_with_the_same_case(self):
        self.write("README.md", "[a1](assets/a1/) <img src=\"assets/a1/Preview.png\"> [x](LICENSE)\n")
        self.assertProblem("リンク先がありません（大文字小文字も同じにします）: assets/a1/Preview.png")
        os.remove(os.path.join(self.root, "assets", "a1", "preview.png"))
        self.write("README.md", "[a1](assets/a1/) <img src=\"assets/a1/preview.png\">\n")
        self.assertProblem("assets/a1/preview.png")

    def test_symbolic_links_are_refused(self):
        target = os.path.join(self.root, "assets", "a1", "preview.png")
        link = os.path.join(self.root, "assets", "a1", "mouth", "u.png")
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symbolic links here (Windows needs a privilege)")
        self.assertProblem("シンボリックリンクは置けません")

    def test_main_reports_without_a_traceback(self):
        self.write("assets/a1/mouth_track.json", "42")
        original = check_repo.ROOT
        check_repo.ROOT = self.root
        try:
            import contextlib
            import io

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = check_repo.main()
        finally:
            check_repo.ROOT = original
        self.assertEqual(rc, 1)
        self.assertIn("NG:", out.getvalue())

    def test_this_repository_passes(self):
        problems, checked = check_repo.check(REPO)
        self.assertEqual(problems, [])
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
