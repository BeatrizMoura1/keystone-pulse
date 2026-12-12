import base64

from tests.conftest import EMPLOYEE_PLATFORM, EMPLOYEE_SUPPORT, KNOWLEDGE_ADMIN, MANAGER_PLATFORM, ask, headers_for

UPLOADED_FILE_NAME = "Mindfulness_Sessions.txt"
UPLOADED_DOCUMENT_NAME = "Mindfulness Sessions"
UPLOADED_TEXT = b"Free guided mindfulness sessions run every Wednesday at 13:00 in room 1.10, for 20 minutes."
PLATFORM_TEAM_AUDIENCE = "team:1"
ENGINEERING_DEPARTMENT_AUDIENCE = "department:1"


def upload(client, file_name: str, file_bytes: bytes, audience: str, user_id: str = KNOWLEDGE_ADMIN):
    """Upload a document through the admin API, base64-encoded as TeamPulse sends it.

    Parameters
    ----------
    client : TestClient
        The test client.
    file_name : str
        Name of the uploaded file.
    file_bytes : bytes
        File content.
    audience : str
        "everyone", "department:<id>" or "team:<id>".
    user_id : str, optional
        Account doing the upload (the Knowledge admin by default).

    Returns
    -------
    httpx.Response
        The API response.
    """
    return client.post(
        "/api/v1/admin/documents", headers=headers_for(user_id),
        json={"file_name": file_name, "content_base64": base64.b64encode(file_bytes).decode(), "audience": audience},
    )


def test_uploaded_document_is_searchable_right_away(client, citing_llm):
    """A document uploaded for everyone reaches the next employee prompt and is cited (M5)."""
    upload_response = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, "everyone")

    answer = ask(client, EMPLOYEE_SUPPORT, "Are there mindfulness sessions?").json()

    assert upload_response.status_code == 200
    assert upload_response.json() == {"id": upload_response.json()["id"], "name": UPLOADED_DOCUMENT_NAME,
                                      "audience": "Everyone"}
    assert "every Wednesday at 13:00" in citing_llm[0]
    assert UPLOADED_DOCUMENT_NAME in [source["name"] for source in answer["sources"]]


def test_document_for_a_team_reaches_only_that_team(client, citing_llm):
    """A document for the Platform team reaches a Platform employee and its Manager, not Customer Support (M3)."""
    upload_response = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, PLATFORM_TEAM_AUDIENCE)

    for user_id in (EMPLOYEE_PLATFORM, MANAGER_PLATFORM, EMPLOYEE_SUPPORT):
        ask(client, user_id, "Are there mindfulness sessions?")

    assert upload_response.json()["audience"] == "Platform team"
    assert "every Wednesday at 13:00" in citing_llm[0]
    assert "every Wednesday at 13:00" in citing_llm[1]
    assert "every Wednesday at 13:00" not in citing_llm[2]


def test_document_for_a_department_reaches_only_that_department(client, citing_llm):
    """A document for Engineering reaches a Platform employee, not Customer Support (M3)."""
    upload_response = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, ENGINEERING_DEPARTMENT_AUDIENCE)

    ask(client, EMPLOYEE_PLATFORM, "Are there mindfulness sessions?")
    ask(client, EMPLOYEE_SUPPORT, "Are there mindfulness sessions?")

    assert upload_response.json()["audience"] == "Engineering department"
    assert "every Wednesday at 13:00" in citing_llm[0]
    assert "every Wednesday at 13:00" not in citing_llm[1]


def test_deleted_document_never_reaches_the_prompt(client, citing_llm):
    """After deletion a document is in neither the admin's nor the employee's prompt, list or panel (M5)."""
    document_id = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, "everyone").json()["id"]

    delete_response = client.delete(f"/api/v1/admin/documents/{document_id}", headers=headers_for(KNOWLEDGE_ADMIN))
    ask(client, KNOWLEDGE_ADMIN, "Are there mindfulness sessions?")
    listed_names = [
        document["name"]
        for document in client.get("/api/v1/admin/documents", headers=headers_for(KNOWLEDGE_ADMIN)).json()["documents"]
    ]
    ask(client, EMPLOYEE_PLATFORM, "Are there mindfulness sessions?")

    assert delete_response.status_code == 200
    assert "every Wednesday at 13:00" not in citing_llm[0]
    assert "every Wednesday at 13:00" not in citing_llm[1]
    assert UPLOADED_DOCUMENT_NAME not in listed_names
    for user_id in (KNOWLEDGE_ADMIN, EMPLOYEE_PLATFORM):
        assert client.get(f"/api/v1/documents/{document_id}", headers=headers_for(user_id)).status_code == 404


