"""Provider connectors (Jira Cloud, Google Drive) registered with the sync runner."""


def register_all() -> None:
    """Register every provider fetcher with the runner. Local files are built in."""
    from app.connectors.drive import fetch_drive
    from app.connectors.jira import fetch_jira
    from app.ingest.runner import register_fetcher

    register_fetcher("jira", fetch_jira)
    register_fetcher("google_drive", fetch_drive)
