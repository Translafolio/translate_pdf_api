"""Settings from the environment."""

import base64
import secrets
from collections.abc import Mapping

from translate_pdf_api.config import Config, ConfigurationError, load_config

from .support.models import ModelTestCase

_KEY = b"k" * 32
_APP_SECRET, _SDK_SECRET, _BROKER_SECRET = (secrets.token_hex(16) for _ in range(3))
_MAIL_SECRET = secrets.token_hex(16)
ENVIRONMENT = {
    "POSTGRES_DB": "db",
    "APP_USER": "app",
    "APP_PASSWORD": _APP_SECRET,
    "SDK_USER": "sdk",
    "SDK_PASSWORD": _SDK_SECRET,
    "RABBITMQ_USER": "broker",
    "RABBITMQ_PASSWORD": _BROKER_SECRET,
    "CREDENTIALS_KEY": base64.b64encode(_KEY).decode(),
    "SMTP_HOST": "smtp.example.test",
    "SMTP_USER": "mailer",
    "SMTP_PASSWORD": _MAIL_SECRET,
    "SMTP_FROM": "noreply@example.test",
    "WEB_ORIGIN": "https://example.test",
}
_MIB = 1024 * 1024


def _load(**changes: str) -> Config:
    return load_config(ENVIRONMENT | changes)


