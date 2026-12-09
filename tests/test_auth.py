# =============================================================================
# test_auth.py = 登録 → ログイン → ログアウトを、ブラウザと同じ手順で通しで確かめる
#
#   締め出し・成りすまし対策(CSRF)・ログアウト後の古いクッキーが、
#   「アプリにつないだ状態で」効いているかを見る。
#   ★DBを使う。箱の外で動かすと、このファイルのテストは飛ばされる。
# =============================================================================

import html
import re
import unittest
from urllib.parse import quote

from tests.base import AppTestCase
from web.auth.routes import _safe_redirect_target
from web.loginlimit import MAX_ATTEMPTS
from web.models import User

# ログイン画面のフォームの送り先(action)。
_LOGIN_FORM = re.compile(r'<form method="post" action="([^"]*)" class="stacked-form"')


class TestRegisterLoginLogout(AppTestCase):
    def count_users(self) -> int:
        with self.app.app_context():
            return User.query.count()

    def test_full_flow(self):
        res = self.register("alice", "correct-horse")
        self.assertEqual(res.headers["Location"], "/", "登録後はトップへ")
        self.assertTrue(self.logged_in(), "登録後はログイン済みのはず")

        self.logout()
        self.assertFalse(self.logged_in(), "ログアウトできていません")

        res = self.login("alice", "correct-horse")
        self.assertEqual(res.headers["Location"], "/")
        self.assertTrue(self.logged_in(), "ログインできていません")

    def test_password_is_not_stored_as_is(self):
        self.register("alice", "correct-horse")

        with self.app.app_context():
            user = User.query.filter_by(username="alice").one()
            # ★生のまま保存すると、DBが盗まれた時点で全員のパスワードが漏れる。
            self.assertNotIn("correct-horse", user.password_hash)
            self.assertNotIn("password_hash", user.to_dict())

    def test_register_rejects_invalid_input(self):
        cases = {
            "パスワードが短い": ("bob", "short", "short"),
            "確認が一致しない": ("bob", "password-1", "password-2"),
            "ユーザー名が空": ("  ", "password-1", "password-1"),
            "ユーザー名が長すぎ": ("あ" * 81, "password-1", "password-1"),
        }
        for name, (username, password, confirm) in cases.items():
            with self.subTest(name):
                form = {"username": username, "password": password, "password_confirm": confirm}
                res = self.submit("/auth/register", "/auth/register", form)
                self.assertEqual(res.status_code, 200, "入力画面に戻るはず")

        self.assertEqual(self.count_users(), 0, "間違った入力でユーザーが作られました")

    def test_register_rejects_duplicate_username(self):
        self.register("alice", "correct-horse")

        other = self.new_client()
        self.register("alice", "another-pass", client=other)

        self.assertEqual(self.count_users(), 1, "同じ名前で2人目が作られました")
        self.assertFalse(self.logged_in(other))

    def test_wrong_password_does_not_tell_which_is_wrong(self):
        # ★「ユーザー名が違います」と出すと、どの名前が実在するかを教えてしまう。
        self.register("alice", "correct-horse")
        message = "ユーザー名またはパスワードが正しくありません。"

        wrong_pass = self.login("alice", "wrong", client=self.new_client())
        no_user = self.login("nobody", "wrong", client=self.new_client())

        self.assertIn(message, wrong_pass.get_data(as_text=True))
        self.assertIn(message, no_user.get_data(as_text=True))

    def test_copied_cookies_do_not_work_after_logout(self):
        # ★ログインの控え(loginsession.py)が壊れると、ログアウト後も
        #   写したクッキーでそのまま入れてしまう(共用PCや盗まれたクッキー)。
        self.register("alice", "correct-horse")
        self.logout()
        self.login("alice", "correct-horse")

        stolen = {
            name: self.client.get_cookie(name).value
            for name in ("session", "remember_token")
            if self.client.get_cookie(name)
        }
        self.assertIn("remember_token", stolen, "「ログインしたまま」のクッキーが出ていません")

        self.logout()

        attacker = self.new_client()
        for name, value in stolen.items():
            attacker.set_cookie(name, value)
        self.assertFalse(self.logged_in(attacker), "ログアウト後なのに、写したクッキーで入れます")


