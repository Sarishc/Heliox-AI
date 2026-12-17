"""HLX-080: "Test connection" names the permission that is missing, and the guides list what the code uses."""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError
from botocore.exceptions import ClientError
from google.api_core.exceptions import Forbidden, NotFound
from google.auth.exceptions import RefreshError

from app.integrations.access import PERMISSIONS
from app.integrations.providers.aws_cost_explorer import AWSCostExplorerIntegration
from app.integrations.providers.azure_cost_management import AzureCostManagementIntegration
from app.integrations.providers.gcp_billing_bigquery import GCPBillingBigQueryIntegration

GUIDES = Path(__file__).resolve().parents[2] / "docs" / "integrations"
ARN = "arn:aws:iam::123456789012:user/heliox"
SUBSCRIPTIONS = ["aaaaaaaa-0000-0000-0000-000000000001", "bbbbbbbb-0000-0000-0000-000000000002"]


async def check_aws(*, sts=None, ce=None):
    """(answer, the AWS operations called)"""
    clients = {"sts": MagicMock(), "ce": MagicMock()}
    clients["sts"].get_caller_identity.return_value = {"Account": "123456789012", "Arn": ARN}
    clients["sts"].get_caller_identity.side_effect = sts
    clients["ce"].get_cost_and_usage.side_effect = ce
    integration = AWSCostExplorerIntegration(
        {"aws_access_key_id": "AKIA" + "X" * 16, "aws_secret_access_key": "s" * 40}
    )
    with patch("boto3.Session") as session:
        session.return_value.client.side_effect = lambda name, **_: clients[name]
        answer = await integration.health()
    return answer, {f"{name}:{call[0]}" for name, client in clients.items() for call in client.method_calls}


