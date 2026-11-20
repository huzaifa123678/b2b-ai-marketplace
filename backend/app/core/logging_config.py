"""Safe application logging setup that avoids sensitive fields."""

import logging


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    # Keep SQLAlchemy engine quiet so parameter values (such as emails/hashes) aren't dumped.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
