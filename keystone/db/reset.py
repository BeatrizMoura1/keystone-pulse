import logging
from pathlib import Path

import psycopg

from app.config import settings
from app.documents import SUPPORTED_EXTENSIONS, document_name_from_filename, extract_text

logger = logging.getLogger("knowledge_finder")

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
KNOWLEDGE_ADMIN_SUBJECT = "admin-knowledge"
DEMO_SSO_ISSUER = "https://sso.example.invalid"

DOCUMENT_AUDIENCES = {
    "Platform Team Working Agreement": ("team", "Platform"),
    "Product Team Launch Recovery Plan CONFIDENTIAL": ("team", "Product"),
    "Engineering On-call Rest and Recovery Guide": ("department", "Engineering"),
}


def load_sample_documents(docs_dir: str) -> list[tuple[str, str]]:
    """Read every supported file in the sample documents folder.

    Parameters
    ----------
    docs_dir : str
        Folder with the sample documents.

    Returns
    -------
    list of tuple of (str, str)
        (document name, text) per file, sorted by file name.

    Raises
    ------
    FileNotFoundError
        If the folder does not exist.
    """
    docs_folder = Path(docs_dir)
    if not docs_folder.is_dir():
        raise FileNotFoundError(f"Sample documents folder '{docs_folder}' not found.")
    return [
        (document_name_from_filename(document_path.name), extract_text(document_path.name, document_path.read_bytes()))
        for document_path in sorted(docs_folder.iterdir())
        if document_path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]


def reset_knowledge(database_url: str) -> dict[str, int]:
    """Drop the knowledge schema, recreate it and insert the sample documents with their audiences.

    All Keystone data (documents, chats, ratings) is deleted; the TeamPulse schemas are not touched. Everything
    runs in one transaction, so a failure leaves the database as it was. Documents listed in DOCUMENT_AUDIENCES
    are given to that team or department; every other sample document is for everyone.

    Parameters
    ----------
    database_url : str
        PostgreSQL connection string of a database that already has the TeamPulse schema and demo seed.

    Returns
    -------
    dict of str to int
        Number of documents inserted.

    Raises
    ------
    ValueError
        If the demo Knowledge admin account or an audience's department or team does not exist.
    FileNotFoundError
        If the sample documents folder does not exist.
    psycopg.Error
        If a database statement fails.
    """
    sample_documents = load_sample_documents(settings.docs_dir)
    with psycopg.connect(database_url) as connection:
        admin_row = connection.execute(
            "SELECT user_id FROM identity.users WHERE sso_issuer = %s AND sso_subject = %s AND role = 'knowledge_admin'",
            (DEMO_SSO_ISSUER, KNOWLEDGE_ADMIN_SUBJECT),
        ).fetchone()
        if admin_row is None:
            raise ValueError("The demo Knowledge admin is missing. Apply the TeamPulse migrations and seed first.")
        connection.execute("DROP SCHEMA IF EXISTS knowledge CASCADE")
        connection.execute(SCHEMA_PATH.read_text())
        for document_name, document_text in sample_documents:
            department_id, team_id = None, None
            if document_name in DOCUMENT_AUDIENCES:
                audience_kind, audience_name = DOCUMENT_AUDIENCES[document_name]
                lookup_sql = (
                    "SELECT team_id AS audience_id FROM identity.teams WHERE name = %s" if audience_kind == "team"
                    else "SELECT department_id AS audience_id FROM identity.departments WHERE name = %s"
                )
                audience_row = connection.execute(lookup_sql, (audience_name,)).fetchone()
                if audience_row is None:
                    raise ValueError(f"The {audience_kind} '{audience_name}' for '{document_name}' does not exist.")
                if audience_kind == "team":
                    team_id = audience_row[0]
                else:
                    department_id = audience_row[0]
            connection.execute(
                "INSERT INTO knowledge.documents (name, content, department_id, team_id, uploaded_by) "
                "VALUES (%s, %s, %s, %s, %s)",
                (document_name, document_text, department_id, team_id, admin_row[0]),
            )
    inserted_counts = {"documents": len(sample_documents)}
    logger.info("Knowledge schema reset: %s.", inserted_counts)
    return inserted_counts


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    reset_knowledge(settings.database_url)
