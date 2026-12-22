"""Номер выпуска приложения (.github/scripts/app-version.sh): один для основной сборки и Funnel, только растёт.

Файл одинаков в alerts_bot, weather-telegram-bot и server-monitor-bot."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "app-version.sh"
# только в git-клоне на Linux: на сервер код приходит без .git, там эта проверка не нужна
READY = (ROOT / ".git").exists() and sys.platform == "linux" and shutil.which("git") and shutil.which("bash")


@unittest.skipUnless(READY, "нужен git-клон, git и bash")
class AppVersionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITHUB_"))}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        self.git("init", "-q")
        (self.dir / "android").mkdir()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.dir, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, base="1.1", *tags):
        (self.dir / "android" / "version.txt").write_text(base + "\n")
        self.git("add", ".")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        for tag in tags:
            self.git("tag", tag)
        return self.git("rev-parse", "HEAD")

    def run_script(self, **env):
        return subprocess.run(["bash", str(SCRIPT)], cwd=self.dir, env={**self.env, **env},
                              capture_output=True, text=True)

    def out(self, **env):
        r = self.run_script(**env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_first_common_number(self):
        for app, funnel in (("1.0.17", "1.0.6"), ("1.0.11", "1.0.4"), ("0.3.16", "0.1.4")):
            with self.subTest(app=app):
                self.setUp()
                self.commit("1.1", f"app-v{app}", f"funnel-v{funnel}", "funnel-latest")
                self.commit("1.1")
                self.assertEqual(self.out(), "version=1.1.0")

    def test_no_releases_yet(self):
        self.commit("1.1")
        self.assertEqual(self.out(), "version=1.1.0")

    def test_small_update(self):
        self.commit("1.1", "app-v1.1.9", "funnel-v1.1.9")
        self.commit("1.1")
        self.assertEqual(self.out(), "version=1.1.10")

    def test_big_update(self):
        self.commit("1.1", "app-v1.1.9", "funnel-v1.1.9")
        self.commit("1.2")
        self.assertEqual(self.out(), "version=1.2.0")

    def test_one_build_failed_before(self):
        """Funnel прошлого выпуска не собрался — номер всё равно общий и больше обоих."""
        self.commit("1.1", "app-v1.1.3", "funnel-v1.1.2")
        self.commit("1.1")
        self.assertEqual(self.out(), "version=1.1.4")

    def test_never_goes_down(self):
        self.commit("1.1", "app-v1.3.0")
        self.commit("1.1")
        self.assertEqual(self.out(), "version=1.3.1")

    def test_after_99(self):
        self.commit("1.1", "app-v1.1.99")
        self.commit("1.1")
        self.assertEqual(self.out(), "version=1.2.0")

    def test_rerun_same_commit(self):
        self.commit("1.1", "app-v1.1.0")
        self.assertEqual(self.out(), "version=1.1.0")

    def test_rerun_old_commit(self):
        old = self.commit("1.1")
        self.commit("1.1", "app-v1.1.1")
        self.assertEqual(self.out(GITHUB_SHA=old), "skip=true")

    def test_manual_tag(self):
        self.commit("1.1", "app-v2.0.0")
        self.assertEqual(self.out(GITHUB_REF="refs/tags/app-v2.0.0"), "version=2.0.0")
        self.assertNotEqual(self.run_script(GITHUB_REF="refs/tags/app-v2.0").returncode, 0)

    def test_bad_version_file(self):
        self.commit("1.1.0")
        self.assertNotEqual(self.run_script().returncode, 0)

    def test_repo_version_file(self):
        self.assertTrue(re.fullmatch(r"\d+\.\d+\n?", (ROOT / "android" / "version.txt").read_text()))


if __name__ == "__main__":
    unittest.main()
