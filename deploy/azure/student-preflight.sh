#!/usr/bin/env bash
# Read-only preflight for the public cube pilot in Azure Cloud Shell (Bash).
set -euo pipefail
region=${1:-centralindia}
size=${2:-Standard_B2s}
az account show --query '{subscription:name,id:id,state:state,tenant:tenantId}' -o table
if [[ $(az account show --query state -o tsv) != Enabled ]]; then
  echo 'Select an enabled staging subscription.' >&2
  exit 1
fi
if [[ -z $(az account list-locations --query "[?name=='$region'].name" -o tsv) ]]; then
  echo 'Region is unavailable in the current subscription.' >&2
  exit 1
fi
sku=$(az vm list-skus --location "$region" --size "$size" --resource-type virtualMachines --all -o json)
python3 - "$size" "$sku" <<'PY'
import json, sys
name, payload = sys.argv[1:]
rows = [r for r in json.loads(payload) if r["name"] == name]
if not rows:
    raise SystemExit(f"{name} unavailable in the requested region")
for row in rows:
    print("SKU:", name, "family:", row.get("family"))
    for item in row.get("restrictions", []):
        print("Restriction:", item)
    if any(r.get("type") == "Location" for r in row.get("restrictions", [])):
        raise SystemExit("Location restriction on selected SKU")
PY
az vm list-usage --location "$region" --query '[].{name:name.localizedValue,used:currentValue,limit:limit}' -o table
echo 'Review credits, applicable prices, node count, persistent disks, IP/network charges and deletion time before provisioning.'
