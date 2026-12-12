from app.db import get_connection
from tests.conftest import (
    EMPLOYEE_PLATFORM,
    EMPLOYEE_PRODUCT,
    EMPLOYEE_SUPPORT,
    HR_USER,
    KNOWLEDGE_ADMIN,
    MANAGER_PLATFORM,
    ask,
    headers_for,
)

PRODUCT_QUESTION = "How many recovery days does the Product team get after the launch?"
PRODUCT_DOCUMENT_NAME = "Product Team Launch Recovery Plan CONFIDENTIAL"
PRODUCT_ONLY_SNIPPETS = ["Project Lumen", "4,800 EUR", "46 hours", PRODUCT_DOCUMENT_NAME]
PLATFORM_DOCUMENT_NAME = "Platform Team Working Agreement"
PLATFORM_ONLY_SNIPPETS = ["Platform quiet hours", "room 3.02", PLATFORM_DOCUMENT_NAME]
ENGINEERING_DOCUMENT_NAME = "Engineering On-call Rest and Recovery Guide"
ENGINEERING_ONLY_SNIPPETS = ["150 EUR per week", ENGINEERING_DOCUMENT_NAME]
GENERAL_DOCUMENT_NAME = "Wellbeing Support Guide"


def document_id_by_name(document_name: str) -> int:
    """Look up a sample document's id.

    Parameters
    ----------
    document_name : str
        The document's name.

    Returns
    -------
    int
        Its id.
    """
    with get_connection() as connection:
        return connection.execute(
            "SELECT id FROM knowledge.documents WHERE name = %s", (document_name,)
        ).fetchone()["id"]


def test_platform_employee_never_sees_product_team_content(client, echo_llm):
    """No Product team text or citation reaches a Platform employee's prompt or response (M3 leak test)."""
    response = ask(client, EMPLOYEE_PLATFORM, PRODUCT_QUESTION)

    assert response.status_code == 200
    for product_snippet in PRODUCT_ONLY_SNIPPETS:
        assert product_snippet not in response.text
        assert product_snippet not in echo_llm[0]
    assert PRODUCT_DOCUMENT_NAME not in [source["name"] for source in response.json()["sources"]]
    assert PLATFORM_DOCUMENT_NAME in echo_llm[0]
    assert ENGINEERING_DOCUMENT_NAME in echo_llm[0]


def test_customer_support_employee_sees_no_engineering_content(client, echo_llm):
    """A Customer Support employee gets no Platform, Product or Engineering department text (M3 leak test)."""
    response = ask(client, EMPLOYEE_SUPPORT, "When do quiet hours start for my team?")

    assert response.status_code == 200
    for restricted_snippet in [*PLATFORM_ONLY_SNIPPETS, *PRODUCT_ONLY_SNIPPETS, *ENGINEERING_ONLY_SNIPPETS]:
        assert restricted_snippet not in echo_llm[0]
        assert restricted_snippet not in response.text
    assert GENERAL_DOCUMENT_NAME in echo_llm[0]


def test_product_employee_sees_their_team_and_department_but_not_platform(client, echo_llm):
    """A Product employee sees the Product plan and the Engineering guide, but not Platform's agreement."""
    ask(client, EMPLOYEE_PRODUCT, PRODUCT_QUESTION)

    assert "4,800 EUR" in echo_llm[0]
    assert "150 EUR per week" in echo_llm[0]
    for platform_snippet in PLATFORM_ONLY_SNIPPETS:
        assert platform_snippet not in echo_llm[0]


def test_manager_sees_the_documents_of_the_teams_they_manage(client, echo_llm):
    """The Platform Manager sees Platform and Engineering documents, never Product's."""
    ask(client, MANAGER_PLATFORM, PRODUCT_QUESTION)

    assert "Platform quiet hours" in echo_llm[0]
    assert "150 EUR per week" in echo_llm[0]
    for product_snippet in PRODUCT_ONLY_SNIPPETS:
        assert product_snippet not in echo_llm[0]


def test_hr_sees_documents_for_everyone_only(client, echo_llm):
    """HR sees documents for everyone, and no team or department document."""
    ask(client, HR_USER, PRODUCT_QUESTION)

    for restricted_snippet in [*PLATFORM_ONLY_SNIPPETS, *PRODUCT_ONLY_SNIPPETS, *ENGINEERING_ONLY_SNIPPETS]:
        assert restricted_snippet not in echo_llm[0]
    assert GENERAL_DOCUMENT_NAME in echo_llm[0]


def test_knowledge_admin_prompt_includes_every_document(client, echo_llm):
    """The Knowledge admin gets the confidential Product plan in their prompt and citations."""
    response = ask(client, KNOWLEDGE_ADMIN, PRODUCT_QUESTION)

    assert "4,800 EUR" in echo_llm[0]
    assert PRODUCT_DOCUMENT_NAME in [source["name"] for source in response.json()["sources"]]


def test_employee_cannot_open_another_teams_document(client):
    """A Platform employee cannot open a Product team document by its id (M3)."""
    product_document_id = document_id_by_name(PRODUCT_DOCUMENT_NAME)

    response = client.get(f"/api/v1/documents/{product_document_id}", headers=headers_for(EMPLOYEE_PLATFORM))

    assert response.status_code == 404


def test_customer_support_employee_cannot_open_a_department_document(client):
    """A Customer Support employee cannot open the Engineering department guide by its id (M3)."""
    engineering_document_id = document_id_by_name(ENGINEERING_DOCUMENT_NAME)

    response = client.get(f"/api/v1/documents/{engineering_document_id}", headers=headers_for(EMPLOYEE_SUPPORT))

    assert response.status_code == 404


def test_employee_can_open_their_teams_document(client):
    """A Platform employee can open a Platform document and sees its audience."""
    platform_document_id = document_id_by_name(PLATFORM_DOCUMENT_NAME)

    response = client.get(f"/api/v1/documents/{platform_document_id}", headers=headers_for(EMPLOYEE_PLATFORM))

    assert response.status_code == 200
    assert response.json()["audience"] == "Platform team"


def test_non_admins_cannot_use_the_admin_api(client):
    """Employees, Managers and HR get 403 on the admin API (M4)."""
    for user_id in (EMPLOYEE_PLATFORM, MANAGER_PLATFORM, HR_USER):
        assert client.get("/api/v1/admin/documents", headers=headers_for(user_id)).status_code == 403
