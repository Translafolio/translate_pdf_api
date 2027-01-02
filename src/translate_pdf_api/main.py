"""Entry points of the API and the worker. Everything is put together here."""

import asyncio
import logging
import os
import signal
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import uvicorn
from fastapi import FastAPI

from .adapters.inbound.http.app import create_app
from .adapters.inbound.http.services import Services, SessionCookie
from .adapters.inbound.http.spool import Spool
from .adapters.inbound.worker.run_worker import RunWorker
from .adapters.outbound.crypto.key_cipher import AesKeyCipher
from .adapters.outbound.crypto.passwords import Argon2PasswordHasher
from .adapters.outbound.disk.temporary_files import own_temporary_directory
from .adapters.outbound.mail.reset_mail_sender import SmtpResetMailSender
from .adapters.outbound.network.endpoint_policy import PublicEndpointPolicy
from .adapters.outbound.postgres.database import Database
from .adapters.outbound.postgres.edit_store import PostgresEditStore
from .adapters.outbound.postgres.execution_store import PostgresExecutionStore
from .adapters.outbound.postgres.extraction_store import PostgresTextExtractionStore
from .adapters.outbound.postgres.file_store import PostgresFileStore
from .adapters.outbound.postgres.folder_store import PostgresFolderStore
from .adapters.outbound.postgres.llm_store import PostgresLlmStore
from .adapters.outbound.postgres.outbox import PostgresOutbox
from .adapters.outbound.postgres.password_reset_store import PostgresPasswordResetStore
from .adapters.outbound.postgres.run_store import PostgresRunStore
from .adapters.outbound.postgres.token_usage_store import PostgresTokenUsageStore
from .adapters.outbound.postgres.user_store import PostgresUserStore
from .adapters.outbound.rabbitmq.broker import Broker
from .adapters.outbound.rabbitmq.event_feed import RabbitEventFeed
from .adapters.outbound.rabbitmq.job_queue import RabbitJobQueue
from .adapters.outbound.rabbitmq.messenger import RabbitMessenger
from .adapters.outbound.translate_pdf.pdf_inspector import ProcessPdfInspector
from .adapters.outbound.translate_pdf.pdf_tools import ProcessPdfTools
from .adapters.outbound.translate_pdf.sandbox import landlock_version
from .adapters.outbound.translate_pdf.translator import ProcessTranslator
from .application.accounts import Accounts
from .application.cache_cleanup import CacheCleanup
from .application.editing import TextEditing
from .application.execution import RunExecutor
from .application.files import Files
from .application.folders import Folders
from .application.languages import Languages
from .application.live import LiveRuns
from .application.llm import LlmConfiguration
from .application.password_recovery import PasswordRecovery
from .application.recovery import RunRecovery
from .application.runs import Runs
from .application.text_extractions import TextExtractions
from .application.token_usage import TokenUsageReport
from .application.tools import Tools
from .config import Config, ConfigurationError, load_config
from .domain.file import StorageQuota
from .logs import configure_logging

_MAX_UPLOAD_CHECKS = 2
_MAX_RESULTS_IN_MEMORY = 2
_MAX_FILES_ON_DISK = 32
_MAX_FILES_ON_DISK_PER_USER = 4
_SHUTDOWN_SECONDS = 5

logger = logging.getLogger(__name__)


def main() -> None:
    """Start the API."""
    config = _start()
    uvicorn.run(
        create_app(lambda app: _serve(app, config)),
        host=config.server_host,
        port=config.server_port,
        log_config=None,
        server_header=False,
        # Open event streams would otherwise keep the server from stopping.
        timeout_graceful_shutdown=_SHUTDOWN_SECONDS,
    )


def run_worker() -> None:
    """Start a worker, which executes one run at a time."""
    config = _start()
    with own_temporary_directory():
        asyncio.run(_work(config))


def _start() -> Config:
    configure_logging()
    try:
        config = load_config()
    except ConfigurationError as error:
        sys.exit(f"Configuration error: {error}")
    if not landlock_version():
        logger.warning("PDF processes are not isolated: the kernel has no Landlock")
    return config


