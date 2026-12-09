import logging, os
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
# Postgres/PostGIS when DATABASE_URL is set (see database/docker-compose.yml); otherwise a local SQLite file.
DATABASE_URL = os.getenv('DATABASE_URL') or f"sqlite:///{ROOT / 'data' / 'tourist_safety.db'}"
# Hosts hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg driver named explicitly.
for prefix in ('postgres://', 'postgresql://'):
    if DATABASE_URL.startswith(prefix):
        DATABASE_URL = 'postgresql+psycopg://' + DATABASE_URL[len(prefix):]
(ROOT / 'data').mkdir(exist_ok=True)
SQLITE_URL = f"sqlite:///{ROOT / 'data' / 'tourist_safety.db'}"
FALLBACK_REASON = None


def _reachable(url):
    try:
        probe = create_engine(url, connect_args={'connect_timeout': 5})
        with probe.connect() as c:
            c.execute(text('SELECT 1'))
        probe.dispose()
        return None
    except Exception as e:  # noqa: BLE001 -- any failure means we can't use it
        return f'{type(e).__name__}: {str(e).splitlines()[0][:200]}'


# Keep the website up if its Postgres is gone (e.g. a free Render database past its 30-day expiry): fall back to a
# local SQLite file and say so loudly in the logs and /api/info. Data then lives only as long as the container.
# The stand-alone worker turns this off (DB_FALLBACK_SQLITE=0): a worker writing to its own private file would
# silently swallow fixes, whereas a worker that fails lets the web tier's own consumers take over.
if not DATABASE_URL.startswith('sqlite') and os.getenv('DB_FALLBACK_SQLITE', '1') == '1':
    FALLBACK_REASON = _reachable(DATABASE_URL)
    if FALLBACK_REASON:
        logging.getLogger('database').error('Postgres unreachable (%s); falling back to SQLite. '
                                            'Set DATABASE_URL to a working database to keep data across restarts.', FALLBACK_REASON)
        DATABASE_URL = SQLITE_URL
is_sqlite = DATABASE_URL.startswith('sqlite')
# Pools are sized above the request threadpool (40) plus ingest workers, so a burst queues on the database instead of
# starving for connections. Mind max_connections on the server: pool_size + max_overflow, times web processes.
pool_args = dict(pool_size=int(os.getenv('DB_POOL_SIZE', '20')), max_overflow=int(os.getenv('DB_MAX_OVERFLOW', '40')),
                 pool_timeout=int(os.getenv('DB_POOL_TIMEOUT', '30')), pool_recycle=1800)
engine = create_engine(DATABASE_URL, pool_pre_ping=True, **pool_args,
                       **({'connect_args': {'check_same_thread': False, 'timeout': 30}} if is_sqlite else {}))

if is_sqlite:
    from sqlalchemy import event

    @event.listens_for(engine, 'connect')
    def _sqlite_pragmas(conn, _):  # WAL lets readers proceed during a write; NORMAL sync is safe with WAL
        cur = conn.cursor()
        cur.execute('PRAGMA journal_mode=WAL')
        cur.execute('PRAGMA synchronous=NORMAL')
        cur.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# create_all() never adds indexes to tables that already exist, so these are applied idempotently at startup.
INDEXES = [
    'CREATE INDEX IF NOT EXISTS ix_tloc_tourist_time ON tourist_locations (tourist_id, recorded_at)',
    'CREATE INDEX IF NOT EXISTS ix_risk_tourist_time ON risk_assessments (tourist_id, assessed_at)',
    'CREATE INDEX IF NOT EXISTS ix_incident_tourist_status ON incidents (tourist_id, status)',
    'CREATE INDEX IF NOT EXISTS ix_ledger_type_ref ON ledger_blocks (block_type, ref)',
    'CREATE INDEX IF NOT EXISTS ix_tloc_time ON tourist_locations (recorded_at)',
    'CREATE INDEX IF NOT EXISTS ix_risk_time ON risk_assessments (assessed_at)',
    'CREATE INDEX IF NOT EXISTS ix_state_updated ON tourist_state (updated_at)',
]


# Columns added after first release. create_all() makes new tables but never alters existing ones.
COLUMNS = [('tourist_state', 'last_seen_at', 'TIMESTAMP WITH TIME ZONE'),
           ('incidents', 'category', 'VARCHAR(20)'), ('incidents', 'message', 'TEXT'),
           ('tourist_state', 'battery', 'INTEGER'), ('tourist_state', 'background_at', 'TIMESTAMP WITH TIME ZONE')]


def ensure_columns():
    from sqlalchemy import inspect
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    for table, col, typ in COLUMNS:
        if table in tables and col not in {c['name'] for c in insp.get_columns(table)}:
            try:
                with engine.begin() as c:
                    c.execute(text(f'ALTER TABLE {table} ADD COLUMN {col} {typ}'))
            except Exception:  # another process added it first
                logging.getLogger('database').info('column %s.%s already added', table, col)


def ensure_indexes():
    ensure_columns()
    with engine.begin() as c:
        for stmt in INDEXES:
            c.execute(text(stmt))
