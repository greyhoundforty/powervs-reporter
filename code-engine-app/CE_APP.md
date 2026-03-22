# PowerVS Explorer — Code Engine Application

## What It Does

The PowerVS Explorer is a two-component IBM Cloud Code Engine deployment that automatically collects, publishes, and serves IBM Cloud PowerVS datacenter availability data.

**Batch Job** (`powervs-datacenter-reporter`) runs on a daily cron schedule. It authenticates with IBM Cloud, queries the PowerVS API for all datacenter locations and their capabilities, then generates and uploads report artifacts to a Cloud Object Storage bucket.

**Web Application** (`powervs-explorer`) is a persistent nginx container that serves the contents of that same COS bucket. Users get an interactive single-page explorer that filters datacenters in real time by region, machine type (s922, e980, s1122, e1080, etc.), and capabilities (cloud connections, dedicated hosts, disaster recovery, network security groups, vPMEM).

The two components are fully decoupled — the app is stateless and never talks to IBM Cloud directly. It only serves whatever the last job run wrote to the bucket.

---

## Data Flow

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  IBM Cloud Code Engine                                              │
 │                                                                     │
 │  ┌──────────────────┐   fires at    ┌────────────────────────────┐ │
 │  │  Cron Subscription│  1 AM EST    │  Batch Job                 │ │
 │  │  powervs-reporter-│─────────────▶│  powervs-datacenter-       │ │
 │  │  daily            │  daily       │  reporter                  │ │
 │  └──────────────────┘              └────────────┬───────────────┘ │
 │                                                 │                  │
 └─────────────────────────────────────────────────│──────────────────┘
                                                   │
                          ibmcloud pi datacenter list --json
                          (same CLI that backs the MCP server)
                                                   │
                                                   ▼
                                   ┌───────────────────────────┐
                                   │  IBM Cloud PowerVS API    │
                                   │  (datacenter capabilities,│
                                   │   system types, status)   │
                                   └───────────┬───────────────┘
                                               │
                                               │ JSON response
                                               ▼
                          ┌────────────────────────────────────┐
                          │  powervs_reporter.py               │
                          │                                    │
                          │  generate_json_report()            │
                          │    → powervs-data.json             │
                          │  generate_markdown_report()        │
                          │    → datacenter-report.md          │
                          │  markdown_to_html()                │
                          │    → datacenter-report.html        │
                          │  (static) explorer.html            │
                          └────────────┬───────────────────────┘
                                       │
                          ibmcloud cos upload (×4 files)
                                       │
                                       ▼
                    ┌──────────────────────────────────────┐
                    │  COS Bucket: powervs-reports         │
                    │                                      │
                    │  powervs-data.json        (daily)    │
                    │  datacenter-report.html   (daily)    │
                    │  datacenter-report.md     (daily)    │
                    │  explorer.html            (daily)    │
                    │  index.html               (static)   │
                    │  error.html               (static)   │
                    └──────────────┬───────────────────────┘
                                   │
                     mounted as persistent data store
                           at /data (read-only)
                                   │
 ┌─────────────────────────────────│────────────────────────────────┐
 │  IBM Cloud Code Engine          ▼                                │
 │                                                                  │
 │  ┌─────────────────────────────────────────────────────────┐    │
 │  │  CE Application: powervs-explorer                       │    │
 │  │  nginx:alpine · port 8080 · min 1 instance              │    │
 │  │                                                         │    │
 │  │  GET /             → explorer.html                      │    │
 │  │  GET /explorer.html → explorer.html                     │    │
 │  │  GET /powervs-data.json → powervs-data.json             │    │
 │  │  GET /datacenter-report.html → datacenter-report.html   │    │
 │  │  GET /health       → 200 ok (no disk I/O)               │    │
 │  └──────────────────────────┬──────────────────────────────┘    │
 │                             │ HTTPS                              │
 └─────────────────────────────│──────────────────────────────────-┘
                               │
                               ▼
              ┌────────────────────────────────────┐
              │  Browser                           │
              │                                    │
              │  1. Loads explorer.html            │
              │  2. fetch("powervs-data.json")     │
              │  3. Renders filter controls        │
              │     · Region text search           │
              │     · Machine type dropdown        │
              │     · Capability checkboxes        │
              │  4. Filters table on every input   │
              └────────────────────────────────────┘
```

---

## MCP Server (AI Assistant Access)

In addition to the web frontend, the same IBM Cloud CLI is configured as an MCP server (`ibmcloud-mcp.json`). This allows AI assistants (Claude, Crush, etc.) to query IBM Cloud resources directly using natural language — including the same PowerVS APIs the batch job uses.

```
  AI Assistant (Claude / Crush)
           │
           │  MCP protocol (stdio)
           ▼
  /usr/local/bin/ibmcloud --mcp-transport stdio
           │
           ├── pi_instances / pi_workspaces / pi_networks
           ├── is_vpcs / is_instances / is_subnets / ...
           ├── iam_access-groups / iam_roles / ...
           ├── ks_clusters / ks_workers / ...
           ├── billing_account-usage / ...
           └── resource_search / resource_groups / target
```

The MCP server and the batch job use the same underlying CLI — the difference is the batch job runs headlessly on a schedule and writes output to COS, while the MCP server responds interactively to AI tool calls in real time.

---

## Deployment

| What | How |
|---|---|
| Build & deploy app | `source .env && ./code-engine-app/deploy.sh` |
| Seed static files | Included in `deploy.sh` — uploads `index.html`, `error.html`, `explorer.html` |
| Run reporter manually | `ibmcloud ce jobrun submit --job powervs-datacenter-reporter` |
| Check cron schedule | `ibmcloud ce subscription cron get --name powervs-reporter-daily` |
| View app logs | `ibmcloud ce application logs --name powervs-explorer` |

## Environment Variables Required for deploy.sh

| Variable | Purpose |
|---|---|
| `CE_PROJECT` | Code Engine project name |
| `ICR_NAMESPACE` | IBM Container Registry namespace |
| `COS_HMAC_KEY_ID` | HMAC access key ID for `powervs-reports` bucket |
| `COS_HMAC_SECRET` | HMAC secret access key |
| `COS_CRN` | CRN of the COS service instance |
| `IBMCLOUD_API_KEY` | IBM Cloud API key (also used for ICR auth) |
| `REGION` | IBM Cloud region (default: `us-south`) |
