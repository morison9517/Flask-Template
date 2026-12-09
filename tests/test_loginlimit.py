# =============================================================================
# test_loginlimit.py = ログインの締め出し(loginlimit.py)を確かめる
#
#   ★DBを使う。箱の外で動かすと、このファイルのテストは飛ばされる。
# =============================================================================

import threading
import unittest
from datetime import datetime, timedelta

from tests.base import DBTestCase
from web.extensions import db
from web.loginlimit import (
    ATTEMPT_WINDOW,
    LOCK_DURATION,
    MAX_ATTEMPTS,
    cancel_attempt,
    lock_remaining,
    minutes_to_wait,
    record_failure,
    remaining_attempts,
    start_attempt,
)
from web.models import LoginAttempt


class TestLoginLimit(DBTestCase):
    def fail_login(self, ip):
        """「照合の前に数える → 照合に失敗」の1回分。auth/routes.py の login() と同じ順番。

        ★名前を fail にしないこと。unittest が「失敗」を知らせるのに使う self.fail を
          上書きしてしまい、このクラスのテストが失敗しても黙って通るようになる。
        """
        self.assertIsNone(start_attempt(ip), "締め出し中なので照合まで進めません")
        record_failure(ip)

    def test_locks_on_fifth_failure(self):
        ip = "203.0.113.10"

        for i in range(1, MAX_ATTEMPTS):
            self.fail_login(ip)
            self.assertIsNone(lock_remaining(ip), f"{i}回目でもう締め出されています")
            self.assertEqual(remaining_attempts(ip), MAX_ATTEMPTS - i)

        self.fail_login(ip)

        remaining = lock_remaining(ip)
        self.assertIsNotNone(remaining, f"{MAX_ATTEMPTS}回目で締め出されるはず")
        self.assertLessEqual(remaining, LOCK_DURATION)
        self.assertIsNotNone(start_attempt(ip), "締め出し中なのに、照合に進めてしまいます")

    def test_is_per_ip(self):
        for _ in range(MAX_ATTEMPTS):
            self.fail_login("203.0.113.1")

        self.assertIsNone(lock_remaining("203.0.113.2"), "別のIPまで締め出されています")

    def test_success_does_not_clear_failures(self):
        # ★成功で失敗の回数を消すと、「他人のパスワードを4回試す → 自分のアカウントで
        #   1回成功」を繰り返すだけで、何回でも試せてしまう。
        ip = "203.0.113.20"
        for _ in range(MAX_ATTEMPTS - 1):
            self.fail_login(ip)

        self.assertIsNone(start_attempt(ip))
        cancel_attempt(ip)  # 自分のアカウントで成功(数えた1回分だけが返される)

        self.fail_login(ip)

        self.assertIsNotNone(lock_remaining(ip), "途中で1回成功しただけで、回数が消えています")

    def test_concurrent_attempts_cannot_exceed_limit(self):
        # ★照合の後で数えると、同時にまとめて送られた分が全部「まだ0回」と判定されて通る。
        ip = "203.0.113.30"
        allowed = []

        def attempt():
            # 本番の gunicorn と同じく、1つずつが別々にDBへ繋ぐ。
            with self.app.app_context():
                if start_attempt(ip) is None:
                    allowed.append(1)
                db.session.remove()

        threads = [threading.Thread(target=attempt) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # ★「ちょうど5回」ではなく「5回を超えない」を確かめる。数えた直後に他の分が割り込むと、
        #   5回目以内の分まで締め出されることがある(通す回数が減る向きなので安全側)。
        self.assertLessEqual(
            len(allowed), MAX_ATTEMPTS, "同時に送ると上限を超えて照合まで進みました"
        )
        self.assertIsNotNone(lock_remaining(ip))

    def test_expired_lock_is_cleared(self):
        ip = "203.0.113.40"
        db.session.add(
            LoginAttempt(
                ip=ip,
                count=MAX_ATTEMPTS,
                last_failure_at=datetime.now() - timedelta(hours=1),
                locked_until=datetime.now() - timedelta(seconds=1),
            )
        )
        db.session.commit()

        self.assertIsNone(lock_remaining(ip), "期限の切れた締め出しが残っています")
        self.assertEqual(remaining_attempts(ip), MAX_ATTEMPTS, "明けたら数え直しのはず")

    def test_sweep_drops_old_but_keeps_locked(self):
        # ★掃除しないと、IPを変えながら試された分だけ表が大きくなり続ける。
        old = datetime.now() - 2 * ATTEMPT_WINDOW
        db.session.add(LoginAttempt(ip="old", count=1, last_failure_at=old))
        db.session.add(
            LoginAttempt(
                ip="locked",
                count=MAX_ATTEMPTS,
                last_failure_at=old,
                locked_until=datetime.now() + timedelta(minutes=1),
            )
        )
        db.session.commit()

        self.fail_login("new")  # 失敗を記録するときに掃除が走る

        self.assertIsNone(LoginAttempt.query.filter_by(ip="old").first(), "古い記録が残っています")
        self.assertIsNotNone(lock_remaining("locked"), "締め出し中の記録まで消えています")


class TestMinutesToWait(unittest.TestCase):
    def test_rounds_up_and_never_zero(self):
        # ★切り捨てると残り30秒で「あと約0分」と出て、壊れているように見える。
        cases = {
            timedelta(0): 1,
            timedelta(seconds=30): 1,
            timedelta(minutes=1): 1,
            timedelta(minutes=1, seconds=1): 2,
            timedelta(minutes=14, seconds=59): 15,
        }
        for remaining, want in cases.items():
            with self.subTest(remaining=remaining):
                self.assertEqual(minutes_to_wait(remaining), want)
