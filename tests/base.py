# =============================================================================
# base.py = テストの土台(使い捨てのDBと、偽のブラウザ)
#
#   開発用のDB(hack_app)でテストすると、自分で入れたデータが消えたり、
#   残っているデータのせいで結果が変わったりする。そこで「hack_app_test」という
#   別のDBを作り、テストのたびに中身を空にしてから使う。
#
#   ▼ 使い方(test_auth.py が見本)
#       class TestXxx(AppTestCase):
#           def test_yyy(self):
#               res = self.client.get("/health")   # self.client = 偽のブラウザ
# =============================================================================

import re
import unittest

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from web.app import create_app
from web.config import Config
from web.extensions import db

_BASE_URL = make_url(Config.SQLALCHEMY_DATABASE_URI)
TEST_DB_NAME = f"{_BASE_URL.database}_test"


class TestConfig(Config):
    """テスト用の設定。本番と同じく DEBUG=False で動かす(デモのページは付かない)。"""

    TESTING = True
    DEBUG = False
    SECRET_KEY = "test-secret-key-for-unit-tests-only"
    SQLALCHEMY_DATABASE_URI = _BASE_URL.set(database=TEST_DB_NAME).render_as_string(
        hide_password=False
    )


# 繋がらなかったときの理由。2回目からは繋ぎに行かずにすぐ飛ばす(1回ごとに待たされないため)。
_skip_reason: str | None = None
_prepared = False

# MySQL の「繋がらない」系の番号。これ以外(権限が無い等)は設定の問題なので止めて知らせる。
_CANNOT_CONNECT = {2003, 2005}


def prepare_database() -> str | None:
    """テスト用のDBを作る。繋がらなければ、飛ばす理由を返す。"""
    global _skip_reason, _prepared
    if _prepared or _skip_reason:
        return _skip_reason

    engine = create_engine(_BASE_URL, connect_args={"connect_timeout": 3})
    try:
        with engine.connect() as conn:
            conn.execute(
                text(f"CREATE DATABASE IF NOT EXISTS `{TEST_DB_NAME}` CHARACTER SET utf8mb4")
            )
    except OperationalError as exc:
        if exc.orig.args[0] in _CANNOT_CONNECT:
            _skip_reason = (
                f"DBに繋がらないので、DBを使うテストを飛ばします({exc.orig.args[1]})。"
                "DBも含めて試すときは: docker compose exec web python -m unittest"
            )
            return _skip_reason
        raise RuntimeError(
            f"テスト用のDB {TEST_DB_NAME} を作れません: {exc.orig}\n"
            "DBを作る許可が無いときは、次の1行を1回だけ打ってください(データは消えません):\n"
            "    docker compose exec db sh docker-entrypoint-initdb.d/01-allow-test-databases.sh"
        ) from exc
    finally:
        engine.dispose()

    _prepared = True
    return None


_CSRF_INPUT = re.compile(r'name="csrf_token" value="([^"]+)"')


class AppTestCase(unittest.TestCase):
    """画面を叩くテストの土台。テストごとに表を空にし、新しい偽のブラウザを用意する。

    DBの中身を見たいときは with self.app.app_context(): の中で User.query などを使う。
    ★app_context を開いたまま画面を叩かないこと。Flaskは開いている文脈を使い回すので、
      「今ログインしている人」の記憶が次の依頼(別のブラウザ)にまで持ち越されてしまう。
    """

    @classmethod
    def setUpClass(cls):
        reason = prepare_database()
        if reason:
            raise unittest.SkipTest(reason)
        cls.app = create_app(TestConfig)

    def setUp(self):
        # app_context = 「今どのアプリの話か」をFlaskに教える。DBを触るのに必要。
        with self.app.app_context():
            db.create_all()
            _empty_all_tables()
        self.client = self.new_client()

    # --- 偽のブラウザの操作 ---------------------------------------------------

    def new_client(self, ip: str = "127.0.0.1"):
        """別のブラウザを1つ用意する。ip = アクセス元のふり。"""
        client = self.app.test_client()
        client.environ_base["REMOTE_ADDR"] = ip
        return client

    def submit(self, page: str, action: str, data: dict, client=None):
        """画面を開いて整理券を受け取り、それを付けてフォームを送る(人が操作するのと同じ順)。"""
        client = client or self.client
        html = client.get(page).get_data(as_text=True)
        found = _CSRF_INPUT.search(html)
        self.assertIsNotNone(found, f"{page} に整理券の入力欄がありません")
        return client.post(action, data={**data, "csrf_token": found.group(1)})

    def register(self, username, password, client=None):
        form = {"username": username, "password": password, "password_confirm": password}
        return self.submit("/auth/register", "/auth/register", form, client)

    def login(self, username, password, client=None):
        form = {"username": username, "password": password}
        return self.submit("/auth/login", "/auth/login", form, client)

    def logout(self, client=None):
        # ログイン中は型紙(base.html)のヘッダーにログアウトのフォームが出る。
        # ★ログイン画面はログイン中だとトップへ返されるので、型紙を使う404の画面から取る。
        res = self.submit("/no-such-page", "/auth/logout", {}, client)
        self.assertEqual(res.status_code, 302, "ログアウトできません")

    def logged_in(self, client=None) -> bool:
        """ログイン中か。ログイン中にログイン画面を開くとトップへ返される仕様を使う。"""
        return (client or self.client).get("/auth/login").status_code == 302


class DBTestCase(AppTestCase):
    """関数を直接呼んでDBを確かめるテストの土台(画面は叩かない)。文脈を開いたままにする。"""

    def setUp(self):
        super().setUp()
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()


def _empty_all_tables():
    """全部の表を空にする。表を名指ししないので、自分で表を増やしてもここは直さなくてよい。"""
    with db.engine.begin() as conn:
        # 紐付いた表(ユーザーとログインの控えなど)を、順番を気にせず消すため。
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in db.metadata.sorted_tables:
            conn.execute(table.delete())
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