class TestLoginProtection(AppTestCase):
    def test_locked_out_even_with_correct_password(self):
        self.register("alice", "correct-horse", client=self.new_client())
        attacker = self.new_client(ip="198.51.100.7")

        for i in range(1, MAX_ATTEMPTS + 1):
            res = self.login("alice", "wrong", client=attacker)
            want = 429 if i == MAX_ATTEMPTS else 200
            self.assertEqual(res.status_code, want, f"{i}回目")

        # 同じアクセス元からは、正しいパスワードでも入れない(照合まで進ませない)。
        res = self.login("alice", "correct-horse", client=attacker)
        self.assertEqual(res.status_code, 429)
        self.assertFalse(self.logged_in(attacker), "締め出し中なのにログインできます")

        # 別のアクセス元(本人)は入れる。
        self.login("alice", "correct-horse", client=self.new_client(ip="198.51.100.8"))

    def test_login_without_csrf_token_is_rejected(self):
        # 罠のサイトからの送信を想定:画面を開かずに、いきなり送る。
        self.register("alice", "correct-horse", client=self.new_client())

        res = self.client.post(
            "/auth/login", data={"username": "alice", "password": "correct-horse"}
        )

        self.assertEqual(res.status_code, 400)
        self.assertFalse(self.logged_in(), "整理券なしでログインできてしまいます")

    def test_logout_requires_post(self):
        # ★GETでログアウトできると、<img src="/auth/logout"> を踏むだけで追い出される。
        self.register("alice", "correct-horse")

        self.assertEqual(self.client.get("/auth/logout").status_code, 405)
        self.assertTrue(self.logged_in())

    def test_login_returns_to_own_site_only(self):
        # ログイン必須ページから飛ばされて来た人は、ログイン後に元のページへ戻る。
        # ★画面のフォームが ?next= を落とすと、いつもトップへ戻ってしまう。
        #   なので「画面を開く → そのフォームの送り先に送る」をブラウザと同じ順でたどる。
        self.register("alice", "correct-horse", client=self.new_client())

        cases = {
            "/mypage": "/mypage",
            "/mypage?tab=1": "/mypage?tab=1",
            "https://evil.example": "/",
            "//evil.example": "/",
            "/\\evil.example": "/",
        }
        for next_page, want in cases.items():
            with self.subTest(next=next_page):
                browser = self.new_client()
                page = f"/auth/login?next={quote(next_page, safe='')}"
                found = _LOGIN_FORM.search(browser.get(page).get_data(as_text=True))
                self.assertIsNotNone(found, "ログイン画面にフォームがありません")

                form = {"username": "alice", "password": "correct-horse"}
                res = self.submit(page, html.unescape(found.group(1)), form, browser)

                self.assertEqual(res.headers["Location"], want)


class TestSafeRedirectTarget(unittest.TestCase):
    def test_only_own_site(self):
        # ★ここが壊れると、?next=https://偽サイト というリンクを配られ、
        #   ログイン直後に偽サイトへ飛ばされる(オープンリダイレクト)。
        cases = {
            None: "/",
            "": "/",
            "/mypage": "/mypage",
            "/mypage?tab=1": "/mypage?tab=1",
            "https://evil.example": "/",
            "//evil.example": "/",
            # ★ブラウザは \ を / と同じに扱うので、/\evil.example は //evil.example(外部)になる。
            "/\\evil.example": "/",
            "/mypage\\..": "/",
            "javascript:alert(1)": "/",
            "mypage": "/",
        }
        for target, want in cases.items():
            with self.subTest(target=target):
                self.assertEqual(_safe_redirect_target(target), want)
