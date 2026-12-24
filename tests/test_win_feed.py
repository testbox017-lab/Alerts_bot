"""Лента обновлений приложения для Windows: .github/scripts/win-feed.py."""
import importlib.util
import json
import os
import pathlib
import tempfile
import unittest

PATH = os.path.join(os.path.dirname(__file__), "..", ".github", "scripts", "win-feed.py")


@unittest.skipUnless(os.path.exists(PATH), "нет .github (выложенный код)")
class WinFeedTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("win_feed", PATH)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def feed(self, folder, items):
        assets = []
        for kind, version in items:
            name = f"Lab.App-{version}-{kind.lower()}.nupkg"
            with open(os.path.join(folder, name), "w") as f:
                f.write(kind + version)
            assets.append({"Version": version, "Type": kind, "FileName": name, "Size": len(kind + version)})
        with open(os.path.join(folder, "releases.win.json"), "w") as f:
            json.dump({"Assets": assets}, f)

    def test_prune_keeps_new_full_and_last_deltas(self):
        self.feed(self.dir, [("Full", "1.0.9"), ("Full", "1.0.10")] + [("Delta", f"1.0.{i}") for i in range(1, 11)])
        self.m.prune(self.dir, "1.0.10")
        with open(os.path.join(self.dir, "releases.win.json")) as f:
            got = [(a["Type"], a["Version"]) for a in json.load(f)["Assets"]]
        self.assertEqual(got, [("Full", "1.0.10")] + [("Delta", f"1.0.{i}") for i in range(3, 11)])
        self.assertEqual(sum(n.endswith(".nupkg") for n in os.listdir(self.dir)), 9)

    def test_prune_without_new_full_fails(self):
        self.feed(self.dir, [("Full", "1.0.0")])
        with self.assertRaises(SystemExit):
            self.m.prune(self.dir, "1.0.1")

    def test_fetch_takes_last_full_and_deltas(self):
        src, dst = os.path.join(self.dir, "src"), os.path.join(self.dir, "dst")
        os.mkdir(src)
        self.feed(src, [("Full", "1.0.1"), ("Full", "1.0.2"), ("Delta", "1.0.2")])
        self.m.fetch(dst, pathlib.Path(src).as_uri() + "/")
        self.assertEqual(sorted(os.listdir(dst)), ["Lab.App-1.0.2-delta.nupkg", "Lab.App-1.0.2-full.nupkg"])


if __name__ == "__main__":
    unittest.main()
