"""Tests for Azure Cost Management integration."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.integrations.base import IntegrationProvider
from app.integrations.encryption import get_encryption
from app.integrations.providers.azure_cost_management import (
    AzureCostManagementIntegration,
    _map_azure_service_to_gpu_type,
)
from app.integrations.registry import integration_registry
from app.models.team import Team
from app.models.user import User


def test_azure_provider_registered():
    """Azure provider is registered in the integration registry."""
    assert integration_registry.get(IntegrationProvider.AZURE) is AzureCostManagementIntegration


def test_azure_validate_config_empty_raises():
    """Empty config raises IntegrationConfigError — schema discovery reads class attrs, never instantiates."""
    from app.integrations.base import IntegrationConfigError

    with pytest.raises(IntegrationConfigError):
        AzureCostManagementIntegration({})


def test_azure_validate_config_missing_required():
    """Missing required fields raise ValueError."""
    with pytest.raises(ValueError, match="Missing required field"):
        AzureCostManagementIntegration({"azure_tenant_id": "x"})


def test_azure_validate_config_invalid_subscription():
    """Invalid subscription ID format raises ValueError."""
    with pytest.raises(ValueError, match="subscription_ids"):
        AzureCostManagementIntegration(
            {
                "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "azure_client_secret": "a" * 40,
                "subscription_ids": [],
            }
        )


def test_azure_validate_config_valid():
    """Valid config passes validation."""
    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "a" * 40,
        "subscription_ids": ["ffffffff-0000-1111-2222-333333333333"],
    }
    integration = AzureCostManagementIntegration(config)
    assert integration.subscription_ids == ["ffffffff-0000-1111-2222-333333333333"]


def test_azure_validate_config_subscription_ids_string():
    """subscription_ids as comma-separated string is parsed."""
    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "a" * 40,
        "subscription_ids": "aaaaaaaa-0000-0000-0000-000000000001, bbbbbbbb-0000-0000-0000-000000000002",
    }
    integration = AzureCostManagementIntegration(config)
    assert len(integration.subscription_ids) == 2


def test_map_azure_service_to_gpu_type():
    """Service name maps to correct GPU type."""
    assert _map_azure_service_to_gpu_type("Virtual Machines") == "azure_vm"
    assert _map_azure_service_to_gpu_type("Azure Machine Learning") == "azure_ml"
    assert _map_azure_service_to_gpu_type("Container Service") == "azure_aks"
    assert _map_azure_service_to_gpu_type("Azure Batch") == "azure_batch"
    assert _map_azure_service_to_gpu_type("Storage") == "azure_other"
    assert _map_azure_service_to_gpu_type("") == "azure_other"


@pytest.mark.asyncio
async def test_azure_health_success():
    """Health check returns healthy when API succeeds."""
    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "a" * 40,
        "subscription_ids": ["ffffffff-0000-1111-2222-333333333333"],
    }

    with patch(
        "app.integrations.providers.azure_cost_management._get_access_token",
        return_value="mock-token",
    ):
        with patch("httpx.AsyncClient") as mock_client:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"properties": {"rows": [], "columns": []}}
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)

            integration = AzureCostManagementIntegration(config)
            result = await integration.health()

    assert result["status"] == "healthy"
    assert result["details"]["credentials_valid"] is True


@pytest.mark.asyncio
async def test_azure_health_401_unauthorized():
    """Health check returns unhealthy on 401."""
    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "a" * 40,
        "subscription_ids": ["ffffffff-0000-1111-2222-333333333333"],
    }

    with patch(
        "app.integrations.providers.azure_cost_management._get_access_token",
        return_value="mock-token",
    ):
        with patch("httpx.AsyncClient") as mock_client:
            mock_resp = MagicMock()
            mock_resp.status_code = 401
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)

            integration = AzureCostManagementIntegration(config)
            result = await integration.health()

    assert result["status"] == "unhealthy"
    assert "Invalid" in result["message"] or "credentials" in result["message"].lower()


def test_azure_get_display_config_masks_secrets():
    """Display config masks client secret."""
    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "a" * 40,
        "subscription_ids": ["ffffffff-0000-1111-2222-333333333333"],
    }
    integration = AzureCostManagementIntegration(config)
    safe = integration.get_display_config(config)
    assert safe["azure_client_secret"] == "***REDACTED***"
    assert safe["azure_tenant_id"] == config["azure_tenant_id"]


def test_azure_connection_encryption(db_session):
    """Azure config is encrypted when stored."""
    team = Team(name="Test")
    user = User(email="a@b.com", hashed_password="x", is_active=True)
    db_session.add_all([team, user])
    db_session.commit()
    db_session.refresh(team)

    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "my-secret-value",
        "subscription_ids": ["ffffffff-0000-1111-2222-333333333333"],
    }

    encryption = get_encryption()
    encrypted = encryption.encrypt_config(config)

    assert "my-secret-value" not in encrypted
    assert encrypted != config

    decrypted = encryption.decrypt_config(encrypted)
    assert decrypted["azure_client_secret"] == "my-secret-value"


def _sync_with_response(db_session, team_id, response):
    import asyncio

    config = {
        "azure_tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "azure_client_secret": "a" * 40,
        "subscription_ids": ["ffffffff-0000-1111-2222-333333333333"],
    }
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = response
    with (
        patch(
            "app.integrations.providers.azure_cost_management.get_db",
            return_value=iter([db_session]),
        ),
        patch(
            "app.integrations.providers.azure_cost_management._get_access_token",
            return_value="mock-token",
        ),
        patch("httpx.AsyncClient") as mock_httpx,
    ):
        mock_httpx.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)
        return asyncio.run(AzureCostManagementIntegration(config).sync(team_id=str(team_id)))


def test_azure_sync_reads_documented_response_by_column_name(db_session):
    """HLX-029: Azure returns the aggregation first and a Currency column last
    (Cost, UsageDate, ServiceName, Currency). Reading row[-1] as the cost saw "USD" and dropped
    every row; the parser must find each value by its column name."""
    from datetime import date
    from decimal import Decimal

    from app.models.cost import CostSnapshot

    team = Team(name="Azure Parse")
    db_session.add(team)
    db_session.commit()
    response = {
        "properties": {
            "columns": [
                {"name": "Cost", "type": "Number"},
                {"name": "UsageDate", "type": "Number"},
                {"name": "ServiceName", "type": "String"},
                {"name": "Currency", "type": "String"},
            ],
            "rows": [
                [125.5, 20260401, "Virtual Machines", "USD"],
                [42.0, 20260401, "Azure Machine Learning", "USD"],
                [10.25, 20260402, "Virtual Machines", "USD"],
                [0.0, 20260402, "Storage", "USD"],
            ],
        }
    }

    team_id = team.id
    result = _sync_with_response(db_session, team_id, response)

    rows = {
        (r.date, r.gpu_type): r.cost_usd for r in db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team_id)
    }
    assert rows == {
        (date(2026, 4, 1), "azure_vm"): Decimal("125.50"),
        (date(2026, 4, 1), "azure_ml"): Decimal("42.00"),
        (date(2026, 4, 2), "azure_vm"): Decimal("10.25"),
    }
    assert result["records_saved"] == 3
    assert result["records_skipped"] == 1  # the zero-cost row
    assert result["errors"] == []


def test_azure_sync_refuses_to_book_non_usd_amounts_as_dollars(db_session):
    from app.models.cost import CostSnapshot

    team = Team(name="Azure Currency")
    db_session.add(team)
    db_session.commit()
    response = {
        "properties": {
            "columns": [
                {"name": "PreTaxCost", "type": "Number"},
                {"name": "UsageDate", "type": "Number"},
                {"name": "ServiceName", "type": "String"},
                {"name": "Currency", "type": "String"},
            ],
            "rows": [[100.0, 20260401, "Virtual Machines", "EUR"]],
        }
    }

    team_id = team.id
    result = _sync_with_response(db_session, team_id, response)

    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team_id).count() == 0
    assert result["records_saved"] == 0
    assert any("EUR" in e for e in result["errors"])


def test_azure_sync_prefers_cost_usd_column_when_present(db_session):
    from decimal import Decimal

    from app.models.cost import CostSnapshot

    team = Team(name="Azure CostUSD")
    db_session.add(team)
    db_session.commit()
    response = {
        "properties": {
            "columns": [
                {"name": "Cost", "type": "Number"},
                {"name": "CostUSD", "type": "Number"},
                {"name": "UsageDate", "type": "Number"},
                {"name": "ServiceName", "type": "String"},
                {"name": "Currency", "type": "String"},
            ],
            "rows": [[92.0, 100.0, 20260401, "Virtual Machines", "EUR"]],
        }
    }

    team_id = team.id
    _sync_with_response(db_session, team_id, response)

    snap = db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team_id).one()
    assert snap.cost_usd == Decimal("100.00")


def test_azure_sync_mixed_currencies_keep_usd_rows_with_one_error(db_session):
    from app.models.cost import CostSnapshot

    team = Team(name="Azure Mixed")
    db_session.add(team)
    db_session.commit()
    response = {
        "properties": {
            "columns": [
                {"name": "Cost", "type": "Number"},
                {"name": "UsageDate", "type": "Number"},
                {"name": "ServiceName", "type": "String"},
                {"name": "Currency", "type": "String"},
            ],
            "rows": [
                [10.0, 20260401, "Virtual Machines", "USD"],
                [20.0, 20260402, "Virtual Machines", "EUR"],
                [30.0, 20260403, "Virtual Machines", "EUR"],
            ],
        }
    }
    team_id = team.id
    result = _sync_with_response(db_session, team_id, response)

    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team_id).count() == 1
    assert result["records_saved"] == 1
    assert result["records_skipped"] == 2
    assert len([e for e in result["errors"] if "EUR" in e]) == 1


def test_azure_sync_without_a_cost_column_reports_an_error(db_session):
    team = Team(name="Azure NoCost")
    db_session.add(team)
    db_session.commit()
    response = {
        "properties": {
            "columns": [{"name": "UsageDate", "type": "Number"}, {"name": "ServiceName", "type": "String"}],
            "rows": [[20260401, "Virtual Machines"]],
        }
    }
    team_id = team.id
    result = _sync_with_response(db_session, team_id, response)

    assert result["records_saved"] == 0
    assert any("no cost column" in e for e in result["errors"])
