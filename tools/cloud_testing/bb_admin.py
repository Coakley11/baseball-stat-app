#!/usr/bin/env python3
"""One-time setup for the Baseball browser-test VM (derived from Music QA's mpc_admin.py).

    python bb_admin.py network     # private VPC + subnet + IAP-only SSH rule (no other inbound traffic)
    python bb_admin.py create      # the VM: no service account, no API scopes, Shielded VM
    python bb_admin.py provision   # upload remote/ and run setup_vm.sh (idempotent)
    python bb_admin.py budget      # budget alerts on GROSS usage (credits excluded), e-mailed to billing admins
    python bb_admin.py delete-vm   # remove the VM and its disk (stops all charges except the budget, which is free)
"""
from __future__ import annotations

import sys
from pathlib import Path

import bb_cloud as M

C = M.CONFIG


def exists(*args: str) -> bool:
    return M.gc(*args, "--format=value(name)", check=False).returncode == 0


def network() -> None:
    if not exists("compute", "networks", "describe", C["network"]):
        M.gc("compute", "networks", "create", C["network"], "--subnet-mode=custom")
    if not exists("compute", "networks", "subnets", "describe", C["subnet"], f"--region={C['region']}"):
        M.gc("compute", "networks", "subnets", "create", C["subnet"], f"--network={C['network']}",
             f"--region={C['region']}", f"--range={C['subnet_range']}")
    rule = "bb-allow-iap-ssh"
    if not exists("compute", "firewall-rules", "describe", rule):
        M.gc("compute", "firewall-rules", "create", rule, f"--network={C['network']}", "--direction=INGRESS",
             "--action=ALLOW", "--rules=tcp:22", f"--source-ranges={C['iap_range']}",
             f"--target-tags={C['network_tag']}")
    print("network ready: only SSH from Google's IAP range can reach the VM")


def create() -> None:
    if M.vm_info():
        print("VM already exists"); return
    M.gc("compute", "instances", "create", C["vm"], f"--zone={C['zone']}", f"--machine-type={C['machine_type']}",
         f"--image-family={C['image_family']}", f"--image-project={C['image_project']}",
         f"--boot-disk-size={C['disk_gb']}GB", "--boot-disk-type=pd-balanced",
         f"--network={C['network']}", f"--subnet={C['subnet']}", f"--tags={C['network_tag']}",
         "--no-service-account", "--no-scopes",
         "--shielded-secure-boot", "--shielded-vtpm", "--shielded-integrity-monitoring",
         "--labels=purpose=bb-browser-testing,app=baseball", "--metadata=enable-oslogin=FALSE", timeout=900)
    M.ledger("vm_create")
    print("VM created")


def provision() -> None:
    M.ensure_running()
    remote = Path(__file__).resolve().parent / "remote"
    M.ssh("rm -rf /tmp/bb-stage && mkdir -p /tmp/bb-stage")
    import tempfile
    # Windows editors save CRLF; a bash script with CRLF fails on Linux ("bash<CR>: No such file").
    # Every staged file goes up with LF line endings, whatever the local copy has.
    crlf, lf_only = bytes([13, 10]), bytes([10])
    with tempfile.TemporaryDirectory() as tmp:
        for f in sorted(remote.iterdir()):
            if f.is_file():
                lf = Path(tmp) / f.name
                lf.write_bytes(f.read_bytes().replace(crlf, lf_only))
                M.scp_up(lf, f"/tmp/bb-stage/{f.name}")
    p = M.ssh("sudo bash /tmp/bb-stage/setup_vm.sh > /tmp/bb-setup.log 2>&1; rc=$?; tail -5 /tmp/bb-setup.log; exit $rc",
              check=False, timeout=3600)
    print(p.stdout[-3000:], p.stderr[-1500:] if p.returncode else "")
    sys.exit(p.returncode)


def budget() -> None:
    sys.exit("A project-wide budget already exists (Music QA); do not create another.")
    name = "unused"
    p = M.gc("billing", "budgets", "list", f"--billing-account={C['billing_account']}",
             "--format=value(displayName)", check=False)
    if name in (p.stdout or ""):
        print("budget already exists"); return
    M.gc("billing", "budgets", "create", f"--billing-account={C['billing_account']}",
         f"--display-name={name}", f"--budget-amount={C['budget_usd']}USD",
         "--threshold-rule=percent=0.10", "--threshold-rule=percent=0.25", "--threshold-rule=percent=0.50",
         "--threshold-rule=percent=0.90", "--threshold-rule=percent=1.0",
         f"--filter-projects=projects/{C['project']}", "--credit-types-treatment=exclude-all-credits",
         "--calendar-period=month")
    print(f"budget created: ${C['budget_usd']}/month of gross usage, alerts at 10/25/50/90/100 %")


def delete_vm() -> None:
    M.gc("compute", "instances", "delete", C["vm"], f"--zone={C['zone']}", "--delete-disks=all", timeout=900)
    M.ledger("vm_delete")
    print("VM and disk deleted")


if __name__ == "__main__":
    {"network": network, "create": create, "provision": provision, "budget": budget,
     "delete-vm": delete_vm}[sys.argv[1]]()
