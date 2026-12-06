"""PostgreSQL storage: users, encrypted API keys, synced exchange data.

Every user-owned table carries `user_id`; every query filters on it, so portfolios never mix.
"""

import os
import time

from sqlalchemy import JSON, BigInteger, Float, ForeignKey, Index, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATA_DIR = os.getenv("DATA_DIR", "/data")  # holds secret.key (see security.py)


def now_ms() -> int:
    return int(time.time() * 1000)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now_ms)


class AuthToken(Base):
    __tablename__ = "auth_tokens"
    token_hash: Mapped[str] = mapped_column(String, primary_key=True)  # sha256 of the token
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[int] = mapped_column(BigInteger, default=now_ms)


class AuthAttempt(Base):
    """Failed logins and registrations, per username / client IP: the rate limiter's memory.
    In the database so it holds across API workers and restarts; the worker prunes old rows."""

    __tablename__ = "auth_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(160))  # "login-user:<name>" | "login-ip:<ip>" | ...
    at: Mapped[int] = mapped_column(BigInteger, default=now_ms)

    __table_args__ = (Index("ix_auth_attempts_key_at", "key", "at"),)


class ApiKey(Base):
    """One read-only key per (user, exchange); key, secret and passphrase are Fernet-encrypted."""

    __tablename__ = "api_keys"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    exchange: Mapped[str] = mapped_column(String, primary_key=True)
    api_key: Mapped[str] = mapped_column(String)
    secret: Mapped[str] = mapped_column(String)
    passphrase: Mapped[str | None] = mapped_column(String, nullable=True)
    key_hint: Mapped[str] = mapped_column(String)  # last 4 characters, shown in the UI
    created_at: Mapped[int] = mapped_column(BigInteger, default=now_ms)


class Transaction(Base):
    """A deposit, withdrawal or spot trade. Kept forever; re-syncs update it in place by id."""

    __tablename__ = "transactions"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)  # "<exchange>:<type>:<id>"
    exchange: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)
    coin: Mapped[str | None] = mapped_column(String)
    amount: Mapped[float] = mapped_column(Float)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quote: Mapped[str | None] = mapped_column(String, nullable=True)
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    fee_coin: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str | None] = mapped_column(String, nullable=True)
    network: Mapped[str | None] = mapped_column(String, nullable=True)
    txid: Mapped[str | None] = mapped_column(String, nullable=True)
    timestamp: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (Index("ix_tx_user_time", "user_id", "timestamp"),)


TX_FIELDS = (
    "id", "exchange", "type", "coin", "amount", "price", "quote", "cost",
    "fee", "fee_coin", "status", "network", "txid", "timestamp",
)  # fmt: skip


class Balance(Base):
    """Current holdings (wallets + Earn) as of the last successful sync of that exchange."""

    __tablename__ = "balances"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    exchange: Mapped[str] = mapped_column(String, primary_key=True)
    coin: Mapped[str] = mapped_column(String, primary_key=True)
    balance: Mapped[float] = mapped_column(Float)
    earn: Mapped[float] = mapped_column(Float, default=0.0)


class Price(Base):
    """Latest USD price per coin: public market data, shared by every user."""

    __tablename__ = "prices"
    coin: Mapped[str] = mapped_column(String, primary_key=True)
    price: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[int] = mapped_column(BigInteger, default=now_ms)


class PriceHistory(Base):
    """Daily USD close per coin (<coin>/USDT candles): public market data, shared by every user.
    Values trades quoted in other coins, fees and deposits at the price of their day. A NULL price
    records a day the exchanges had no candle for; it is asked again once `checked_at` is older than
    sync.GAP_RETRY_MS (an exchange connected later may have it)."""

    __tablename__ = "price_history"
    coin: Mapped[str] = mapped_column(String, primary_key=True)
    day: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # UTC midnight, ms
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    checked_at: Mapped[int] = mapped_column(BigInteger, default=now_ms)


class SyncState(Base):
    __tablename__ = "sync_state"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    exchange: Mapped[str] = mapped_column(String, primary_key=True)
    state: Mapped[str] = mapped_column(String)  # ok | error
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    last_run_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # History is complete up to here; the next sync fetches from (this - overlap) onwards.
    history_until: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Last time every Binance pair was searched for trades (between those, only changed coins).
    full_scan_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Snapshot(Base):
    """Portfolio value after each sync: the points of the value-over-time chart."""

    __tablename__ = "snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    timestamp: Mapped[int] = mapped_column(BigInteger)
    value_usd: Mapped[float] = mapped_column(Float)


engine = None
SessionLocal = sessionmaker(expire_on_commit=False)


def configure(url: str | None = None) -> None:
    """Bind the engine to DATABASE_URL (PostgreSQL) and create any missing tables."""
    global engine
    url = url or os.environ["DATABASE_URL"]
    engine = create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)
    SessionLocal.configure(bind=engine)
    Base.metadata.create_all(engine)
