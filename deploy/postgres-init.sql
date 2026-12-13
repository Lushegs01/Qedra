-- Runs once, when the Postgres volume is first created. Guard uses qedra_guard (created by POSTGRES_DB);
-- the API's job store uses qedra_api.
CREATE DATABASE qedra_api OWNER qedra;