def aws_error(code, message="refused"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Operation")


async def test_aws_names_the_missing_action_and_who_needs_it():
    text = f"User: {ARN} is not authorized to perform: ce:GetCostAndUsage on resource: arn:aws:ce:us-east-1:1:/Get"
    answer, _ = await check_aws(ce=aws_error("AccessDeniedException", text))

    assert answer["status"] == "unhealthy"
    assert answer["message"] == f"AWS accepted the key, but {ARN} needs the permission ce:GetCostAndUsage."
    assert answer["details"]["missing_permission"] == "ce:GetCostAndUsage"
    assert answer["details"]["credentials_valid"] is True


@pytest.mark.parametrize(
    "where, code, text, says",
    [
        ("sts", "InvalidClientTokenId", "", "doesn't know this access key ID"),
        ("sts", "SignatureDoesNotMatch", "", "secret access key doesn't belong"),
        ("sts", "ExpiredToken", "", "has expired"),
        ("ce", "AccessDeniedException", "User not enabled for cost explorer access", "Cost Explorer isn't turned on"),
        (
            "ce",
            "AccessDeniedException",
            "is not authorized to perform: ce:GetCostAndUsage with an explicit deny in a service control policy",
            "A policy in AWS forbids ce:GetCostAndUsage",
        ),
        (
            "ce",
            "AccessDeniedException",
            "is not authorized to perform: ce:GetCostAndUsage because no service control policy allows the action",
            "A policy in AWS forbids ce:GetCostAndUsage",
        ),
        ("ce", "ThrottlingException", "Rate exceeded", "AWS API error: Rate exceeded"),
    ],
)
async def test_aws_tells_other_problems_apart(where, code, text, says):
    answer, _ = await check_aws(**{where: aws_error(code, text)})
    assert answer["status"] == "unhealthy"
    assert says in answer["message"]
    assert answer["details"]["credentials_valid"] is (where == "ce")


async def check_gcp(query=None, result=None):
    """(answer, the BigQuery calls made). `query` and `result` are the errors Google gives."""
    client = MagicMock()
    client.query.side_effect = query
    client.query.return_value.result.side_effect = result
    client.query.return_value.result.return_value = [(5,)]
    key = {
        "type": "service_account",
        "project_id": "my-project",
        "private_key_id": "1",
        "private_key": "k",
        "client_email": "heliox@my-project.iam.gserviceaccount.com",
    }
    integration = GCPBillingBigQueryIntegration(
        {"gcp_project_id": "my-project", "bigquery_dataset": "billing", "service_account_json": json.dumps(key)}
    )
    with patch.object(integration, "_get_bigquery_client", return_value=client):
        return await integration.health(), [call[0] for call in client.method_calls]


@pytest.mark.parametrize(
    "fails, missing, role",
    [
        ({"query": "User does not have bigquery.jobs.create permission"}, "bigquery.jobs.create", "BigQuery Job User"),
        ({"query": "Access Denied: Project my-project"}, "bigquery.jobs.create", "BigQuery Job User"),
        # Google can refuse the table already when the query starts
        (
            {"query": "Access Denied: Table my-project:billing.t: User does not have permission to query table"},
            "bigquery.tables.getData",
            "BigQuery Data Viewer",
        ),
        ({"result": "Access Denied: Dataset my-project:billing"}, "bigquery.tables.getData", "BigQuery Data Viewer"),
    ],
)
async def test_gcp_names_the_missing_permission_and_the_role(fails, missing, role):
    answer, _ = await check_gcp(**{call: Forbidden(text) for call, text in fails.items()})
    assert answer["status"] == "unhealthy"
    assert answer["details"]["missing_permission"] == missing
    assert answer["details"]["project_id"] == "my-project"
    assert missing in answer["message"] and f"the role {role} on the" in answer["message"]
    assert "heliox@my-project.iam.gserviceaccount.com" in answer["message"]


@pytest.mark.parametrize(
    "fails, says",
    [
        (
            {"result": NotFound("Not found: Dataset my-project:billing")},
            "Dataset 'billing' wasn't found in project 'my-project'",
        ),
        ({"result": NotFound("Not found: Table my-project:billing.t")}, "Table 'gcp_billing_export_v1' wasn't found"),
        ({"query": RefreshError("invalid_grant")}, "doesn't accept this service account key"),
        ({"query": Forbidden("Quota exceeded: too many queries")}, "query limit"),
        ({"query": Forbidden("BigQuery API has not been used in project 1 before")}, "API is turned off"),
    ],
)
async def test_gcp_tells_other_problems_apart(fails, says):
    answer, _ = await check_gcp(**fails)
    assert answer["status"] == "unhealthy"
    assert says in answer["message"]
    assert "missing_permission" not in answer["details"]


async def test_gcp_answers_healthy():
    answer, _ = await check_gcp()
    assert (answer["status"], answer["details"]["table_rows"]) == ("healthy", 5)


async def check_azure(answer=lambda sub: httpx.Response(200, json={}), token="t", token_error=None):
    asked = []

    def handle(request):
        asked.append((request.method, request.url.path))
        return answer(request.url.path.split("/")[2])

    integration = AzureCostManagementIntegration(
        {
            "azure_tenant_id": "a" * 36,
            "azure_client_id": "b" * 36,
            "azure_client_secret": "c" * 40,
            "subscription_ids": SUBSCRIPTIONS,
        }
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    path = "app.integrations.providers.azure_cost_management"
    with patch(f"{path}._get_access_token", return_value=token, side_effect=token_error):
        with patch(f"{path}.httpx.AsyncClient", return_value=client):
            return await integration.health(), asked


async def test_azure_names_the_permission_and_the_subscription_even_if_it_is_not_the_first():
    text = "The client 'x' does not have authorization to perform action 'Microsoft.CostManagement/query/action' over"

    def answer(subscription):
        if subscription == SUBSCRIPTIONS[0]:
            return httpx.Response(200, json={})
        return httpx.Response(403, json={"error": {"code": "AuthorizationFailed", "message": text}})

    result, asked = await check_azure(answer)
    assert len(asked) == 2
    assert result["status"] == "unhealthy"
    assert result["details"]["missing_permission"] == "Microsoft.CostManagement/query/action"
    assert f"role Cost Management Reader on subscription {SUBSCRIPTIONS[1]}" in result["message"]


async def test_azure_names_both_actions_when_azure_names_none():
    result, _ = await check_azure(lambda sub: httpx.Response(403, json={"error": {"code": "AuthorizationFailed"}}))
    assert result["details"]["missing_permission"] == " or ".join(PERMISSIONS["azure"])


async def test_azure_does_not_blame_the_role_for_a_subscription_that_is_turned_off():
    error = {"code": "SubscriptionNotRegistered", "message": "The subscription is disabled"}
    result, _ = await check_azure(lambda sub: httpx.Response(403, json={"error": error}))
    assert "The subscription is disabled" in result["message"]
    assert "missing_permission" not in result["details"]


@pytest.mark.parametrize(
    "code, says",
    [
        ("AADSTS7000215", "client secret is wrong"),
        ("AADSTS7000222", "client secret has expired"),
        ("AADSTS700016", "doesn't know this client ID"),
        ("AADSTS90002", "doesn't know this tenant ID"),
        ("AADSTS99999", "didn't accept these credentials"),
    ],
)
async def test_azure_explains_refused_credentials(code, says):
    result, asked = await check_azure(token_error=ClientAuthenticationError(f"{code}: some long text. Trace ID: 1"))
    assert not asked
    assert says in result["message"]
    assert result["details"]["credentials_valid"] is False


async def test_the_guides_ask_for_what_the_code_uses():
    """No less, or syncs fail; no more, or security teams refuse."""
    _, called = await check_aws()
    iam = {name.replace("_", "").lower() for name in called} - {"sts:getcalleridentity"}  # needs no permission
    assert iam == {name.lower() for name in PERMISSIONS["aws"]}

    policy = json.loads(re.search(r"```json\n(.*?)```", (GUIDES / "aws.md").read_text(), re.DOTALL).group(1))
    assert [s["Action"] for s in policy["Statement"]] == [list(PERMISSIONS["aws"])]

    roles = re.search(r"\| Role \|.*?\n\n", (GUIDES / "gcp.md").read_text(), re.DOTALL).group(0)
    assert set(re.findall(r"`(bigquery\.[\w.]+)`", roles)) == set(PERMISSIONS["gcp"])

    _, calls = await check_gcp()
    assert calls == ["query"]  # jobs.create and tables.getData; a lookup would need more

    _, asked = await check_azure()
    paths = {(method, path.split("/providers/")[1]) for method, path in asked}
    assert paths == {("POST", "Microsoft.CostManagement/query")}
    role = json.loads(re.search(r"```json\n(.*?)```", (GUIDES / "azure.md").read_text(), re.DOTALL).group(1))
    assert role["Actions"] == list(PERMISSIONS["azure"])