class ConfigModelTest(ModelTestCase):
    """The shape of the settings."""

    def test_fields(self) -> None:
        """Every setting of the server."""
        self.assert_dataclass(
            Config,
            {
                "server_host": str,
                "server_port": int,
                "db_host": str,
                "db_port": int,
                "db_name": str,
                "db_user": str,
                "db_password": str,
                "sdk_db_user": str,
                "sdk_db_password": str,
                "broker_host": str,
                "broker_port": int,
                "broker_user": str,
                "broker_password": str,
                "credentials_key": bytes,
                "signup_enabled": bool,
                "allow_private_llm_hosts": bool,
                "max_upload_bytes": int,
                "max_user_storage_bytes": int,
                "secure_cookies": bool,
                "tool_environment": Mapping[str, str],
                "smtp_host": str | None,
                "smtp_port": int,
                "smtp_user": str | None,
                "smtp_password": str | None,
                "smtp_from": str | None,
                "web_origin": str | None,
            },
        )

    def test_secrets_are_hidden(self) -> None:
        """No password or key in the representation."""
        text = repr(_load())

        for secret in (_APP_SECRET, _SDK_SECRET, _BROKER_SECRET, _MAIL_SECRET, "kkkk"):
            self.assertNotIn(secret, text)

    def test_mail_can_be_unconfigured(self) -> None:
        """Existing deployments continue to boot without SMTP settings."""
        bare = {name: value for name, value in ENVIRONMENT.items() if not name.startswith("SMTP_") and name != "WEB_ORIGIN"}
        config = load_config(bare)
        self.assertIsNone(config.smtp_host)
        self.assertIsNone(config.web_origin)

    def test_partial_mail_settings_fail(self) -> None:
        """A broken configuration cannot silently discard reset requests."""
        for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "WEB_ORIGIN"):
            with self.subTest(name=name), self.assertRaises(ConfigurationError):
                load_config(ENVIRONMENT | {name: ""})

    def test_mail_address_and_origin_are_trusted(self) -> None:
        for changes in (
            {"SMTP_FROM": "bad\naddress@example.test"},
            {"WEB_ORIGIN": "http://example.test"},
            {"WEB_ORIGIN": "https://example.test/path"},
            {"WEB_ORIGIN": "https://user@example.test"},
            {"WEB_ORIGIN": "https://example.test:invalid"},
            {"WEB_ORIGIN": "https://example.test:0"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ConfigurationError):
                _load(**changes)
        self.assertEqual(_load(WEB_ORIGIN="http://localhost:3000").web_origin, "http://localhost:3000")


class LoadConfigTest(ModelTestCase):
    """Defaults, limits and errors."""

    def test_defaults(self) -> None:
        """Only the required variables."""
        self.assertEqual(
            _load(),
            Config(
                server_host="127.0.0.1",
                server_port=8000,
                db_host="localhost",
                db_port=5432,
                db_name="db",
                db_user="app",
                db_password=_APP_SECRET,
                sdk_db_user="sdk",
                sdk_db_password=_SDK_SECRET,
                broker_host="localhost",
                broker_port=5672,
                broker_user="broker",
                broker_password=_BROKER_SECRET,
                credentials_key=_KEY,
                signup_enabled=True,
                allow_private_llm_hosts=False,
                max_upload_bytes=50 * _MIB,
                max_user_storage_bytes=1024 * _MIB,
                secure_cookies=True,
                tool_environment={},
                smtp_host="smtp.example.test",
                smtp_port=465,
                smtp_user="mailer",
                smtp_password=_MAIL_SECRET,
                smtp_from="noreply@example.test",
                web_origin="https://example.test",
            ),
        )

    def test_given_values(self) -> None:
        """Every variable, trimmed."""
        config = _load(
            SERVER_HOST="api.internal",
            SERVER_PORT=" 65535 ",
            DB_HOST="db",
            DB_PORT="1",
            RABBITMQ_HOST="mq",
            RABBITMQ_PORT="2",
            SIGNUP_ENABLED="FALSE",
            ALLOW_PRIVATE_LLM_HOSTS=" True ",
            MAX_UPLOAD_MIB="200",
            MAX_USER_STORAGE_MIB="1048576",
            PATH="/bin",
            TESSDATA_PREFIX="/tess",
            SSL_CERT_FILE="/cert",
            HOME="/home",
        )

        self.assertEqual(
            (config.server_host, config.server_port, config.db_host, config.db_port),
            ("api.internal", 65535, "db", 1),
        )
        self.assertEqual((config.broker_host, config.broker_port), ("mq", 2))
        self.assertEqual(
            (config.signup_enabled, config.allow_private_llm_hosts), (False, True)
        )
        self.assertEqual(
            (config.max_upload_bytes, config.max_user_storage_bytes),
            (200 * _MIB, 1024 * 1024 * _MIB),
        )
        self.assertEqual(
            config.tool_environment,
            {"PATH": "/bin", "TESSDATA_PREFIX": "/tess", "SSL_CERT_FILE": "/cert"},
        )

    def test_required(self) -> None:
        """Each missing or blank one is named."""
        for name in ENVIRONMENT.keys() - {"SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "WEB_ORIGIN"}:
            for value in (None, "  "):
                with self.subTest(name=name, value=value):
                    environment = dict(ENVIRONMENT)
                    del environment[name]
                    if value is not None:
                        environment[name] = value
                    with self.assertRaises(ConfigurationError) as caught:
                        load_config(environment)
                    self.assertEqual(str(caught.exception), f"{name} is required")

    def test_numbers(self) -> None:
        """Whole numbers within their range."""
        maximums = {
            "SERVER_PORT": 65535,
            "DB_PORT": 65535,
            "RABBITMQ_PORT": 65535,
            "MAX_UPLOAD_MIB": 200,
            "MAX_USER_STORAGE_MIB": 1024 * 1024,
        }
        for name, maximum in maximums.items():
            for value in ("0", str(maximum + 1), "-1", "1.5", "²", "a"):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ConfigurationError) as caught:
                        _load(**{name: value})
                    self.assertEqual(
                        str(caught.exception),
                        f"{name} must be a number from 1 to {maximum}",
                    )

    def test_booleans(self) -> None:
        """Only true and false."""
        for name in ("SIGNUP_ENABLED", "ALLOW_PRIVATE_LLM_HOSTS"):
            with self.subTest(name=name), self.assertRaises(ConfigurationError):
                _load(**{name: "yes"})

    def test_key(self) -> None:
        """32 bytes of base64, never shown."""
        for value in ("not base64!", base64.b64encode(b"short-secret").decode()):
            with self.subTest(value=value):
                with self.assertRaises(ConfigurationError) as caught:
                    _load(CREDENTIALS_KEY=value)
                self.assertNotIn(value, str(caught.exception))
