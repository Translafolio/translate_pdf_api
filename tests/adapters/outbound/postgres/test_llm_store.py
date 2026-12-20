"""Credentials and settings."""

from dataclasses import replace
from uuid import UUID, uuid7

from translate_pdf_api.adapters.outbound.postgres.llm_store import PostgresLlmStore
from translate_pdf_api.application.ports import LlmStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.llm import (
    CredentialInput,
    EncryptedKey,
    LlmProvider,
    LlmSettings,
    LlmStepSettings,
    StoredCredential,
)

from ....support.database import DatabaseTestCase, fake_database
from ....support.models import ModelTestCase

_KEY = EncryptedKey(b"c" * 20, b"n" * 12, "1234")
_URL = "https://llm.example.com"
_VALUE = CredentialInput("main", LlmProvider.OPENAI, _URL, True, "key")


class LlmStoreTestCase(DatabaseTestCase):
    """A user with a store."""

    def setUp(self) -> None:
        """Create both."""
        super().setUp()
        self.user_id = self.new_user().id
        self.store = PostgresLlmStore(self.database)

    def assert_code(self, code: ProblemCode, caught: ApplicationError) -> None:
        """Check the code of a refusal."""
        self.assertEqual(caught.code, code)


class CredentialTest(LlmStoreTestCase):
    """Creating, replacing and deleting."""

    def test_create_and_read(self) -> None:
        """The key is only returned encrypted."""
        credential_id = uuid7()

        created = self.store.create_credential(
            self.user_id, credential_id, _VALUE, _KEY
        )

        self.assertEqual(
            (created.id, created.name, created.provider, created.base_url),
            (credential_id, "main", LlmProvider.OPENAI, _URL),
        )
        self.assertEqual((created.verify_tls, created.api_key_last_four), (True, "1234"))
        self.assertEqual(
            self.store.get_credential(self.user_id, credential_id), created
        )
        self.assertEqual(
            self.store.load_credentials(self.user_id, [credential_id, uuid7()]),
            {credential_id: StoredCredential(created, _KEY)},
        )

    def test_without_a_key(self) -> None:
        """No key is stored."""
        created = self.new_credential(self.user_id)

        stored = self.store.load_credentials(self.user_id, [created.id])

        self.assertIsNone(stored[created.id].key)
        self.assertIsNone(created.api_key_last_four)

    def test_listed_by_name(self) -> None:
        """Only the user's own."""
        second = self.new_credential(self.user_id, "b")
        first = self.new_credential(self.user_id, "a")
        self.new_credential(self.new_user().id, "c")

        self.assertEqual(self.store.list_credentials(self.user_id), [first, second])

    def test_others_are_not_found(self) -> None:
        """As if they did not exist."""
        theirs = self.new_credential(self.new_user().id)

        for call in (self.store.get_credential, self.store.delete_credential):
            with self.subTest(call=call.__name__):
                with self.assertRaises(ApplicationError) as caught:
                    call(self.user_id, theirs.id)
                self.assert_code(ProblemCode.NOT_FOUND, caught.exception)
        self.assertIsNone(
            self.store.replace_credential(self.user_id, theirs, _VALUE, _KEY)
        )

    def test_names_are_unique(self) -> None:
        """For each user."""
        self.new_credential(self.user_id)
        other = self.new_credential(self.user_id, "other")

        with self.assertRaises(ApplicationError) as created:
            self.new_credential(self.user_id)
        with self.assertRaises(ApplicationError) as renamed:
            self.store.replace_credential(
                self.user_id, other, replace(_VALUE, name="main"), _KEY
            )

        self.assert_code(ProblemCode.CREDENTIAL_NAME_TAKEN, created.exception)
        self.assert_code(ProblemCode.CREDENTIAL_NAME_TAKEN, renamed.exception)

    def test_replace_keeps_the_key(self) -> None:
        """When the endpoint is the one that was seen."""
        previous = self.store.create_credential(self.user_id, uuid7(), _VALUE, _KEY)

        renamed = self.store.replace_credential(
            self.user_id, previous, replace(_VALUE, name="new"), None
        )

        if renamed is None:
            self.fail("Not replaced")
        self.assertEqual((renamed.name, renamed.api_key_last_four), ("new", "1234"))
        self.assertGreater(renamed.updated_at, previous.updated_at)

    def test_replace_after_the_endpoint_changed(self) -> None:
        """A kept key never moves; a new one may."""
        previous = self.store.create_credential(self.user_id, uuid7(), _VALUE, _KEY)
        for stale in (
            replace(previous, provider=LlmProvider.ANTHROPIC),
            replace(previous, base_url=None),
            replace(previous, verify_tls=False),
        ):
            with self.subTest(stale=stale):
                self.assertIsNone(
                    self.store.replace_credential(self.user_id, stale, _VALUE, None)
                )
        self.assertIsNotNone(
            self.store.replace_credential(
                self.user_id, replace(previous, base_url=None), _VALUE, _KEY
            )
        )

    def test_delete(self) -> None:
        """Unless the settings use it."""
        used, unused = self.new_credential(self.user_id, "a"), self.new_credential(
            self.user_id, "b"
        )
        self.store.replace_settings(
            self.user_id, LlmSettings(LlmStepSettings(used.id, "m"))
        )

        self.store.delete_credential(self.user_id, unused.id)
        with self.assertRaises(ApplicationError) as caught:
            self.store.delete_credential(self.user_id, used.id)

        self.assert_code(ProblemCode.CREDENTIAL_IN_USE, caught.exception)
        self.assertEqual(self.store.list_credentials(self.user_id), [used])


