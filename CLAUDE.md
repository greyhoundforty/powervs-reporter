# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Does

This project exposes IBM Cloud CLI commands as MCP (Model Context Protocol) tools, allowing AI assistants to query IBM Cloud resources directly. The `ibmcloud-mcp.json` file is the MCP server configuration, and `list_ibm_tools.py` is a utility to enumerate available tools from the running MCP server.

## Prerequisites

- IBM Cloud CLI installed at `/usr/local/bin/ibmcloud`
- Logged into IBM Cloud (`ibmcloud login`) before MCP tools will work
- Python 3 (for `list_ibm_tools.py`)

## Commands

**List available MCP tools from the running server:**
```bash
python3 list_ibm_tools.py
```

**Test the MCP server directly:**
```bash
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' | /usr/local/bin/ibmcloud --mcp-transport stdio
```

## PowerVS CLI Notes

**PowerVS commands use `--json` instead of `--output json`:**
```bash
ibmcloud pi datacenter list --json     # ✓ Correct
ibmcloud pi datacenter list --output json   # ✗ Won't work
```

This deviates from the standard pattern used by most other IBM Cloud CLI commands.

## Docker Images

There are two separate Dockerfiles and two separate images — do not mix them:

| Image | Dockerfile | Purpose |
|---|---|---|
| `powervs-reporter:latest` | `./Dockerfile` | Batch job — Python + IBM Cloud CLI, runs `powervs_reporter.py` |
| `powervs-explorer:latest` | `./code-engine-app/Dockerfile` | Web app — nginx, serves static files from COS mount |

Always build with an explicit `-f` to avoid tagging the wrong image:
```bash
# Reporter (batch job)
docker build --platform linux/amd64 -f Dockerfile -t us.icr.io/<ns>/powervs-reporter:latest .

# Explorer (web app) — run from project root so CLAUDE.md context is clear
docker build --platform linux/amd64 -f code-engine-app/Dockerfile -t us.icr.io/<ns>/powervs-explorer:latest code-engine-app/
```

## Architecture

`ibmcloud-mcp.json` configures the IBM Cloud CLI to run as an MCP server via stdio transport, exposing a curated subset of CLI commands as tools. Tool categories:

| Prefix | Service |
|--------|---------|
| *(none)* | Target, resource groups, resource search |
| `is_` | VPC Infrastructure (VPCs, subnets, instances, FIPs, SGs, LBs) |
| `billing_` | Account summary, usage, resource instance usage |
| `iam_` | Access groups, API keys, service IDs, trusted profiles, roles |
| `ks_` | Kubernetes Service (clusters, workers, worker pools, versions) |
| `pi_` | Power Systems (instances, workspaces, networks) |
| `ce_` | Code Engine (projects, applications, jobs) |

To add more tools, append comma-separated tool names to the `--mcp-tools` arg in `ibmcloud-mcp.json`. Run `list_ibm_tools.py` without `--mcp-tools` filtering (or check IBM Cloud CLI docs) to discover all available tool names.
