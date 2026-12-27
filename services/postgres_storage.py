"""PostgreSQL storage for persistent serverless deployments.

The same domain operations as SQLite run in short database transactions. An
application-specific advisory lock serializes writes across serverless instances,
so revision checks and subsequent updates remain atomic. Credentials never leave
this module and driver errors are translated to safe workspace messages.
"""
from contextlib import contextmanager
import json
import threading
from pydantic import ValidationError
from services.storage import PersistentWorkspace, StorageError


class _Row(dict):
    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


class _Result:
    def __init__(self, cursor):
        self.cursor = cursor

    def fetchone(self):
        row = self.cursor.fetchone()
        return _Row(row) if row is not None else None

    def fetchall(self):
        return [_Row(row) for row in self.cursor.fetchall()]


class _Connection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, parameters=()):
        # Domain SQL is static and uses '?' placeholders, never interpolated input.
        return _Result(self.connection.execute(statement.replace('?', '%s'), parameters))


class PostgresWorkspace(PersistentWorkspace):
    def __init__(self, database_url: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as error:
            raise StorageError('Install the PostgreSQL runtime dependency before deploying.') from error
        self._driver = psycopg
        self._dict_row = dict_row
        self._database_url = database_url
        self._lock = threading.RLock()
        self.directory = None
        self.database_path = None
        self._initialize_postgres()

    @contextmanager
    def _transaction(self, *, write=False):
        try:
            # prepare_threshold=None: poolers in transaction mode (Supabase's port 6543, PgBouncer)
            # cannot keep server-side prepared statements between transactions.
            with self._driver.connect(self._database_url, row_factory=self._dict_row, prepare_threshold=None,
                                      connect_timeout=10, autocommit=False) as connection:
                connection.execute("SET LOCAL statement_timeout = '15s'")
                connection.execute("SET LOCAL lock_timeout = '10s'")
                connection.execute('SELECT pg_advisory_xact_lock(716450811)')
                connection.execute('SET LOCAL search_path TO aws_ballan, public')
                yield _Connection(connection)
        except (self._driver.Error, json.JSONDecodeError, ValidationError) as error:
            raise StorageError('The online workspace could not complete this operation. Previously saved work is retained.') from error

    def _initialize_postgres(self):
        with self._transaction(write=True) as connection:
            connection.execute('CREATE SCHEMA IF NOT EXISTS aws_ballan')
            connection.execute('SET LOCAL search_path TO aws_ballan, public')
            connection.execute('''CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer', 'admin')),
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
            connection.execute('''CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL, expires_at TEXT NOT NULL)''')
            connection.execute('CREATE INDEX IF NOT EXISTS idx_session_user ON sessions(user_id)')
            connection.execute('ALTER TABLE sessions ADD COLUMN IF NOT EXISTS admin_verified_at TEXT')
            connection.execute('''CREATE TABLE IF NOT EXISTS folders (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1)''')
            connection.execute('ALTER TABLE folders ADD COLUMN IF NOT EXISTS owner_id TEXT REFERENCES users(id) ON DELETE CASCADE')
            connection.execute('CREATE INDEX IF NOT EXISTS idx_folder_owner ON folders(owner_id)')
            connection.execute('''CREATE TABLE IF NOT EXISTS assessments (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, scope_json TEXT NOT NULL,
                folder_id TEXT NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
                answers_json TEXT NOT NULL DEFAULT '{}', notes TEXT NOT NULL DEFAULT '',
                plan_status TEXT NOT NULL DEFAULT 'planning', selected_category TEXT,
                revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL)''')
            connection.execute('''CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY,
                assessment_id TEXT NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL, assessment_revision INTEGER NOT NULL,
                result_json TEXT NOT NULL)''')
            connection.execute('CREATE INDEX IF NOT EXISTS idx_assessment_folder ON assessments(folder_id)')
            connection.execute('CREATE INDEX IF NOT EXISTS idx_report_assessment ON reports(assessment_id, created_at DESC)')
            connection.execute('''CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, filename TEXT NOT NULL,
                content_type TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', text_content TEXT NOT NULL DEFAULT '',
                extraction TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, uploaded_by TEXT,
                created_at TEXT NOT NULL, data BYTEA NOT NULL)''')
            connection.execute('''CREATE TABLE IF NOT EXISTS knowledge_sources (
                source_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                passages INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0,
                complete INTEGER NOT NULL DEFAULT 0, indexed_at TEXT NOT NULL)''')
            connection.execute('''CREATE TABLE IF NOT EXISTS knowledge_passages (
                id TEXT PRIMARY KEY, source_id TEXT NOT NULL, ordinal INTEGER NOT NULL, fingerprint TEXT NOT NULL,
                locator TEXT NOT NULL, content TEXT NOT NULL, kind TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
                services TEXT NOT NULL DEFAULT '', embedding BYTEA NOT NULL)''')
            connection.execute('CREATE INDEX IF NOT EXISTS idx_passage_source ON knowledge_passages(source_id)')
            # Only this server reads the tables. Row Level Security with no policies, and no grants to
            # Supabase's browser roles, keeps them closed to its public Data API even if the schema is exposed.
            for table in ('users', 'sessions', 'folders', 'assessments', 'reports', 'datasets',
                          'knowledge_sources', 'knowledge_passages'):
                connection.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
            connection.execute('''DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON ALL TABLES IN SCHEMA aws_ballan FROM anon;
                    REVOKE ALL ON SCHEMA aws_ballan FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON ALL TABLES IN SCHEMA aws_ballan FROM authenticated;
                    REVOKE ALL ON SCHEMA aws_ballan FROM authenticated;
                END IF;
            END $$''')
