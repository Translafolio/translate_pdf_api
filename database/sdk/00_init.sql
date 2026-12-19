-- =============================================
-- translate_pdf: application role
--
-- The database itself is created by the postgres image from POSTGRES_DB
-- (see docker-compose.yml). This script creates the non-superuser role used
-- by the application. Its username and password come from APP_USER and
-- APP_PASSWORD.
-- =============================================

\getenv app_user APP_USER
\getenv app_password APP_PASSWORD

CREATE ROLE :"app_user" WITH LOGIN PASSWORD :'app_password';
