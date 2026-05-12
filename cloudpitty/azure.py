from __future__ import annotations

import logging
import re
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from azure.mgmt.compute import ComputeManagementClient
from azure.mgmt.network import NetworkManagementClient
from azure.mgmt.resource import ResourceManagementClient
from azure.mgmt.subscription import SubscriptionClient

from .auth import AzureAuthService

logger = logging.getLogger(__name__)

VM_IMAGE_CATALOG = [
    {"label": "Ubuntu 24.04 LTS", "publisher": "Canonical", "offer": "ubuntu-24_04-lts", "sku": "server", "version": "latest", "os_type": "Linux"},
    {"label": "Ubuntu 22.04 LTS", "publisher": "Canonical", "offer": "0001-com-ubuntu-server-jammy", "sku": "22_04-lts", "version": "latest", "os_type": "Linux"},
    {"label": "RHEL 9", "publisher": "RedHat", "offer": "RHEL", "sku": "9-lvm-gen2", "version": "latest", "os_type": "Linux"},
    {"label": "RHEL 8", "publisher": "RedHat", "offer": "RHEL", "sku": "8-lvm-gen2", "version": "latest", "os_type": "Linux"},
    {"label": "SLES 15 SP5", "publisher": "SUSE", "offer": "sles-15-sp5", "sku": "gen2", "version": "latest", "os_type": "Linux"},
    {"label": "Windows Server 2022", "publisher": "MicrosoftWindowsServer", "offer": "WindowsServer", "sku": "2022-datacenter-g2", "version": "latest", "os_type": "Windows"},
    {"label": "Windows 11 Enterprise", "publisher": "MicrosoftWindowsDesktop", "offer": "windows-11", "sku": "win11-23h2-ent", "version": "latest", "os_type": "Windows"},
]

VM_SKU_CATALOG = [
    {"label": "B1s (1 vCPU, 1 GiB)", "value": "Standard_B1s"},
    {"label": "B2s (2 vCPU, 4 GiB)", "value": "Standard_B2s"},
    {"label": "B2ms (2 vCPU, 8 GiB)", "value": "Standard_B2ms"},
    {"label": "B4ms (4 vCPU, 16 GiB)", "value": "Standard_B4ms"},
    {"label": "D2s v5 (2 vCPU, 8 GiB)", "value": "Standard_D2s_v5"},
    {"label": "D4s v5 (4 vCPU, 16 GiB)", "value": "Standard_D4s_v5"},
    {"label": "D8s v5 (8 vCPU, 32 GiB)", "value": "Standard_D8s_v5"},
    {"label": "E2s v5 (2 vCPU, 16 GiB)", "value": "Standard_E2s_v5"},
    {"label": "E4s v5 (4 vCPU, 32 GiB)", "value": "Standard_E4s_v5"},
    {"label": "F2s v2 (2 vCPU, 4 GiB)", "value": "Standard_F2s_v2"},
    {"label": "F4s v2 (4 vCPU, 8 GiB)", "value": "Standard_F4s_v2"},
]


class AzureOperationError(RuntimeError):
    pass


@dataclass(frozen=True)
class SubscriptionRecord:
    id: str
    name: str


@dataclass(frozen=True)
class TenantRecord:
    id: str
    name: str

    @property
    def label(self) -> str:
        if self.name and self.name != self.id:
            return f"{self.name} ({self.id})"
        return self.id


@dataclass(frozen=True)
class ResourceGroupRecord:
    name: str
    location: str


@dataclass(frozen=True)
class VMRecord:
    name: str
    location: str
    vm_size: str
    os_type: str
    provisioning_state: str
    power_state: str
    id: str = ""
    resource_group: str = ""
    private_ip: str = ""
    public_ip: str = ""
    vnet_subnet: str = ""
    uptime: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

