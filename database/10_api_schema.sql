-- =============================================
-- translate_pdf_api: PostgreSQL schema
--
-- Runs after the SDK's scripts in database/sdk/. Everything the API owns lives
-- in the api schema, so the SDK's tables and grants in public stay untouched.
--
-- The SDK's scripts create the role in their APP_USER. Compose gives them SDK_USER,
-- because that role is for the SDK processes alone: they parse untrusted PDFs, so it
-- can't read anything in the api schema. The API's own role is created here.
-- =============================================

\getenv sdk_user APP_USER
\getenv app_user API_USER
\getenv app_password API_PASSWORD

BEGIN;

CREATE ROLE :"app_user" WITH LOGIN PASSWORD :'app_password';
-- The API reads and extends the SDK's shared tables as well.
GRANT :"sdk_user" TO :"app_user";

CREATE SCHEMA api;

-- =============================================
-- USERS AND SESSIONS
-- =============================================

CREATE TABLE api.users (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    username public.citext NOT NULL,
    -- Not verified yet. Unique, so that later features can rely on it.
    email public.citext NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_user_username UNIQUE (username),
    CONSTRAINT uq_user_email UNIQUE (email),
    CONSTRAINT chk_user_email CHECK (
        char_length(email::text) BETWEEN 5 AND 254
        AND email::text ~ '^[^[:space:]@]+@[^[:space:]@]+[.][^[:space:]@]+$'
    ),
    CONSTRAINT chk_user_username
        CHECK (username::text ~ '^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$')
);

-- The key of a name's failed sign-ins, lowercased as citext compares names.
CREATE FUNCTION api.login_key(username TEXT) RETURNS BYTEA
    LANGUAGE sql STABLE
    RETURN sha256(convert_to(lower(username), 'UTF8'));

-- Failed sign-ins since the last success, and when the next try is allowed. Names
-- without an account are counted too, or only real ones would ever be blocked.
CREATE TABLE api.login_failures (
    -- SHA-256 of the lowercased username, as people sometimes type a password there.
    username_sha256 BYTEA PRIMARY KEY,
    failures INTEGER NOT NULL DEFAULT 0,
    locked_until TIMESTAMPTZ,
    failed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT chk_login_failure_name_len CHECK (octet_length(username_sha256) = 32),
    CONSTRAINT chk_login_failures CHECK (failures >= 0)
);

-- Finds the failures that are old enough to forget.
CREATE INDEX idx_login_failure_age ON api.login_failures (failed_at);

