# PowerVS Availability Explorer

An automated pipeline that queries IBM Cloud PowerVS datacenter capabilities daily and publishes the results to an interactive web explorer hosted on Code Engine.

## How It Works

```
Cron (1 AM EST)
     │
     ▼
Code Engine Batch Job          IBM Cloud PowerVS API
(powervs-datacenter-reporter)  ◄──────────────────────
     │
     ▼
COS Bucket (powervs-reports)
     │  powervs-data.json
     │  datacenter-report.html / .md
     │  explorer.html
     ▼
Code Engine App (powervs-explorer)
nginx · serves files from bucket mount
     │
     ▼
Browser — filter by region, machine type, capability
```

## Components

| Component | Description |
|---|---|
| `powervs_reporter.py` | Fetches `ibmcloud pi datacenter list --json`, generates JSON/HTML/Markdown reports, uploads to COS |
| `Dockerfile` | Batch job image — Python 3.11 + IBM Cloud CLI + pi/cos plugins |
| `requirements.txt` | Python dependencies (`httpx`, `tamga`) |
| `code-engine-job.yaml` | CE job definition reference |
| `explorer.html` | Self-contained SPA — filters datacenters by region, machine type, capabilities |
| `index.html` / `error.html` | Static site landing and error pages |
| `bucket-policy.json` / `cors-config.json` | COS bucket configuration |
| `ibmcloud-mcp.json` | IBM Cloud CLI as an MCP server for AI assistant access |
| `code-engine-app/` | nginx CE application that serves the bucket contents |

## Deploying the Web App

```bash
# Set required env vars (see code-engine-app/deploy.sh for full list)
source .env
./code-engine-app/deploy.sh
```

The COS bucket must be registered as a **persistent data store** in the Code Engine project before the first deploy. `deploy.sh` handles image build/push, ICR registry secret, COS HMAC secret, and the cron subscription.

## Running the Batch Job

```bash
# Trigger manually
ibmcloud ce jobrun submit --job powervs-datacenter-reporter

# Tail logs
ibmcloud ce jobrun logs --follow --jobrun <jobrun-name>
```

## Building Images

Two separate images — always use `-f` to avoid tagging the wrong one:

```bash
# Batch job (Python reporter)
docker build --platform linux/amd64 -f Dockerfile \
  -t us.icr.io/<namespace>/powervs-reporter:latest .

# Web app (nginx)
docker build --platform linux/amd64 -f code-engine-app/Dockerfile \
  -t us.icr.io/<namespace>/powervs-explorer:latest code-engine-app/
```

## Environment Variables

| Variable | Used By | Description |
|---|---|---|
| `IBMCLOUD_API_KEY` | Job | IBM Cloud API key |
| `COS_BUCKET` | Job | Bucket name (default: `powervs-reports`) |
| `COS_CRN` | Job | COS service instance CRN |
| `IBM_LOGS_INSTANCE_ID` | Job | IBM Cloud Logs instance GUID (optional) |
| `IBM_LOGS_REGION` | Job | IBM Cloud Logs region (default: `us-south`) |

## MCP Server

`ibmcloud-mcp.json` configures the IBM Cloud CLI as an MCP server, exposing PowerVS, VPC, IAM, Kubernetes, Code Engine, and billing tools to AI assistants (Claude, Crush, etc.).

```bash
# List available tools
python3 list_ibm_tools.py
```