class AzureResourceService:
    def __init__(self, auth_service: AzureAuthService) -> None:
        self.auth_service = auth_service
        self._deployments: dict[str, dict] = {}

    def list_tenants(self) -> list[TenantRecord]:
        client = SubscriptionClient(self.auth_service.get_sdk_credential())
        tenants = [
            TenantRecord(
                id=tenant.tenant_id,
                name=self._tenant_name(tenant),
            )
            for tenant in client.tenants.list()
        ]
        return sorted(tenants, key=lambda item: item.name.lower())

    def list_subscriptions(self, tenant_id: str | None = None) -> list[SubscriptionRecord]:
        client = SubscriptionClient(self.auth_service.get_sdk_credential(tenant_id=tenant_id))
        subscriptions = [
            SubscriptionRecord(
                id=subscription.subscription_id,
                name=subscription.display_name or subscription.subscription_id,
            )
            for subscription in client.subscriptions.list()
        ]
        return sorted(subscriptions, key=lambda item: item.name.lower())

    def list_resource_groups(self, subscription_id: str, tenant_id: str | None = None) -> list[ResourceGroupRecord]:
        client = ResourceManagementClient(self.auth_service.get_sdk_credential(tenant_id=tenant_id), subscription_id)
        resource_groups = [
            ResourceGroupRecord(
                name=group.name,
                location=group.location or "unknown",
            )
            for group in client.resource_groups.list()
        ]
        return sorted(resource_groups, key=lambda item: item.name.lower())

    def list_vms(self, subscription_id: str, resource_group: str, tenant_id: str | None = None) -> list[VMRecord]:
        credential = self.auth_service.get_sdk_credential(tenant_id=tenant_id)
        compute = ComputeManagementClient(credential, subscription_id)
        network = NetworkManagementClient(credential, subscription_id)
        records: list[VMRecord] = []
        for vm in compute.virtual_machines.list(resource_group_name=resource_group):
            instance_view = compute.virtual_machines.instance_view(resource_group, vm.name)
            vm_size = ""
            if vm.hardware_profile and vm.hardware_profile.vm_size:
                vm_size = str(vm.hardware_profile.vm_size)

            os_type = "unknown"
            if vm.storage_profile and vm.storage_profile.os_disk and vm.storage_profile.os_disk.os_type:
                os_type = str(vm.storage_profile.os_disk.os_type)

            provisioning_state = self._extract_status(instance_view.statuses, "ProvisioningState/")
            power_state = self._extract_status(instance_view.statuses, "PowerState/")

            net_info = self._extract_network_info(vm, network)

            records.append(
                VMRecord(
                    name=vm.name,
                    id=vm.id or "",
                    resource_group=resource_group,
                    location=vm.location or "unknown",
                    vm_size=vm_size or "unknown",
                    os_type=os_type,
                    provisioning_state=provisioning_state,
                    power_state=power_state,
                    private_ip=net_info.get("private_ip", ""),
                    public_ip=net_info.get("public_ip", ""),
                    vnet_subnet=net_info.get("vnet_subnet", ""),
                )
            )

        return sorted(records, key=lambda item: item.name.lower())

    def run_vm_action(
        self,
        tenant_id: str | None,
        subscription_id: str,
        resource_group: str,
        vm_name: str,
        action: str,
    ) -> VMRecord:
        client = ComputeManagementClient(self.auth_service.get_sdk_credential(tenant_id=tenant_id), subscription_id)
        if action == "start":
            client.virtual_machines.begin_start(resource_group, vm_name).result()
        elif action == "stop":
            client.virtual_machines.begin_deallocate(resource_group, vm_name).result()
        elif action == "restart":
            client.virtual_machines.begin_restart(resource_group, vm_name).result()
        elif action != "refresh":
            raise AzureOperationError(f"Unsupported VM action: {action}")

        return self.get_vm(subscription_id, resource_group, vm_name, tenant_id=tenant_id)

    def get_resource_group_location(
        self, subscription_id: str, resource_group: str, tenant_id: str | None = None
    ) -> str:
        client = ResourceManagementClient(
            self.auth_service.get_sdk_credential(tenant_id=tenant_id), subscription_id
        )
        rg = client.resource_groups.get(resource_group)
        return rg.location or "eastus"

    def list_vnets_and_subnets(
        self, subscription_id: str, resource_group: str, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        credential = self.auth_service.get_sdk_credential(tenant_id=tenant_id)
        network = NetworkManagementClient(credential, subscription_id)
        results: list[dict[str, Any]] = []
        for vnet in network.virtual_networks.list(resource_group):
            subnets = []
            if vnet.subnets:
                for subnet in vnet.subnets:
                    subnets.append({"name": subnet.name, "id": subnet.id})
            results.append({"name": vnet.name, "subnets": subnets})
        return results

    def create_vm(
        self,
        tenant_id: str | None,
        subscription_id: str,
        resource_group: str,
        location: str,
        vm_name: str,
        vm_size: str,
        image: dict,
        subnet_id: str,
        public_ip: bool,
        admin_username: str,
        admin_password: str,
        vm_generation: str,
    ) -> str:
        deploy_id = str(uuid.uuid4())
        self._deployments[deploy_id] = {
            "id": deploy_id,
            "vm_name": vm_name,
            "resource_group": resource_group,
            "status": "queued",
            "message": "",
            "created_at": datetime.now().isoformat(),
            "error": None,
        }

        thread = threading.Thread(
            target=self._run_create_vm,
            args=(
                deploy_id, tenant_id, subscription_id, resource_group,
                location, vm_name, vm_size, image, subnet_id, public_ip,
                admin_username, admin_password, vm_generation,
            ),
            daemon=True,
        )
        thread.start()
        return deploy_id

    def _run_create_vm(
        self,
        deploy_id: str,
        tenant_id: str | None,
        subscription_id: str,
        resource_group: str,
        location: str,
        vm_name: str,
        vm_size: str,
        image: dict,
        subnet_id: str,
        public_ip: bool,
        admin_username: str,
        admin_password: str,
        vm_generation: str,
    ) -> None:
        try:
            credential = self.auth_service.get_sdk_credential(tenant_id=tenant_id)
            network_client = NetworkManagementClient(credential, subscription_id)
            compute_client = ComputeManagementClient(credential, subscription_id)

            pip_id = None
            if public_ip:
                self._deployments[deploy_id]["status"] = "provisioning_ip"
                self._deployments[deploy_id]["message"] = "Creating public IP..."
                pip_name = f"{vm_name}-pip"
                pip_poller = network_client.public_ip_addresses.begin_create_or_update(
                    resource_group,
                    pip_name,
                    {
                        "location": location,
                        "sku": {"name": "Standard"},
                        "public_ip_allocation_method": "Static",
                    },
                )
                pip_result = pip_poller.result()
                pip_id = pip_result.id

            self._deployments[deploy_id]["status"] = "provisioning_nic"
            self._deployments[deploy_id]["message"] = "Creating network interface..."
            nic_name = f"{vm_name}-nic"
            ip_config: dict[str, Any] = {
                "name": "ipconfig1",
                "subnet": {"id": subnet_id},
                "private_ip_address_allocation": "Dynamic",
            }
            if pip_id:
                ip_config["public_ip_address"] = {"id": pip_id}

            nic_poller = network_client.network_interfaces.begin_create_or_update(
                resource_group,
                nic_name,
                {
                    "location": location,
                    "ip_configurations": [ip_config],
                },
            )
            nic_result = nic_poller.result()

            self._deployments[deploy_id]["status"] = "provisioning_vm"
            self._deployments[deploy_id]["message"] = "Creating virtual machine..."

            os_type = image.get("os_type", "Linux")
            os_profile: dict[str, Any] = {
                "computer_name": vm_name,
                "admin_username": admin_username,
                "admin_password": admin_password,
            }
            if os_type == "Linux":
                os_profile["linux_configuration"] = {
                    "disable_password_authentication": False,
                }
            elif os_type == "Windows":
                os_profile["windows_configuration"] = {
                    "provision_vm_agent": True,
                }

            vm_params: dict[str, Any] = {
                "location": location,
                "hardware_profile": {"vm_size": vm_size},
                "storage_profile": {
                    "image_reference": {
                        "publisher": image["publisher"],
                        "offer": image["offer"],
                        "sku": image["sku"],
                        "version": image["version"],
                    },
                    "os_disk": {
                        "create_option": "FromImage",
                        "managed_disk": {"storage_account_type": "StandardSSD_LRS"},
                    },
                },
                "os_profile": os_profile,
                "network_profile": {
                    "network_interfaces": [{"id": nic_result.id, "properties": {"primary": True}}],
                },
            }

            vm_poller = compute_client.virtual_machines.begin_create_or_update(
                resource_group, vm_name, vm_params
            )
            vm_poller.result()

            self._deployments[deploy_id]["status"] = "succeeded"
            self._deployments[deploy_id]["message"] = f"VM '{vm_name}' created successfully."
            logger.info("VM creation succeeded: %s (deploy_id=%s)", vm_name, deploy_id)

        except Exception as exc:
            logger.error("VM creation failed (deploy_id=%s): %s", deploy_id, exc, exc_info=True)
            self._deployments[deploy_id]["status"] = "failed"
            self._deployments[deploy_id]["message"] = "Deployment failed."
            self._deployments[deploy_id]["error"] = str(exc)

    def get_deployment_status(self, deploy_id: str) -> dict | None:
        return self._deployments.get(deploy_id)

    def get_vm(
        self,
        subscription_id: str,
        resource_group: str,
        vm_name: str,
        tenant_id: str | None = None,
    ) -> VMRecord:
        credential = self.auth_service.get_sdk_credential(tenant_id=tenant_id)
        compute = ComputeManagementClient(credential, subscription_id)
        network = NetworkManagementClient(credential, subscription_id)
        vm = compute.virtual_machines.get(resource_group, vm_name)
        instance_view = compute.virtual_machines.instance_view(resource_group, vm_name)

        vm_size = "unknown"
        if vm.hardware_profile and vm.hardware_profile.vm_size:
            vm_size = str(vm.hardware_profile.vm_size)

        os_type = "unknown"
        if vm.storage_profile and vm.storage_profile.os_disk and vm.storage_profile.os_disk.os_type:
            os_type = str(vm.storage_profile.os_disk.os_type)

        net_info = self._extract_network_info(vm, network)

        return VMRecord(
            name=vm.name,
            id=vm.id or "",
            resource_group=resource_group,
            location=vm.location or "unknown",
            vm_size=vm_size,
            os_type=os_type,
            provisioning_state=self._extract_status(instance_view.statuses, "ProvisioningState/"),
            power_state=self._extract_status(instance_view.statuses, "PowerState/"),
            private_ip=net_info.get("private_ip", ""),
            public_ip=net_info.get("public_ip", ""),
            vnet_subnet=net_info.get("vnet_subnet", ""),
        )

    @staticmethod
    def _extract_network_info(vm: Any, network_client: NetworkManagementClient) -> dict[str, str]:
        """Pull first NIC's private IP, public IP, and vnet/subnet."""
        result: dict[str, str] = {}
        try:
            nic_refs = (
                vm.network_profile.network_interfaces
                if vm.network_profile and vm.network_profile.network_interfaces
                else []
            )
            if not nic_refs:
                return result

            nic_id = nic_refs[0].id  # e.g. /subscriptions/.../networkInterfaces/myNic
            parts = _parse_resource_id(nic_id)
            if not parts:
                return result

            nic = network_client.network_interfaces.get(
                parts["resource_group"], parts["resource_name"]
            )

            if nic.ip_configurations:
                ip_cfg = nic.ip_configurations[0]

                # Private IP
                if ip_cfg.private_ip_address:
                    result["private_ip"] = ip_cfg.private_ip_address

                # VNet / Subnet from subnet id
                if ip_cfg.subnet and ip_cfg.subnet.id:
                    subnet_parts = _parse_subnet_id(ip_cfg.subnet.id)
                    if subnet_parts:
                        result["vnet_subnet"] = f"{subnet_parts['vnet']}/{subnet_parts['subnet']}"

                # Public IP (requires another GET)
                if ip_cfg.public_ip_address and ip_cfg.public_ip_address.id:
                    pip_parts = _parse_resource_id(ip_cfg.public_ip_address.id)
                    if pip_parts:
                        pip = network_client.public_ip_addresses.get(
                            pip_parts["resource_group"], pip_parts["resource_name"]
                        )
                        if pip.ip_address:
                            result["public_ip"] = pip.ip_address

        except Exception:
            logger.debug("Failed to extract network info for VM %s", getattr(vm, "name", "?"), exc_info=True)

        return result

    @staticmethod
    def _extract_status(statuses: list[Any] | None, prefix: str) -> str:
        if not statuses:
            return "unknown"
        for status in statuses:
            code = getattr(status, "code", "") or ""
            if code.startswith(prefix):
                return code.split("/", 1)[1]
        return "unknown"

    @staticmethod
    def _tenant_name(tenant: Any) -> str:
        display_name = getattr(tenant, "display_name", None)
        if display_name:
            return str(display_name)

        default_domain = getattr(tenant, "default_domain", None)
        if default_domain:
            return str(default_domain)

        domains = getattr(tenant, "domains", None)
        if isinstance(domains, list) and domains:
            return str(domains[0])
        if isinstance(domains, str) and domains:
            return domains

        return str(getattr(tenant, "tenant_id", "unknown-tenant"))


# ── helpers for Azure resource ID parsing ──

_RESOURCE_ID_RE = re.compile(
    r"/subscriptions/[^/]+/resourceGroups/(?P<rg>[^/]+)"
    r"/providers/[^/]+/(?P<type>[^/]+)/(?P<name>[^/]+)",
    re.IGNORECASE,
)

_SUBNET_ID_RE = re.compile(
    r"/subscriptions/[^/]+/resourceGroups/[^/]+"
    r"/providers/Microsoft\.Network/virtualNetworks/(?P<vnet>[^/]+)"
    r"/subnets/(?P<subnet>[^/]+)",
    re.IGNORECASE,
)


def _parse_resource_id(resource_id: str) -> dict[str, str] | None:
    m = _RESOURCE_ID_RE.search(resource_id)
    if not m:
        return None
    return {
        "resource_group": m.group("rg"),
        "resource_name": m.group("name"),
    }


def _parse_subnet_id(subnet_id: str) -> dict[str, str] | None:
    m = _SUBNET_ID_RE.search(subnet_id)
    if not m:
        return None
    return {"vnet": m.group("vnet"), "subnet": m.group("subnet")}
