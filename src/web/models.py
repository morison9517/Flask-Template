# =============================================================================
# models.py = データの形(DBの表)を決める場所
#
#   1つのクラス = DBの1つの表。1行 = 1件のデータ。
#       class User  →  users 表
#
#   この設計図があるおかげで、SQLを書かずに
#       User.query.all()      → 全件取得
#       db.session.add(user)  → 1件追加
#   と書ける。
# =============================================================================

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from web.extensions import db


class User(UserMixin, db.Model):
    """ユーザー1人分。

    UserMixin は Flask-Login が「ログイン中か」を判定するために必要な
    お決まりの機能セット。中身は気にしなくてよい。
    """

    __tablename__ = "users"

    # primary_key = この番号で1行を必ず特定できる印。自動で1,2,3…と振られる。
    id = db.Column(db.Integer, primary_key=True)

    # MySQLでは文字の最大長を決める必要があるので String(80) と書く。
    # index=True = この項目で検索が多いので目次を作る。
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)

    email = db.Column(db.String(255), unique=True, nullable=True, index=True)

    # ★パスワードそのものは保存しない。元に戻せない形(ハッシュ)にして保存する。
    #   DBが盗まれてもパスワードは復元できない。変換後は長くなるので255文字。
    password_hash = db.Column(db.String(255), nullable=False)

    # server_default=db.func.now() = 保存時にDB側が現在時刻を入れてくれる。
    # アプリ側で入れ忘れる事故がなくなる。
    created_at = db.Column(db.DateTime, server_default=db.func.now(), nullable=False)

    def set_password(self, password: str) -> None:
        """生のパスワードを、戻せない形に変換して保存する。"""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        """入力されたパスワードが正しいか確かめる。"""
        return check_password_hash(self.password_hash, password)

    # ★ログイン中のブラウザに預ける「控えの番号」。DBの列ではない。
    #   Flask-Login はこの get_id() の値をブラウザのメモに書く。
    #   普通は id(3番など)を書くが、それだとログアウト後も古いメモで入れてしまう。
    #   仕組みは loginsession.py。
    login_token = None

    def get_id(self) -> str | None:
        return self.login_token

    def to_dict(self) -> dict:
        """JavaScriptに渡せる形(JSONにできる辞書)に変換する。

        ★password_hash は絶対に含めない。画面に秘密が流れ出る。
        """
        return {
            "id": self.id,
            "username": self.username,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self) -> str:
        return f"<User {self.id}: {self.username}>"


# =============================================================================
# LoginAttempt = ログインの失敗を数えておく表
#
#   数え方と締め出しの判断は loginlimit.py。ここは置き場所の形だけ。
#
#   ▼ ★なぜアプリの中の変数ではなくDBに置くのか
#
#     本番では gunicorn が3つのプロセスでアプリを動かす(Dockerfile の
#     --workers 3)。変数に数えるとプロセスごとに別々に数えるので、
#     「5回まで」のつもりが実質15回になる。
#     ★見た目は動いているのに効いていない、という最悪の形になる。
# =============================================================================
class LoginAttempt(db.Model):
    __tablename__ = "login_attempts"

    id = db.Column(db.Integer, primary_key=True)

    # ★「アカウントごと」ではなく「アクセス元ごと」に数える。
    #   アカウントごとだと、他人がわざと5回間違えるだけで本人が締め出される。
    #
    # String(45) … IPv6 のいちばん長い形が45文字。足りないと保存に失敗する。
    ip = db.Column(db.String(45), unique=True, nullable=False)

    # 失敗した回数(照合中の分も含む)。成功しても消えず、15分で記録ごと消える。
    count = db.Column(db.Integer, nullable=False, default=0)

    # 最後に試した時刻。古い記録を捨てる判断に使う。
    last_failure_at = db.Column(db.DateTime, nullable=False)

    # この時刻まで締め出す。
    #
    # ★nullable=True が必要。「失敗を数えている途中」を表すため。
    #   空にできないと未設定を時刻で表すしかなくなり、必ず
    #   「もう過ぎている」と判定されて締め出しが働かない。
    locked_until = db.Column(db.DateTime, nullable=True)

    def __repr__(self) -> str:
        return f"<LoginAttempt {self.ip}: {self.count}回>"


# =============================================================================
# LoginSession = 「今ログインしているブラウザ」の控え
#
#   使い方と理由は loginsession.py。ここは置き場所の形だけ。
#   クロークの番号札と同じで、ブラウザには札(token)を渡し、控えはこちらに残す。
#   ログアウトで控えを捨てると、同じ札を持って来ても通らない。
# =============================================================================
class LoginSession(db.Model):
    __tablename__ = "login_sessions"

    id = db.Column(db.Integer, primary_key=True)

    # ondelete=CASCADE = ユーザーが消えたら控えも一緒に消す。
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # 番号札。推測できない長い乱数(64文字)。
    token = db.Column(db.String(64), unique=True, nullable=False)

    # ログインした時刻。古すぎる控えは使わせない(loginsession.py)。
    created_at = db.Column(db.DateTime, nullable=False)

    user = db.relationship("User")

    def __repr__(self) -> str:
        return f"<LoginSession user={self.user_id}>"


# =============================================================================
# ★ここから書きはじめる
#
#   class Post(db.Model):
#       __tablename__ = "posts"
#
#       id = db.Column(db.Integer, primary_key=True)
#       title = db.Column(db.String(200), nullable=False)
#       created_at = db.Column(db.DateTime, server_default=db.func.now())
#
#       # nullable=True にすると持ち主なしでも保存できる
#       # (ログイン機能をOFFにしても動く)。
#       # ondelete=CASCADE = ユーザーが消えたら投稿も一緒に消す。
#       user_id = db.Column(
#           db.Integer,
#           db.ForeignKey("users.id", ondelete="CASCADE"),
#           nullable=True,
#       )
#
#       # post.user で作者、user.posts で一覧が取れるようになる。
#       user = db.relationship(
#           "User", backref=db.backref("posts", cascade="all, delete")
#       )
# =============================================================================
