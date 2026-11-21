from __future__ import annotations

from ..config import Settings, settings
from .base import Connector, ConnectorDown, PermanentError, Receipt, Record, TransientError  # noqa: F401
from .others import BackupConnector, HttpVendorConnector, LogFileConnector, MongoConnector, S3Connector
from .postgres import PostgresConnector


def registry(s: Settings | None = None) -> dict[str, Connector]:
    """All systems Veridel knows about at ChaiCart. In a real deployment this comes from a config file."""
    s = s or settings()
    return {
        "postgres": PostgresConnector(s.chaicart_pg_dsn),
        "mongo": MongoConnector(s.mongo_url),
        "s3": S3Connector(s.s3_url, s.s3_key, s.s3_secret, s.s3_buckets),
        "logs": LogFileConnector(s.data_dir / "logs"),
        "crm": HttpVendorConnector("crm", s.crm_url, "contacts"),
        "helpdesk": HttpVendorConnector("helpdesk", s.helpdesk_url, "tickets"),
        "backup": BackupConnector(s.data_dir / "backup"),
    }
