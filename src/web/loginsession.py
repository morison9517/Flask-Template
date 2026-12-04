# =============================================================================
# loginsession.py = ログアウトしたら、古いメモでは入れなくする仕掛け
#
#   ▼ なぜ必要か
#
#     Flask はログイン状態をブラウザのメモ(Cookie)に書いて預ける。
#     メモには割り印があるので書き換えはできないが、丸ごと写すことはできる。
#     「あなたは3番の人」とだけ書いたメモだと、ログアウトしても写しは有効なまま。
#     共用PCや盗まれたメモで、ログアウト後もその人として入れてしまう。
#
#   ▼ 仕組み(クロークの番号札と同じ)
#
#     ログインするたびに推測できない番号札(token)を作り、控えをDBに残す。
#     ブラウザのメモには札だけを書く。毎回「控えがあるか」を確かめ、
#     ログアウトでは控えを捨てる。札を写されていても、控えが無いので通らない。
#
#     ★控えはブラウザ1つにつき1枚。スマホでログアウトしても、
#       PCのログインはそのまま続く。
#
#   ▼ 置き場所は models.py の LoginSession(DBの表)
#
#     ★表を追加したので、初回だけ次のコマンドが要る:
#         docker compose exec web flask init-db
#       本番は起動のたびに init-db が走るので、何もしなくてよい。
# =============================================================================

import secrets
from datetime import datetime

from flask import current_app

from web.extensions import db, login_manager
from web.models import LoginSession, User


def start(user: User) -> None:
    """控えを作って、ブラウザに渡す札を user に持たせる。login_user() の直前に呼ぶ。"""
    _sweep_expired()

    # ★secrets を使うこと。random は予測できてしまうので札には使えない。
    token = secrets.token_hex(32)

    # ★秒未満を捨てる。DBの時刻の列は秒までしか持てない。
    db.session.add(
        LoginSession(user_id=user.id, token=token, created_at=datetime.now().replace(microsecond=0))
    )
    db.session.commit()

    user.login_token = token


def end(user: User) -> None:
    """控えを捨てる。logout_user() の直前に呼ぶ。"""
    LoginSession.query.filter_by(token=user.get_id()).delete()
    db.session.commit()


# ページを開くたびに Flask-Login が自動で呼ぶ(自分から呼ぶことはない)。
# ブラウザのメモに書いてある札から、持ち主を探して返す。None なら未ログイン扱い。
@login_manager.user_loader
def load_user(token: str) -> User | None:
    row = LoginSession.query.filter_by(token=token).first()
    if row is None:
        return None

    # ★期限切れの控えは使わせない。ブラウザ側のメモの期限は利用者の手元で
    #   延ばせるので、期限の判断はこちらでもする。
    if row.created_at < datetime.now() - _lifetime():
        db.session.delete(row)
        db.session.commit()
        return None

    row.user.login_token = token
    return row.user


def _lifetime():
    # 「ブラウザを閉じてもログインが続く」期間と同じ長さ(config.py)。
    return current_app.config["REMEMBER_COOKIE_DURATION"]


def _sweep_expired() -> None:
    """期限切れの控えを捨てる。

    ★ログアウトせずに閉じたブラウザの分は残り続けるので、ログインのたびに掃除する。
    """
    LoginSession.query.filter(LoginSession.created_at < datetime.now() - _lifetime()).delete(
        synchronize_session=False
    )
    db.session.commit()
