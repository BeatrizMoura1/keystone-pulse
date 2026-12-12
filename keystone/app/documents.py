import io
from pathlib import Path

from pypdf import PdfReader

from app.db import get_connection

SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf"}
EVERYONE_AUDIENCE = "everyone"

AUDIENCE_LABEL = (
    "CASE WHEN d.team_id IS NOT NULL THEN audience_team.name || ' team' "
    "WHEN d.department_id IS NOT NULL THEN audience_department.name || ' department' "
    "ELSE 'Everyone' END AS audience"
)
DOCUMENT_COLUMNS = f"d.id, d.name, d.content, {AUDIENCE_LABEL}"
DOCUMENT_JOINS = (
    "FROM knowledge.documents d "
    "LEFT JOIN identity.teams audience_team ON audience_team.team_id = d.team_id "
    "LEFT JOIN identity.departments audience_department ON audience_department.department_id = d.department_id"
)
VISIBLE_TO_USER = (
    "d.deleted_at IS NULL AND EXISTS ("
    " SELECT 1 FROM identity.users viewer WHERE viewer.user_id = %(user_id)s AND viewer.is_active AND ("
    "  viewer.role = 'knowledge_admin'"
    "  OR (d.department_id IS NULL AND d.team_id IS NULL)"
    "  OR EXISTS (SELECT 1 FROM identity.teams scope"
    "   WHERE ((viewer.role = 'employee' AND scope.team_id = viewer.team_id)"
    "    OR (viewer.role = 'manager' AND scope.manager_user_id = viewer.user_id))"
    "   AND (d.team_id = scope.team_id OR d.department_id = scope.department_id))))"
)


def extract_text(file_name: str, file_bytes: bytes) -> str:
    """Extract plain text from a txt, md or pdf file.

    Parameters
    ----------
    file_name : str
        Original file name, used to pick the parser from its extension.
    file_bytes : bytes
        Raw file content.

    Returns
    -------
    str
        Extracted text.

    Raises
    ------
    ValueError
        If the extension is not supported or no text could be extracted.
    """
    extension = Path(file_name).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{extension}'. Use .txt, .md or .pdf.")
    if extension == ".pdf":
        try:
            pdf_reader = PdfReader(io.BytesIO(file_bytes))
            document_text = "\n".join(page.extract_text() or "" for page in pdf_reader.pages)
        except Exception as error:
            raise ValueError(f"No text could be extracted from '{file_name}'.") from error
    else:
        document_text = file_bytes.decode("utf-8", errors="replace")
    if not document_text.strip():
        raise ValueError(f"No text could be extracted from '{file_name}'.")
    return document_text.strip()


def document_name_from_filename(file_name: str) -> str:
    """Turn a file name into a readable document name, e.g. "Site_Safety_Rules.txt" -> "Site Safety Rules".

    Parameters
    ----------
    file_name : str
        Original file name.

    Returns
    -------
    str
        File name without extension, with underscores replaced by spaces.
    """
    return " ".join(Path(file_name).stem.replace("_", " ").split())


def list_audiences() -> list[dict]:
    """List who a document can be shown to: everyone, one department or one team.

    Returns
    -------
    list of dict
        [{"value", "label"}], "everyone" first, then departments, then teams, each in id order.
        Values are "everyone", "department:<id>" or "team:<id>".
    """
    with get_connection() as connection:
        department_rows = connection.execute(
            "SELECT department_id, name FROM identity.departments ORDER BY department_id"
        ).fetchall()
        team_rows = connection.execute(
            "SELECT t.team_id, t.name, d.name AS department_name FROM identity.teams t "
            "JOIN identity.departments d USING (department_id) ORDER BY t.team_id"
        ).fetchall()
    return [
        {"value": EVERYONE_AUDIENCE, "label": "Everyone"},
        *[
            {"value": f"department:{row['department_id']}", "label": f"{row['name']} department"}
            for row in department_rows
        ],
        *[
            {"value": f"team:{row['team_id']}", "label": f"{row['name']} team ({row['department_name']})"}
            for row in team_rows
        ],
    ]


