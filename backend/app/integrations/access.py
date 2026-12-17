"""
Why a cloud account refused Heliox, and what to change (HLX-080).

Each check runs the calls a sync makes. When the cloud refuses one, the answer names the missing
permission and where to grant it, so that an administrator can act on it without reading our code.
PERMISSIONS is all that Heliox needs; the setup guides in docs/integrations list the same, which a test checks.
"""

import re
from typing import Any, Dict, Optional

from app.integrations.base import IntegrationHealthStatus

PERMISSIONS = {
    "aws": ("ce:GetCostAndUsage",),
    "gcp": ("bigquery.jobs.create", "bigquery.tables.getData"),
    "azure": ("Microsoft.CostManagement/query/action", "Microsoft.CostManagement/query/read"),
}


def unhealthy(message: str, missing: Optional[str] = None, **details: Any) -> Dict[str, Any]:
    if missing:
        details["missing_permission"] = missing
    return {"status": IntegrationHealthStatus.UNHEALTHY.value, "message": message, "details": details}


def explain_aws(code: str, text: str, arn: Optional[str]) -> Dict[str, Any]:
    """`arn` is known once AWS has accepted the key."""
    if code in ("InvalidClientTokenId", "UnrecognizedClientException"):
        return _refused_key("AWS doesn't know this access key ID. Check it, or create a new key.", code)
    if code == "SignatureDoesNotMatch":
        return _refused_key("The secret access key doesn't belong to this access key ID. Enter it again.", code)
    if code in ("ExpiredToken", "ExpiredTokenException"):
        return _refused_key("This AWS key has expired. Create a new one.", code)
    found = dict(credentials_valid=arn is not None, api_reachable=True, error_code=code, caller_arn=arn)
    if code in ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation"):
        if "not enabled for cost explorer" in text.lower():
            return unhealthy(
                "Cost Explorer isn't turned on in this AWS account. Open Cost Explorer once in the AWS console; "
                "the first data appears after about 24 hours.",
                **found,
            )
        action = re.search(r"not authorized to perform: ([\w-]+:\w+)", text)
        missing = action.group(1) if action else PERMISSIONS["aws"][0]
        who = arn or "this user"
        # A rule above the user: attaching a policy to the user wouldn't help
        if re.search(r"explicit deny|no (service|resource) control policy|no permissions boundary", text):
            return unhealthy(
                f"A policy in AWS forbids {missing} for {who}. Ask your AWS administrator to allow it.",
                missing,
                **found,
            )
        return unhealthy(f"AWS accepted the key, but {who} needs the permission {missing}.", missing, **found)
    return unhealthy(f"AWS API error: {text}", error_message=text, **found)


def _refused_key(message: str, code: str) -> Dict[str, Any]:
    return unhealthy(message, credentials_valid=False, api_reachable=True, error_code=code)


def explain_gcp(text: str, **found: Any) -> Dict[str, Any]:
    """Google refused the query. Its answer often, but not always, names the permission."""
    project, dataset, account = found["project_id"], found["dataset"], found["service_account"]
    found["credentials_valid"] = True
    if "has not been used in project" in text or "it is disabled" in text:
        return unhealthy(f"The BigQuery API is turned off in project {project}. Turn it on in the console.", **found)
    if "quota" in text.lower():
        return unhealthy("Google's query limit for this project is used up. Try again later.", **found)
    named = re.search(r"\bbigquery\.\w+\.\w+", text)
    if named:
        missing = named.group(0)
    elif re.search(r"Access Denied: (Table|Dataset)|permission to query table", text):
        missing = "bigquery.tables.getData"
    else:
        missing = "bigquery.jobs.create"
    if missing.startswith("bigquery.jobs."):
        role, place = "BigQuery Job User", f"project {project}"
    else:
        role, place = "BigQuery Data Viewer", f"dataset {dataset}"
    return unhealthy(
        f"The service account lacks the permission {missing}. Give {account} the role {role} on the {place}.",
        missing,
        **found,
    )


def explain_azure_token(text: str) -> Dict[str, Any]:
    """Azure gave no token. Its codes: https://learn.microsoft.com/entra/identity-platform/reference-error-codes"""
    for code, message in (
        ("AADSTS7000215", "The client secret is wrong. Enter the secret's value, not its ID."),
        ("AADSTS7000222", "The client secret has expired. Create a new one under Certificates & secrets."),
        ("AADSTS700016", "Azure doesn't know this client ID in this tenant. Check both IDs."),
        ("AADSTS90002", "Azure doesn't know this tenant ID."),
    ):
        if re.search(rf"{code}\b", text):
            return unhealthy(message, credentials_valid=False, api_reachable=True, error_code=code)
    return unhealthy(
        "Azure didn't accept these credentials. Check the tenant ID, client ID and client secret.",
        credentials_valid=False,
    )


def explain_azure(subscription: str, text: str) -> Dict[str, Any]:
    named = re.search(r"perform action '([\w./*]+)'", text)
    missing = named.group(1) if named else " or ".join(PERMISSIONS["azure"])
    return unhealthy(
        f"The app registration lacks the permission {missing}. Give it the role Cost Management Reader on "
        f"subscription {subscription}.",
        missing,
        credentials_valid=True,
        api_reachable=True,
        subscription_id=subscription,
    )