class SettingsTest(LlmStoreTestCase):
    """The model of each step."""

    def test_round_trip_and_replace(self) -> None:
        """Old steps go away."""
        first, second = self.new_credential(self.user_id, "a"), self.new_credential(
            self.user_id, "b"
        )
        full = LlmSettings(
            LlmStepSettings(first.id, "m", 100, 50),
            ocr=LlmStepSettings(second.id, "o"),
        )
        self.assertIsNone(self.store.get_settings(self.user_id))

        self.store.replace_settings(self.user_id, full)
        self.assertEqual(self.store.get_settings(self.user_id), full)

        short = LlmSettings(LlmStepSettings(second.id, "n"))
        self.store.replace_settings(self.user_id, short)
        self.assertEqual(self.store.get_settings(self.user_id), short)

    def test_credential_of_someone_else(self) -> None:
        """The database refuses it, and keeps what was there."""
        own = LlmSettings(
            LlmStepSettings(self.new_credential(self.user_id).id, "m")
        )
        self.store.replace_settings(self.user_id, own)
        theirs = self.new_credential(self.new_user().id)

        with self.assertRaises(ApplicationError) as caught:
            self.store.replace_settings(
                self.user_id, LlmSettings(LlmStepSettings(theirs.id, "m"))
            )

        self.assert_code(ProblemCode.UNKNOWN_CREDENTIAL, caught.exception)
        self.assertEqual(self.store.get_settings(self.user_id), own)


class OtherUsersSettingsTest(LlmStoreTestCase):
    """Each user has their own settings."""

    def setUp(self) -> None:
        """A second user who saved theirs."""
        super().setUp()
        self.other_id = self.new_user().id
        self.theirs = self._settings(self.other_id)
        self.store.replace_settings(self.other_id, self.theirs)

    def _settings(self, user_id: UUID) -> LlmSettings:
        credential = self.new_credential(user_id)
        return LlmSettings(LlmStepSettings(credential.id, "m"))

    def test_not_read(self) -> None:
        """A user without settings has none."""
        self.assertIsNone(self.store.get_settings(self.user_id))

    def test_not_replaced(self) -> None:
        """Saving yours keeps theirs."""
        self.store.replace_settings(self.user_id, self._settings(self.user_id))

        self.assertEqual(self.store.get_settings(self.other_id), self.theirs)


class ImpossibleAnswerTest(ModelTestCase):
    """Answers that a working database never gives."""

    def test_no_new_credential(self) -> None:
        """A credential that can't be returned is an error."""
        store = PostgresLlmStore(fake_database(None))

        with self.assertRaises(RuntimeError):
            store.create_credential(uuid7(), uuid7(), _VALUE, None)

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(PostgresLlmStore, LlmStore)
