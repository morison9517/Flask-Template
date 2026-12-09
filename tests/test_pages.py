# =============================================================================
# test_pages.py = 画面とエラーページの基本の受け答えを確かめる
# =============================================================================

from tests.base import AppTestCase


class TestPages(AppTestCase):
    def test_health(self):
        res = self.client.get("/health")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"status": "ok"})

    def test_pages_render(self):
        # ★型紙の書き間違いはここで見つかる(起動はしても、開いた瞬間に500になる)。
        for path in ("/auth/login", "/auth/register"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_not_found_is_html_for_pages(self):
        res = self.client.get("/no-such-page")

        self.assertEqual(res.status_code, 404)
        self.assertIn("Not Found", res.get_data(as_text=True))

    def test_not_found_is_json_for_api(self):
        # ★JavaScript向けのURLにHTMLを返すと、main.js が「JSONとして読めない」と別のエラーになる。
        res = self.client.get("/api/no-such-api")

        self.assertEqual(res.status_code, 404)
        self.assertTrue(res.is_json, res.content_type)
        self.assertIn("error", res.get_json())

    def test_css_url_has_version(self):
        # CSSを直したときに、利用者の画面に古いCSSが残らない仕組み(assets.py)。
        html = self.client.get("/auth/login").get_data(as_text=True)

        self.assertRegex(html, r"/static/css/style\.css\?v=[0-9a-f]{8}")
