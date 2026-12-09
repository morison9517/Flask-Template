# =============================================================================
# test_config.py = 設定の読み方と、本番の安全装置を確かめる(DBは使わない)
#
#   ★test_ で始まるメソッドが1つのテスト。self.assertXxx が外れると「失敗」になる。
# =============================================================================

import os
import unittest
from pathlib import Path
from unittest import mock

from web.app import create_app
from web.config import DEFAULT_SECRET_KEYS, DevConfig, ProdConfig, _env_bool, get_config

PROJECT_DIR = Path(__file__).resolve().parent.parent


class TestEnvBool(unittest.TestCase):
    def test_reads_true_false_words(self):
        cases = {
            "true": True,
            " TRUE ": True,
            "1": True,
            "yes": True,
            "on": True,
            "false": False,
            "0": False,
            # ★書き間違いは False。FLASK_SECURE_COOKIES=Ture と打つと、True のつもりが外れる。
            "Ture": False,
        }
        for value, want in cases.items():
            # subTest = どの値で外れたかを、失敗の表示に出してくれる。
            with self.subTest(value=value), mock.patch.dict(os.environ, {"TEST_BOOL": value}):
                self.assertIs(_env_bool("TEST_BOOL", not want), want)

    def test_missing_uses_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertTrue(_env_bool("TEST_BOOL", True))
            self.assertFalse(_env_bool("TEST_BOOL", False))


class TestGetConfig(unittest.TestCase):
    def test_picks_class_by_flask_env(self):
        cases = {
            "production": ProdConfig,
            " Production ": ProdConfig,
            "development": DevConfig,
            # ★知らない値は安全側(開発モード)に倒す。
            "prod": DevConfig,
        }
        for value, want in cases.items():
            with self.subTest(value=value), mock.patch.dict(os.environ, {"FLASK_ENV": value}):
                self.assertIs(get_config(), want)


class TestProductionSafety(unittest.TestCase):
    def test_refuses_to_start_with_default_secret_key(self):
        # ★初期値はGitHubで誰でも読めるので、そのまま本番に出すとログイン状態を偽造される。
        for key in DEFAULT_SECRET_KEYS:

            class BadProd(ProdConfig):
                SECRET_KEY = key

            with self.subTest(key=key), self.assertRaises(RuntimeError):
                create_app(BadProd)

    def test_env_example_secret_key_is_known_default(self):
        # .env.example の見本だけ書き換えて、DEFAULT_SECRET_KEYS を直し忘れる事故を防ぐ。
        lines = (PROJECT_DIR / ".env.example").read_text(encoding="utf-8").splitlines()
        values = [line.split("=", 1)[1].strip() for line in lines if line.startswith("SECRET_KEY=")]

        self.assertEqual(len(values), 1, ".env.example に SECRET_KEY の行がありません")
        self.assertIn(values[0], DEFAULT_SECRET_KEYS)

    def test_production_cookies_are_protected(self):
        # ★HttpOnly が無いとJavaScriptから盗まれ、Secure が無いとHTTPで暗号化されずに流れる。
        self.assertTrue(ProdConfig.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(ProdConfig.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertTrue(ProdConfig.REMEMBER_COOKIE_HTTPONLY)
        self.assertEqual(ProdConfig.REMEMBER_COOKIE_SAMESITE, "Lax")
        # 「ログインしたまま」のクッキーにも、同じ Secure の設定が効いていること。
        self.assertEqual(ProdConfig.REMEMBER_COOKIE_SECURE, ProdConfig.SESSION_COOKIE_SECURE)
        self.assertFalse(ProdConfig.DEBUG)
