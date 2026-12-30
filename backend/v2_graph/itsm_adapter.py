from __future__ import annotations

from typing import Any

import httpx

from config.settings import settings


class JiraTicketAdapter:
    """Phase 4 Jira Service Management TicketPort adapter."""

    adapter_id = "jira"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        email: str | None = None,
        api_token: str | None = None,
        project_key: str | None = None,
    ) -> None:
        self.base_url = (base_url if base_url is not None else settings.jira_base_url).strip().rstrip("/")
        self.email = email if email is not None else settings.jira_email
        self.api_token = api_token if api_token is not None else settings.jira_api_token
        self.project_key = project_key if project_key is not None else settings.jira_project_key

    def is_configured(self) -> bool:
        return bool(self.base_url and self.email and self.api_token and self.project_key)

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "name": "Jira Service Management",
            "status": "active" if self.is_configured() else "ready_unconfigured",
            "configured": self.is_configured(),
            "phase": "Phase 4",
            "project_key": self.project_key,
        }

    def create_issue(
        self,
        *,
        thread_id: str,
        title: str,
        summary: str,
        priority: str = "High",
        client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured():
            return {"status": "unconfigured", "adapter_id": self.adapter_id, "ticket_code": None, "error": "jira_not_configured"}
        body = {
            "fields": {
                "project": {"key": self.project_key},
                "summary": title[:200],
                "description": f"[AgenticOps thread={thread_id}]\n\n{summary}",
                "issuetype": {"name": "Task"},
                "priority": {"name": priority.capitalize()},
                "labels": ["agenticops", "netops-v2"],
            }
        }
        own_client = client is None
        http = client or httpx.Client(timeout=15.0)
        try:
            resp = http.post(
                f"{self.base_url}/rest/api/2/issue",
                auth=(self.email, self.api_token),
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
            key = str(data.get("key") or "")
            return {
                "status": "created",
                "adapter_id": self.adapter_id,
                "ticket_code": key,
                "url": f"{self.base_url}/browse/{key}" if key else None,
            }
        except Exception as exc:
            return {"status": "error", "adapter_id": self.adapter_id, "error": str(exc)[:240]}
        finally:
            if own_client:
                http.close()


class ServiceNowTicketAdapter:
    """Phase 4 ServiceNow Incident TicketPort adapter."""

    adapter_id = "servicenow"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self.base_url = (base_url if base_url is not None else settings.servicenow_base_url).strip().rstrip("/")
        self.username = username if username is not None else settings.servicenow_username
        self.password = password if password is not None else settings.servicenow_password

    def is_configured(self) -> bool:
        return bool(self.base_url and self.username and self.password)

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "name": "ServiceNow ITSM",
            "status": "active" if self.is_configured() else "ready_unconfigured",
            "configured": self.is_configured(),
            "phase": "Phase 4",
        }

    def create_incident(
        self,
        *,
        thread_id: str,
        title: str,
        summary: str,
        client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured():
            return {"status": "unconfigured", "adapter_id": self.adapter_id, "ticket_code": None, "error": "servicenow_not_configured"}
        body = {
            "short_description": title[:160],
            "description": f"[AgenticOps thread={thread_id}]\n\n{summary}",
            "category": "network",
        }
        own_client = client is None
        http = client or httpx.Client(timeout=15.0)
        try:
            resp = http.post(
                f"{self.base_url}/api/now/table/incident",
                auth=(self.username, self.password),
                json=body,
            )
            resp.raise_for_status()
            result = (resp.json() or {}).get("result") or {}
            number = str(result.get("number") or "")
            return {
                "status": "created",
                "adapter_id": self.adapter_id,
                "ticket_code": number,
                "sys_id": result.get("sys_id"),
            }
        except Exception as exc:
            return {"status": "error", "adapter_id": self.adapter_id, "error": str(exc)[:240]}
        finally:
            if own_client:
                http.close()


class NetBoxBranchingGate:
    """Phase 4 gate for NetBox intent branching before write changes."""

    def describe(self) -> dict[str, Any]:
        return {
            "enabled": bool(settings.netbox_branching_enabled),
            "mode": "branch_then_merge_gate" if settings.netbox_branching_enabled else "read_only_default",
            "phase": "Phase 4",
        }

    def require_branch_for_change(self, *, plan_hash: str) -> dict[str, Any]:
        if not settings.netbox_branching_enabled:
            return {
                "allowed": False,
                "reason": "netbox_branching_disabled_read_only",
                "branch_name": None,
            }
        return {
            "allowed": True,
            "reason": "branch_prepared_pending_merge_approval",
            "branch_name": f"agenticops-{plan_hash[:12]}",
        }
