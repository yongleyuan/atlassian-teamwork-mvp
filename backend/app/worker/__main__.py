"""Entry point: ``python -m app.worker``."""

from app.config import get_settings
from app.connectors import register_all
from app.db import get_engine
from app.logging_setup import configure_logging
from app.telemetry.store import DatabaseSink
from app.telemetry.tracing import NullSink, set_sink
from app.worker.loop import Worker


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    engine = get_engine(settings.database_url)
    set_sink(DatabaseSink(engine) if settings.telemetry_persist else NullSink())
    register_all()
    Worker(engine, settings).run_forever()


if __name__ == "__main__":
    main()
