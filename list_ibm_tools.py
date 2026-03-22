#!/usr/bin/env python3
# list_ibmcloud_mcp_tools.py
# Sends a tools/list request to the MCP server and exits cleanly.

import subprocess, json, sys

proc = subprocess.Popen(
    ["/usr/local/bin/ibmcloud", "--mcp-transport", "stdio"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.DEVNULL,
)

# Send the JSON-RPC request and close stdin so the server knows input is done
request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
stdout, _ = proc.communicate(input=request.encode(), timeout=10)

# Parse and print just the tool names
data = json.loads(stdout)
for tool in data.get("result", {}).get("tools", []):
    print(tool["name"])