def test_deleting_twice_returns_404(client):
    """Deleting an already deleted document returns 404."""
    document_id = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, "everyone").json()["id"]
    client.delete(f"/api/v1/admin/documents/{document_id}", headers=headers_for(KNOWLEDGE_ADMIN))

    response = client.delete(f"/api/v1/admin/documents/{document_id}", headers=headers_for(KNOWLEDGE_ADMIN))

    assert response.status_code == 404


def test_deleted_document_name_can_be_uploaded_again(client, citing_llm):
    """A deleted document's name can be reused, and only the new text reaches the prompt."""
    first_id = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, "everyone").json()["id"]
    client.delete(f"/api/v1/admin/documents/{first_id}", headers=headers_for(KNOWLEDGE_ADMIN))

    second_response = upload(client, UPLOADED_FILE_NAME, b"Mindfulness sessions now run every Friday at 12:30.", "everyone")
    ask(client, EMPLOYEE_PLATFORM, "When are the mindfulness sessions?")

    assert second_response.status_code == 200
    assert second_response.json()["id"] != first_id
    assert "every Friday at 12:30" in citing_llm[0]
    assert "every Wednesday at 13:00" not in citing_llm[0]


def test_unsupported_file_type_is_rejected(client):
    """An upload that is not .txt, .md or .pdf is rejected with a readable message."""
    response = upload(client, "photo.png", b"not a document", "everyone")

    assert response.status_code == 400
    assert "Unsupported file type" in response.json()["detail"]


def test_empty_file_is_rejected(client):
    """An upload with no extractable text is rejected with a readable message."""
    response = upload(client, "Empty.txt", b"", "everyone")

    assert response.status_code == 400
    assert "No text could be extracted" in response.json()["detail"]


def test_broken_pdf_is_rejected(client):
    """A file named .pdf that is not a PDF is rejected with a readable message, not a server error."""
    response = upload(client, "Broken.pdf", b"not really a pdf", "everyone")

    assert response.status_code == 400
    assert "No text could be extracted" in response.json()["detail"]


def test_invalid_base64_is_rejected(client):
    """Content that is not valid base64 is rejected with a readable message."""
    response = client.post(
        "/api/v1/admin/documents", headers=headers_for(KNOWLEDGE_ADMIN),
        json={"file_name": UPLOADED_FILE_NAME, "content_base64": "%%%not-base64", "audience": "everyone"},
    )

    assert response.status_code == 400
    assert "could not be read" in response.json()["detail"]


def test_unknown_audience_is_rejected(client):
    """An upload for a department or team that does not exist is rejected."""
    for audience in ("team:999", "department:999", "project:A", "team:abc"):
        response = upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, audience)

        assert response.status_code == 400
        assert "Unknown audience" in response.json()["detail"]


def test_admin_list_shows_audiences_with_everyone_first(client):
    """The admin list has the 6 wellbeing sample documents and offers everyone, the departments and the teams."""
    listing = client.get("/api/v1/admin/documents", headers=headers_for(KNOWLEDGE_ADMIN)).json()

    assert [audience["value"] for audience in listing["audiences"]] == [
        "everyone", "department:1", "department:2", "department:3", "team:1", "team:2", "team:3", "team:4",
    ]
    assert listing["audiences"][4]["label"] == "Platform team (Engineering)"
    assert len(listing["documents"]) == 6
    audience_by_name = {document["name"]: document["audience"] for document in listing["documents"]}
    assert audience_by_name["Product Team Launch Recovery Plan CONFIDENTIAL"] == "Product team"
    assert audience_by_name["Platform Team Working Agreement"] == "Platform team"
    assert audience_by_name["Engineering On-call Rest and Recovery Guide"] == "Engineering department"
    assert audience_by_name["Wellbeing Support Guide"] == "Everyone"


def test_non_admins_cannot_upload_or_delete(client):
    """Employees and Managers get 403 on document upload and delete (M4)."""
    for user_id in (EMPLOYEE_PLATFORM, MANAGER_PLATFORM):
        assert upload(client, UPLOADED_FILE_NAME, UPLOADED_TEXT, "everyone", user_id).status_code == 403
        assert client.delete("/api/v1/admin/documents/1", headers=headers_for(user_id)).status_code == 403