-- The token itself is never stored, only its SHA-256.
CREATE TABLE api.sessions (
    token_sha256 BYTEA PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES api.users (id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL,

    CONSTRAINT chk_session_token_len CHECK (octet_length(token_sha256) = 32),
    CONSTRAINT chk_session_expiry CHECK (expires_at > created_at)
);

CREATE INDEX idx_session_user ON api.sessions (user_id);
-- Expired sessions are deleted in bulk.
CREATE INDEX idx_session_expiry ON api.sessions (expires_at);

-- A reset link is represented only by the SHA-256 of its random token. Only one
-- outstanding link per account is useful; issuing another invalidates the first.
CREATE TABLE api.password_resets (
    user_id UUID PRIMARY KEY REFERENCES api.users (id) ON DELETE CASCADE,
    token_sha256 BYTEA NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT chk_password_reset_token CHECK (octet_length(token_sha256) = 32),
    CONSTRAINT chk_password_reset_expiry CHECK (expires_at > created_at AND expires_at <= created_at + INTERVAL '1 hour')
);

-- Limits also include unknown emails, so the public behavior is identical.
CREATE TABLE api.password_reset_limits (
    key_sha256 BYTEA PRIMARY KEY,
    window_started_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    attempts INTEGER NOT NULL DEFAULT 1,
    CONSTRAINT chk_password_reset_limit_key CHECK (octet_length(key_sha256) = 32),
    CONSTRAINT chk_password_reset_limit_attempts CHECK (attempts BETWEEN 1 AND 11)
);
CREATE INDEX idx_password_reset_limit_age ON api.password_reset_limits (window_started_at);


-- =============================================
-- LLM CREDENTIALS AND SETTINGS
-- =============================================

CREATE TYPE api.llm_provider AS ENUM (
    'openai', -- Also any OpenAI-compatible endpoint, through base_url
    'anthropic',
    'deepseek',
    'openrouter',
    'gemini',
    'mistral',
    'groq',
    'xai',
    'together_ai',
    'fireworks_ai',
    'ollama'
);

CREATE TABLE api.llm_credentials (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    user_id UUID NOT NULL REFERENCES api.users (id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    provider api.llm_provider NOT NULL,
    -- NULL uses the provider's own endpoint.
    base_url VARCHAR(2048),
    verify_tls BOOLEAN NOT NULL DEFAULT TRUE,
    -- AES-256-GCM. NULL for an endpoint that needs no key, such as Ollama.
    api_key_ciphertext BYTEA,
    api_key_nonce BYTEA,
    api_key_last_four VARCHAR(4),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_llm_credential_name UNIQUE (user_id, name),
    -- Lets llm_settings require a credential of the same user.
    CONSTRAINT uq_llm_credential_owner UNIQUE (id, user_id),
    CONSTRAINT chk_llm_credential_name CHECK (btrim(name) <> ''),
    CONSTRAINT chk_llm_credential_tls CHECK (verify_tls OR base_url IS NOT NULL),
    -- Ollama has no endpoint of its own to fall back to.
    CONSTRAINT chk_llm_credential_ollama
        CHECK (provider <> 'ollama' OR base_url IS NOT NULL),
    CONSTRAINT chk_llm_credential_key CHECK (
        num_nulls(api_key_ciphertext, api_key_nonce, api_key_last_four) IN (0, 3)
    ),
    CONSTRAINT chk_llm_credential_ciphertext_len
        CHECK (octet_length(api_key_ciphertext) BETWEEN 17 AND 1016),
    CONSTRAINT chk_llm_credential_nonce_len CHECK (octet_length(api_key_nonce) = 12)
);

CREATE TRIGGER trg_llm_credentials_updated_at
    BEFORE UPDATE ON api.llm_credentials
    FOR EACH ROW
    WHEN (OLD.* IS DISTINCT FROM NEW.*)
    EXECUTE FUNCTION public.set_updated_at();

CREATE TYPE api.llm_step AS ENUM (
    'default', -- Every step without a row of its own
    'ocr',
    'translation',
    'layout',
    'font_selection'
);

CREATE TABLE api.llm_settings (
    user_id UUID NOT NULL REFERENCES api.users (id) ON DELETE CASCADE,
    step api.llm_step NOT NULL,
    credential_id UUID NOT NULL,
    model VARCHAR(80) NOT NULL,
    context_window_tokens INTEGER,
    max_output_tokens INTEGER,

    PRIMARY KEY (user_id, step),
    CONSTRAINT fk_llm_setting_credential
        FOREIGN KEY (credential_id, user_id)
        REFERENCES api.llm_credentials (id, user_id),
    CONSTRAINT chk_llm_setting_model CHECK (btrim(model) <> ''),
    CONSTRAINT chk_llm_setting_context CHECK (context_window_tokens BETWEEN 1 AND 100000000),
    CONSTRAINT chk_llm_setting_output CHECK (max_output_tokens BETWEEN 1 AND 100000000),
    CONSTRAINT chk_llm_setting_room CHECK (context_window_tokens > max_output_tokens)
);

CREATE INDEX idx_llm_setting_credential ON api.llm_settings (credential_id);


-- =============================================
-- FILES
-- file_contents is shared: equal PDFs are stored once. files is private: each
-- upload belongs to one user, who can't tell whether the content was shared.
-- =============================================

CREATE TABLE api.file_contents (
    sha256 BYTEA PRIMARY KEY,
    content BYTEA NOT NULL,
    size_bytes INTEGER NOT NULL GENERATED ALWAYS AS (octet_length(content)) STORED,
    page_count INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT chk_file_content_sha256_len CHECK (octet_length(sha256) = 32),
    CONSTRAINT chk_file_content_header
        CHECK (substring(content FROM 1 FOR 5) = decode('255044462d', 'hex')),
    CONSTRAINT chk_file_content_pages CHECK (page_count BETWEEN 1 AND 1500)
);

-- PDFs are already compressed, so compressing them again only costs time.
ALTER TABLE api.file_contents ALTER COLUMN content SET STORAGE EXTERNAL;

-- A user's own folders. A file is in one of them or in none.
CREATE TABLE api.folders (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    user_id UUID NOT NULL REFERENCES api.users (id) ON DELETE CASCADE,
    name public.citext NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_folder_name UNIQUE (user_id, name),
    -- Lets files require a folder of the same user.
    CONSTRAINT uq_folder_owner UNIQUE (id, user_id),
    CONSTRAINT chk_folder_name CHECK (
        char_length(name::text) BETWEEN 1 AND 60
        AND name::text = btrim(name::text)
        AND name::text !~ '[[:cntrl:]]'
    )
);

CREATE TABLE api.files (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    owner_id UUID NOT NULL REFERENCES api.users (id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    content_sha256 BYTEA NOT NULL REFERENCES api.file_contents (sha256),
    folder_id UUID,
    -- A JPEG of the first page for lists, drawn on first request. Not kept with the
    -- content: one that is there at once would tell that someone else has the PDF.
    thumbnail BYTEA,
    -- Drawing it failed. It is not tried again, as each try can take long.
    thumbnail_failed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT chk_file_thumbnail
        CHECK (thumbnail IS NULL OR octet_length(thumbnail) BETWEEN 1 AND 4194304),
    CONSTRAINT chk_file_thumbnail_failed
        CHECK (NOT thumbnail_failed OR thumbnail IS NULL),
    CONSTRAINT chk_file_name CHECK (btrim(name, ' .') <> ''),
    -- Characters that reorder the text can disguise an extension.
    CONSTRAINT chk_file_name_direction
        CHECK (name !~ '[\u202A-\u202E\u2066-\u2069]'),
    CONSTRAINT fk_file_folder
        FOREIGN KEY (folder_id, owner_id)
        REFERENCES api.folders (id, user_id)
        ON DELETE SET NULL (folder_id),
    -- A user has each PDF once. The index also finds contents without any file.
    CONSTRAINT uq_file_content_owner UNIQUE (content_sha256, owner_id)
);

-- Version 7 UUIDs sort by creation time, so they order and page the lists.
CREATE INDEX idx_file_owner ON api.files (owner_id, id DESC);
-- Lists and counts the files of a folder.
CREATE INDEX idx_file_folder ON api.files (folder_id, id DESC) WHERE folder_id IS NOT NULL;


-- =============================================
-- RUNS AND EVENTS
-- RabbitMQ carries jobs and live events, and these tables are what it is fed
-- from. The owner of a run is the owner of its file.
-- =============================================

CREATE TYPE api.run_status AS ENUM (
    'queued',
    'running',
    'completed',
    'failed',
    'canceled'
);

CREATE TYPE api.run_kind AS ENUM (
    'translation',
    'text_extraction' -- Only reads the pages. Its text is in api.extracted_pages.
);

CREATE TABLE api.runs (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    file_id UUID NOT NULL REFERENCES api.files (id) ON DELETE CASCADE,
    kind api.run_kind NOT NULL DEFAULT 'translation',
    status api.run_status NOT NULL DEFAULT 'queued',
    -- Languages, OCR engine, pages and the like.
    options JSONB NOT NULL,
    -- Model and credential ID of each step at the time of the request, no keys. Empty
    -- for a text extraction that uses no model.
    llm_settings JSONB NOT NULL,
    -- How often a worker started the run, renderings included. A worker may only write
    -- while this is still the attempt it started, so one that was replaced can do no
    -- harm. It never goes down, or an old worker could pass for a new one.
    attempts INTEGER NOT NULL DEFAULT 0,
    -- How many of those workers were lost since the run or its rendering was requested.
    lost_workers SMALLINT NOT NULL DEFAULT 0,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    -- Last sign of life of the worker. A running run without a recent one is queued
    -- again, or ended when it lost too many.
    heartbeat_at TIMESTAMPTZ,
    -- What the SDK produced. The result is read from its shared PDF cache.
    sdk_run_id BIGINT REFERENCES public.processing_runs (id) ON DELETE SET NULL,
    result_cache_key BYTEA REFERENCES public.text2pdf_cache (cache_key) ON DELETE SET NULL,
    cache_hit BOOLEAN,
    error_code VARCHAR(50),
    -- The model provider's part in a failure, such as a refused key. Never its message.
    error_cause VARCHAR(30),
    provider_diagnostic JSONB,
    -- Set while pages of a completed run are rendered again with its edits. The run is
    -- then queued or running, keeps its result, and is completed again at the end.
    rendering BOOLEAN NOT NULL DEFAULT FALSE,
    -- The pages to render again, by their number in the file. NULL renders all.
    render_pages INTEGER[],
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,

    CONSTRAINT chk_run_kind CHECK (
        kind = 'translation' OR (result_cache_key IS NULL AND NOT rendering)
    ),
    CONSTRAINT chk_run_options CHECK (jsonb_typeof(options) = 'object'),
    CONSTRAINT chk_run_llm_settings CHECK (jsonb_typeof(llm_settings) = 'object'),
    CONSTRAINT chk_run_attempts CHECK (attempts >= 0),
    CONSTRAINT chk_run_lost_workers CHECK (lost_workers >= 0),
    CONSTRAINT chk_run_heartbeat
        CHECK (status <> 'running' OR heartbeat_at IS NOT NULL),
    CONSTRAINT chk_run_finished CHECK (
        (status IN ('completed', 'failed', 'canceled')) = (finished_at IS NOT NULL)
    ),
    CONSTRAINT chk_run_error CHECK ((status = 'failed') = (error_code IS NOT NULL)),
    CONSTRAINT chk_run_error_cause CHECK (error_cause IS NULL OR error_code IS NOT NULL),
    CONSTRAINT chk_run_diagnostic CHECK (
        provider_diagnostic IS NULL OR (
            error_cause IS NOT NULL AND jsonb_typeof(provider_diagnostic) = 'object'
            AND pg_column_size(provider_diagnostic) <= 512
        )
    ),
    CONSTRAINT chk_run_cache_hit
        CHECK ((status = 'completed' OR rendering) = (cache_hit IS NOT NULL)),
    CONSTRAINT chk_run_rendering CHECK (NOT rendering OR status IN ('queued', 'running')),
    CONSTRAINT chk_run_render_pages CHECK (
        render_pages IS NULL
        OR (
            rendering
            AND cardinality(render_pages) BETWEEN 1 AND 1500
            AND array_position(render_pages, NULL) IS NULL
            AND 1 <= ALL (render_pages)
            AND 1500 >= ALL (render_pages)
        )
    )
);

CREATE INDEX idx_run_file ON api.runs (file_id, id DESC);
-- Unfinished runs are searched for lost ones again and again.
CREATE INDEX idx_run_unfinished ON api.runs (status, heartbeat_at)
    WHERE status IN ('queued', 'running');
-- Needed by the foreign keys when the SDK's rows are deleted.
CREATE INDEX idx_run_sdk_run ON api.runs (sdk_run_id) WHERE sdk_run_id IS NOT NULL;
CREATE INDEX idx_run_result ON api.runs (result_cache_key) WHERE result_cache_key IS NOT NULL;

CREATE TYPE api.run_event_type AS ENUM (
    'run_queued',
    'run_started',
    'run_retried',
    'cache_hit',
    'step_started',
    'page_completed',
    'step_completed',
    'step_failed',
    'run_completed',
    'run_failed',
    'run_canceled'
);

CREATE TYPE api.run_step AS ENUM ('ocr', 'translation', 'rendering');

-- Append-only, apart from published_at. Sequences start at 1 in each run and
-- have no gaps. Events are saved first and then sent to RabbitMQ, so none is lost.
CREATE TABLE api.run_events (
    run_id UUID NOT NULL REFERENCES api.runs (id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    type api.run_event_type NOT NULL,
    step api.run_step,
    page INTEGER,
    completed_pages INTEGER,
    cached_pages INTEGER,
    total_pages INTEGER,
    error_code VARCHAR(50),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    published_at TIMESTAMPTZ,

    PRIMARY KEY (run_id, sequence),
    CONSTRAINT chk_run_event_sequence CHECK (sequence > 0),
    CONSTRAINT chk_run_event_step CHECK (
        (type IN ('step_started', 'page_completed', 'step_completed', 'step_failed'))
        = (step IS NOT NULL)
    ),
    CONSTRAINT chk_run_event_page
        CHECK ((type = 'page_completed') = (page IS NOT NULL) AND page > 0),
    CONSTRAINT chk_run_event_counts CHECK (
        cached_pages >= 0
        AND completed_pages >= cached_pages
        AND total_pages >= completed_pages
    )
);

-- Events that still have to be sent.
CREATE INDEX idx_run_event_unpublished
    ON api.run_events (created_at) WHERE published_at IS NULL;


-- The text that a completed text extraction read, by the page's number in the file. It
-- counts toward its owner's storage.
CREATE TABLE api.extracted_pages (
    run_id UUID NOT NULL REFERENCES api.runs (id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    size_bytes INTEGER NOT NULL GENERATED ALWAYS AS (octet_length(text)) STORED,

    PRIMARY KEY (run_id, page),
    CONSTRAINT chk_extracted_page CHECK (page BETWEEN 1 AND 1500),
    CONSTRAINT chk_extracted_text CHECK (char_length(text) <= 100000)
);

-- Tokens that LLM providers reported, one row per run, step and UTC day. It outlives
-- the run, so that deleting a file does not change what was used.
CREATE TABLE api.token_usage (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES api.users (id) ON DELETE CASCADE,
    run_id UUID REFERENCES api.runs (id) ON DELETE SET NULL,
    step api.llm_step NOT NULL,
    provider api.llm_provider NOT NULL,
    model VARCHAR(80) NOT NULL,
    used_on DATE NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date,
    prompt_tokens BIGINT NOT NULL,
    completion_tokens BIGINT NOT NULL,
    calls INTEGER NOT NULL,
    -- Calls whose tokens the provider did not report.
    unreported_calls INTEGER NOT NULL,

    CONSTRAINT uq_token_usage UNIQUE (run_id, step, used_on),
    CONSTRAINT chk_token_usage_step CHECK (step <> 'default'),
    CONSTRAINT chk_token_usage_counts CHECK (
        prompt_tokens >= 0
        AND completion_tokens >= 0
        AND unreported_calls >= 0
        AND calls >= unreported_calls
    )
);

-- Adds up a user's last days.
CREATE INDEX idx_token_usage_user ON api.token_usage (user_id, used_on);


-- =============================================
-- EDITS
-- What users wrote instead of the machine translation of their runs' blocks. They
-- belong to the run, never to the SDK's cache, so other runs don't see them.
-- =============================================

-- A block ID is derived from the run and the block's page, position and source text,
-- so an edit of a block that a later rerun reads differently matches no block.
-- A user-added box has its own ID and a page number.
CREATE TABLE api.run_edits (
    run_id UUID NOT NULL REFERENCES api.runs (id) ON DELETE CASCADE,
    block_id UUID NOT NULL,
    translated_text TEXT NOT NULL,
    added_page INTEGER,
    x DOUBLE PRECISION,
    y DOUBLE PRECISION,
    width DOUBLE PRECISION,
    height DOUBLE PRECISION,
    background_enabled BOOLEAN,
    background_color TEXT,
    background_opacity DOUBLE PRECISION,
    text_opacity DOUBLE PRECISION,
    font_size DOUBLE PRECISION,
    show_original BOOLEAN,

    PRIMARY KEY (run_id, block_id),
    CONSTRAINT chk_run_edit_text CHECK (
        char_length(translated_text) BETWEEN 1 AND 10000
        AND btrim(translated_text) <> ''
    ),
    CONSTRAINT chk_run_edit_page CHECK (added_page BETWEEN 1 AND 1500),
    CONSTRAINT chk_run_edit_bbox CHECK (
        (num_nonnulls(x, y, width, height) = 0 AND added_page IS NULL)
        OR (
            num_nonnulls(x, y, width, height) = 4
            AND x BETWEEN 0 AND 2000000
            AND y BETWEEN 0 AND 2000000
            AND width BETWEEN 0.01 AND 2000000
            AND height BETWEEN 0.01 AND 2000000
        )
    ),
    CONSTRAINT chk_run_edit_background_color CHECK (background_color ~ '^#[0-9A-Fa-f]{6}$'),
    CONSTRAINT chk_run_edit_background_opacity CHECK (background_opacity BETWEEN 0 AND 1),
    CONSTRAINT chk_run_edit_text_opacity CHECK (text_opacity BETWEEN 0 AND 1),
    CONSTRAINT chk_run_edit_font_size CHECK (font_size BETWEEN 1 AND 512)
);

-- Previous effective text, captured atomically with every actual edit or revert.
-- Rows are private to the run and disappear with it.
CREATE TABLE api.run_edit_history (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    run_id UUID NOT NULL REFERENCES api.runs (id) ON DELETE CASCADE,
    block_id UUID NOT NULL,
    translated_text TEXT NOT NULL,
    replaced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_run_edit_history_block
    ON api.run_edit_history (run_id, block_id, replaced_at DESC, id DESC);

-- The PDF last rendered with a run's edits. It replaces the run's result, and counts
-- toward its owner's storage.
CREATE TABLE api.edited_results (
    run_id UUID PRIMARY KEY REFERENCES api.runs (id) ON DELETE CASCADE,
    content BYTEA NOT NULL,
    size_bytes INTEGER NOT NULL GENERATED ALWAYS AS (octet_length(content)) STORED,
    -- Rendering and downloading count as use. It is deleted after a while without.
    used_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT chk_edited_result_header
        CHECK (substring(content FROM 1 FOR 5) = decode('255044462d', 'hex'))
);

-- PDFs are already compressed, so compressing them again only costs time.
ALTER TABLE api.edited_results ALTER COLUMN content SET STORAGE EXTERNAL;

-- Finds the PDFs that are unused long enough to delete.
CREATE INDEX idx_edited_result_use ON api.edited_results (used_at);


-- =============================================
-- APPLICATION PRIVILEGES
-- =============================================

GRANT USAGE ON SCHEMA api TO :"app_user";

GRANT SELECT, INSERT, UPDATE ON api.users, api.runs TO :"app_user";

-- Everything else that belongs to a user or a run is deleted by foreign key cascades,
-- which run as the table owner. So no DELETE grant is needed on events and texts.
GRANT DELETE ON api.users, api.runs TO :"app_user";

GRANT SELECT, INSERT, DELETE
    ON api.sessions, api.password_resets, api.file_contents, api.files
    TO :"app_user";

GRANT SELECT, INSERT, UPDATE, DELETE
    ON api.llm_credentials, api.llm_settings, api.login_failures, api.password_reset_limits, api.run_edits
    TO :"app_user";

GRANT SELECT, INSERT, DELETE ON api.run_edit_history TO :"app_user";

GRANT UPDATE ON api.password_resets TO :"app_user";

GRANT SELECT, INSERT, UPDATE, DELETE ON api.edited_results, api.folders TO :"app_user";

-- Files are moved, and their thumbnails are drawn later. Contents never change.
GRANT UPDATE (folder_id, thumbnail, thumbnail_failed) ON api.files TO :"app_user";

GRANT SELECT, INSERT ON api.extracted_pages TO :"app_user";

GRANT SELECT, INSERT, UPDATE ON api.token_usage TO :"app_user";

GRANT SELECT, INSERT, UPDATE (published_at) ON api.run_events TO :"app_user";

COMMIT;
