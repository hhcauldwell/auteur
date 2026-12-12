import base64

import pytest
from starlette.testclient import TestClient

from auteur.config import SHARED_ENV_VARS, Config, ConfigError
from auteur.emailer import MailerError, OutboxMailer, ResendMailer, build_message, default_mailer
from auteur.store import Store
from auteur.web import create_app
from helpers import movie

NOW = 1_800_000_000


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(
        catalogs=("netflix",),
        db_path=tmp_path / "db.json",
        public_url="https://auteur.example.com",
        feedback_secret="s3cret",
        email_from="otteur <picks@otteur.example>",
        email_to="me@example.com",
        outbox_dir=tmp_path / "outbox",
    )


def message(config, follow_ups=()):
    leaving = movie("1", "Tom & <Jerry>", runtime=117, imageSet={"verticalPoster": {"w240": "https://img/1.jpg"}})
    leaving["streamingOptions"]["us"][0]["expiresOn"] = NOW + 5 * 86400
    run = {"runId": "run1", "recommendations": [{"movieId": "1", "reason": "Fun & games."},
                                                {"movieId": "2", "reason": "Quiet."}],
           "followUps": list(follow_ups)}
    movies = {"1": leaving, "2": movie("2", "Beta"), "3": movie("3", "Gamma")}
    return build_message(config, run, movies, now=NOW)


def test_poster_card_email(config):
    msg = message(config)
    html = msg.get_body(("html",)).get_content()
    text = msg.get_body(("plain",)).get_content()
    assert "Two movies chosen for you" in html
    assert "Tom &amp; &lt;Jerry&gt;" in html and "Fun &amp; games." in html  # escaped
    assert "Drama · 1h 57m · Rated 70" in html
    assert "Leaving Netflix" in html and html.count("Leaving") == 1  # only the expiring one
    assert 'src="https://img/1.jpg"' in html
    assert "▶ Watch on Netflix" in html and "https://netflix.example/1" in html
    assert html.count("/feedback/run1/") == 2 * 5
    assert "Nothing to follow up on yet" in html and "Nothing to follow up on yet" in text
    # Logo and icon travel inside the email.
    assert 'src="cid:otteur-header"' in html and 'src="cid:otteur-icon"' in html
    assert {p["Content-ID"] for p in msg.walk() if p["Content-ID"]} == {"<otteur-header>", "<otteur-icon>"}


def test_follow_ups_listed(config):
    html = message(config, follow_ups=["3"]).get_body(("html",)).get_content()
    assert "Gamma" in html and "Lost interest" in html
    assert html.count("/feedback/run1/3?") == 5


def test_outbox_preview_uses_local_images(config):
    path = OutboxMailer(config.outbox_dir).send(message(config))
    html = open(path).read()
    assert "cid:" not in html and 'src="otteur-header.png"' in html
    assert (config.outbox_dir / "otteur-header.png").exists()
    assert (config.outbox_dir / "run1.eml").exists()


class FakePost:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.calls = status, body or {"id": "abc"}, []

    def post(self, url, json, headers, timeout):
        self.calls.append((url, json, headers))
        body, status = self.body, self.status

        class R:
            status_code = status
            text = str(body)

            def json(self):
                return body

        return R()


def test_resend_mailer_sends_html_text_and_inline_images(config):
    session = FakePost()
    where = ResendMailer("re_key", config.outbox_dir, session=session).send(message(config))
    assert where == "me@example.com via Resend (id abc)"
    url, payload, headers = session.calls[0]
    assert url == "https://api.resend.com/emails"
    assert headers["Authorization"] == "Bearer re_key" and headers["Idempotency-Key"] == "auteur-run1"
    assert payload["from"] == "otteur <picks@otteur.example>" and payload["to"] == ["me@example.com"]
    assert "cid:otteur-header" in payload["html"] and "YOUR OTTEUR PICKS" in payload["text"]
    images = {a["content_id"]: base64.b64decode(a["content"]) for a in payload["attachments"]}
    assert set(images) == {"otteur-header", "otteur-icon"} and images["otteur-icon"].startswith(b"\x89PNG")
    assert (config.outbox_dir / "run1.html").exists()  # a copy is kept


def test_resend_errors_are_reported(config):
    session = FakePost(status=403, body={"message": "The otteur.example domain is not verified."})
    with pytest.raises(MailerError, match="403.*not verified"):
        ResendMailer("re_key", session=session).send(message(config))


def test_default_mailer(config):
    assert isinstance(default_mailer(config), OutboxMailer)
    resend = Config(**{**config.__dict__, "resend_api_key": "re_key"})
    assert isinstance(default_mailer(resend), ResendMailer)
    with pytest.raises(ConfigError, match="AUTEUR_EMAIL_TO"):
        default_mailer(Config(**{**resend.__dict__, "email_to": ""}))
    assert "RESEND_API_KEY" not in SHARED_ENV_VARS


def test_web_app_serves_static_files(config):
    web = TestClient(create_app(Store(config.db_path), config))
    assert web.get("/static/otteur-icon-64.png").content.startswith(b"\x89PNG")


def test_web_app_home_page(config):
    web = TestClient(create_app(Store(config.db_path), config))
    page = web.get("/")
    assert page.status_code == 200 and "/static/otteur-header.png" in page.text
    assert web.get("/health").text == "ok"


def test_feedback_is_a_button_grid(config):
    html = message(config, follow_ups=["3"]).get_body(("html",)).get_content()
    for caption in ("Haven&#x27;t seen it", "Already seen it", "Watched it", "Not watched yet"):
        assert caption in html
    # One filled (main) button per pick ("Sounds good") and per follow-up ("Loved").
    assert html.count("background:#1E3548;color:#ffffff;text-align:center") == 2 + 1
    # Cells: 2 picks x (2 + 3 buttons), plus the follow-up's 3 + 2.
    assert html.count('width="50%"') == 2 * 2 + 2 and html.count('width="33%"') == 2 * 3 + 3