@asynccontextmanager
async def _serve(app: FastAPI, config: Config) -> AsyncIterator[None]:
    # LiteLLM would download its price list while the SDK is loaded. The API itself
    # makes no LLM requests, and only it loads the SDK into its own process.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from .adapters.outbound.translate_pdf.library import SdkLibrary, delete_user_cache
    from .adapters.outbound.translate_pdf.model_catalog import SdkModelCatalog

    database = _database(config)
    broker = _broker(config)
    messenger = RabbitMessenger(broker, PostgresOutbox(database))
    feed = RabbitEventFeed(broker)
    library = SdkLibrary(database)
    files = PostgresFileStore(database)
    runs = PostgresRunStore(database)
    extractions = PostgresTextExtractionStore(database)
    edits = PostgresEditStore(database)
    accounts = Accounts(
        PostgresUserStore(database, delete_user_cache),
        Argon2PasswordHasher(),
        _now,
        signup_enabled=config.signup_enabled,
    )
    password_recovery = (
        PasswordRecovery(
            PostgresPasswordResetStore(database),
            Argon2PasswordHasher(),
            SmtpResetMailSender(
                config.smtp_host,
                config.smtp_port,
                config.smtp_user,
                config.smtp_password,
                config.smtp_from,
            ),
            _now,
            config.web_origin,
        )
        if config.smtp_host is not None
        and config.smtp_user is not None
        and config.smtp_password is not None
        and config.smtp_from is not None
        and config.web_origin is not None
        else None
    )
    llm = LlmConfiguration(
        PostgresLlmStore(database),
        AesKeyCipher(config.credentials_key),
        PublicEndpointPolicy(allow_private=config.allow_private_llm_hosts),
        SdkModelCatalog(),
    )
    languages = Languages(library)
    quota = StorageQuota(config.max_user_storage_bytes)
    app.state.services = Services(
        accounts=accounts,
        password_recovery=password_recovery,
        llm=llm,
        files=Files(
            files,
            ProcessPdfInspector(config.tool_environment),
            quota,
        ),
        folders=Folders(PostgresFolderStore(database)),
        runs=Runs(runs, files, library, llm, languages, messenger),
        token_usage=TokenUsageReport(PostgresTokenUsageStore(database)),
        editing=TextEditing(
            runs,
            edits,
            library,
            messenger,
            quota,
        ),
        text_extractions=TextExtractions(
            extractions, files, llm, languages, messenger, quota
        ),
        live=LiveRuns(runs, extractions, accounts, feed),
        languages=languages,
        tools=Tools(files, ProcessPdfTools(config.tool_environment)),
        is_healthy=database.is_available,
        max_upload_bytes=config.max_upload_bytes,
        upload_slots=asyncio.Semaphore(_MAX_UPLOAD_CHECKS),
        result_slots=asyncio.Semaphore(_MAX_RESULTS_IN_MEMORY),
        spool=Spool(_MAX_FILES_ON_DISK, _MAX_FILES_ON_DISK_PER_USER),
        session_cookie=SessionCookie(secure=config.secure_cookies),
    )
    # The API does this, as it also runs when there is no worker.
    recovery = RunRecovery(PostgresExecutionStore(database), messenger)
    tasks = (
        asyncio.create_task(messenger.run()),
        asyncio.create_task(feed.run()),
        asyncio.create_task(recovery.run()),
        # Here as well, since only this process loads the SDK.
        asyncio.create_task(CacheCleanup(library, edits).run()),
    )
    try:
        with own_temporary_directory():
            yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.wait(tasks)
        database.close()


async def _work(config: Config) -> None:
    database = _database(config)
    broker = _broker(config)
    messenger = RabbitMessenger(broker, PostgresOutbox(database))
    executor = RunExecutor(
        PostgresExecutionStore(database),
        PostgresFileStore(database),
        PostgresLlmStore(database),
        AesKeyCipher(config.credentials_key),
        PublicEndpointPolicy(allow_private=config.allow_private_llm_hosts),
        ProcessTranslator(
            {
                "host": config.db_host,
                "port": config.db_port,
                "database": config.db_name,
                "user": config.sdk_db_user,
                "password": config.sdk_db_password,
            },
            config.tool_environment,
            allow_private_hosts=config.allow_private_llm_hosts,
        ),
        messenger,
    )
    tasks = (
        asyncio.create_task(messenger.run()),
        asyncio.create_task(RunWorker(RabbitJobQueue(broker), executor).run()),
    )
    loop = asyncio.get_running_loop()
    for number in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(number, _cancel_all, tasks)
    # Both run until they are cancelled, so one that ends has crashed.
    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    _cancel_all(tasks)
    await asyncio.wait(tasks)
    # A cancelled task can leave a thread behind that still uses the database.
    await loop.shutdown_default_executor()
    database.close()
    for task in done:
        if not task.cancelled():
            task.result()


def _cancel_all(tasks: tuple[asyncio.Task[None], ...]) -> None:
    for task in tasks:
        # A second cancellation would interrupt a worker that gives back its run.
        if not task.cancelling():
            task.cancel()


def _database(config: Config) -> Database:
    return Database(
        host=config.db_host,
        port=config.db_port,
        name=config.db_name,
        user=config.db_user,
        password=config.db_password,
    )


def _broker(config: Config) -> Broker:
    return Broker(
        host=config.broker_host,
        port=config.broker_port,
        user=config.broker_user,
        password=config.broker_password,
    )


def _now() -> datetime:
    return datetime.now(UTC)