def parse_audience(audience: str) -> tuple[int | None, int | None]:
    """Turn an audience value into the (department_id, team_id) pair stored on a document.

    Parameters
    ----------
    audience : str
        "everyone", "department:<id>" or "team:<id>", as listed by `list_audiences`.

    Returns
    -------
    tuple of (int or None, int or None)
        (department_id, team_id); both None for everyone.

    Raises
    ------
    ValueError
        If the value is malformed or names a department or team that does not exist.
    """
    if audience == EVERYONE_AUDIENCE:
        return None, None
    if audience not in {option["value"] for option in list_audiences()}:
        raise ValueError("Unknown audience. Choose everyone, a department or a team.")
    kind, _, identifier = audience.partition(":")
    return (int(identifier), None) if kind == "department" else (None, int(identifier))


def add_document(name: str, audience: str, content: str, uploaded_by: str | None = None) -> dict:
    """Insert a document, or replace the text and audience of the active document with the same name.

    Parameters
    ----------
    name : str
        Document name shown to users and used in citations.
    audience : str
        Who may see it, as accepted by `parse_audience`.
    content : str
        Full document text.
    uploaded_by : str, optional
        Id of the Knowledge admin who uploaded it.

    Returns
    -------
    dict
        {"id", "name", "audience"} where audience is the readable label.

    Raises
    ------
    ValueError
        If the audience is unknown.
    """
    department_id, team_id = parse_audience(audience)
    with get_connection() as connection:
        document_id = connection.execute(
            "INSERT INTO knowledge.documents (name, content, department_id, team_id, uploaded_by) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (name) WHERE deleted_at IS NULL "
            "DO UPDATE SET content = excluded.content, department_id = excluded.department_id, "
            "team_id = excluded.team_id, uploaded_by = excluded.uploaded_by "
            "RETURNING id",
            (name, content, department_id, team_id, uploaded_by),
        ).fetchone()["id"]
        return connection.execute(
            f"SELECT d.id, d.name, {AUDIENCE_LABEL} {DOCUMENT_JOINS} WHERE d.id = %s",
            (document_id,),
        ).fetchone()


def get_allowed_documents(user: dict) -> list[dict]:
    """Fetch only the documents the user may see; the permission filter is part of the SQL query.

    Knowledge admins see every document. Everyone sees documents for everyone. Employees also see documents for
    their team and its department; Managers see documents for the teams they manage and those teams'
    departments. HR sees documents for everyone only. Deleted documents are never returned.

    Parameters
    ----------
    user : dict
        The account (needs `id`).

    Returns
    -------
    list of dict
        Documents with id, name, content and audience, ordered by name.
    """
    with get_connection() as connection:
        return connection.execute(
            f"SELECT {DOCUMENT_COLUMNS} {DOCUMENT_JOINS} WHERE {VISIBLE_TO_USER} ORDER BY d.name",
            {"user_id": user["id"]},
        ).fetchall()


def get_allowed_document_ids(user: dict) -> set[int]:
    """Fetch the ids of the documents the user may see (same SQL permission filter, without the text).

    Parameters
    ----------
    user : dict
        The account (needs `id`).

    Returns
    -------
    set of int
        Ids of the visible, non-deleted documents.
    """
    with get_connection() as connection:
        id_rows = connection.execute(
            f"SELECT d.id FROM knowledge.documents d WHERE {VISIBLE_TO_USER}", {"user_id": user["id"]}
        ).fetchall()
    return {id_row["id"] for id_row in id_rows}


def get_allowed_document(user: dict, document_id: int) -> dict | None:
    """Fetch one document by id, only if the user may see it (permission filter in the SQL query).

    Parameters
    ----------
    user : dict
        The account (needs `id`).
    document_id : int
        Id of the requested document.

    Returns
    -------
    dict or None
        The document, or None if it does not exist, was deleted or the user may not see it.
    """
    with get_connection() as connection:
        return connection.execute(
            f"SELECT {DOCUMENT_COLUMNS} {DOCUMENT_JOINS} WHERE d.id = %(document_id)s AND {VISIBLE_TO_USER}",
            {"user_id": user["id"], "document_id": document_id},
        ).fetchone()


def delete_document(document_id: int) -> bool:
    """Mark a document as deleted, so it is never sent to the LLM or shown again.

    The row is kept so that saved answers citing it keep valid keys (and are then hidden).

    Parameters
    ----------
    document_id : int
        Id of the document to delete.

    Returns
    -------
    bool
        True if an active document was deleted.
    """
    with get_connection() as connection:
        return connection.execute(
            "UPDATE knowledge.documents SET deleted_at = now() WHERE id = %s AND deleted_at IS NULL", (document_id,)
        ).rowcount > 0
