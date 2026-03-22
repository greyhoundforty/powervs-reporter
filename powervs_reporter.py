#!/usr/bin/env python3
"""
PowerVS Datacenter Report Generator
Generates automated reports of IBM Cloud PowerVS datacenter capabilities
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from typing import Dict, List, Optional

import httpx
from tamga import Tamga


# ── Logging setup ─────────────────────────────────────────────────────────────

class IBMCloudLogsHandler:
    """Buffers log entries and ships them to IBM Cloud Logs via the REST API."""

    IAM_URL = "https://iam.cloud.ibm.com/identity/token"

    SEVERITY = {
        "debug":    1,
        "info":     3,
        "success":  3,
        "warning":  4,
        "error":    5,
        "critical": 6,
    }

    def __init__(self, instance_id: str, region: str, api_key: str,
                 app_name: str = "powervs-reporter",
                 subsystem: str = "batch-job"):
        self.endpoint = (
            f"https://{instance_id}.api.{region}.logs.cloud.ibm.com/logs/v1/singles"
        )
        self.api_key  = api_key
        self.app_name = app_name
        self.subsystem = subsystem
        self._token: Optional[str] = None
        self._token_expiry: float  = 0.0
        self._buffer: List[Dict]   = []
        self._client = httpx.Client(timeout=15)

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        resp = self._client.post(
            self.IAM_URL,
            data={
                "grant_type": "urn:ibm:params:oauth:grant-type:apikey",
                "apikey": self.api_key,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp.raise_for_status()
        data = self._token = resp.json()["access_token"]
        self._token_expiry = time.time() + resp.json().get("expires_in", 3600)
        self._token = data
        return self._token

    def send(self, message: str, level: str = "info", **kwargs) -> None:
        entry: Dict = {
            "timestamp":       datetime.utcnow().isoformat() + "Z",
            "severity":        self.SEVERITY.get(level.lower(), 3),
            "text":            message,
            "applicationName": self.app_name,
            "subsystemName":   self.subsystem,
        }
        if kwargs:
            entry["json"] = {k: str(v) for k, v in kwargs.items()}
        self._buffer.append(entry)

    def flush(self) -> None:
        if not self._buffer:
            return
        try:
            token = self._get_token()
            self._client.post(
                self.endpoint,
                json={"entries": self._buffer},
                headers={"Authorization": f"Bearer {token}"},
            ).raise_for_status()
            self._buffer.clear()
        except Exception as exc:
            print(f"[IBMCloudLogs] Failed to ship logs: {exc}", file=sys.stderr)

    def close(self) -> None:
        self.flush()
        self._client.close()


class Logger:
    """Wraps Tamga for console output and optionally forwards to IBM Cloud Logs."""

    def __init__(self, cloud: Optional[IBMCloudLogsHandler] = None):
        self._tamga = Tamga(
            console_output=True,
            colored_output=True,
            buffer_size=1,       # immediate console output for CE job visibility
            show_timezone=False,
        )
        self._cloud = cloud

    def _emit(self, tamga_method: str, level: str, msg: str, **kw) -> None:
        getattr(self._tamga, tamga_method)(msg, **kw)
        if self._cloud:
            self._cloud.send(msg, level=level, **kw)

    def info(self, msg: str, **kw)     -> None: self._emit("info",     "info",     msg, **kw)
    def success(self, msg: str, **kw)  -> None: self._emit("success",  "success",  msg, **kw)
    def warning(self, msg: str, **kw)  -> None: self._emit("warning",  "warning",  msg, **kw)
    def error(self, msg: str, **kw)    -> None: self._emit("error",    "error",    msg, **kw)
    def critical(self, msg: str, **kw) -> None: self._emit("critical", "critical", msg, **kw)
    def debug(self, msg: str, **kw)    -> None: self._emit("debug",    "debug",    msg, **kw)

    def flush(self) -> None:
        self._tamga.flush()
        if self._cloud:
            self._cloud.flush()

    def close(self) -> None:
        self._tamga.flush()
        if self._cloud:
            self._cloud.close()


def build_logger() -> Logger:
    """Build a Logger; attaches IBM Cloud Logs handler if env vars are present."""
    instance_id = os.getenv("IBM_LOGS_INSTANCE_ID")
    region      = os.getenv("IBM_LOGS_REGION", "us-south")
    api_key     = os.getenv("IBMCLOUD_API_KEY")

    cloud: Optional[IBMCloudLogsHandler] = None
    if instance_id and api_key:
        cloud = IBMCloudLogsHandler(
            instance_id=instance_id,
            region=region,
            api_key=api_key,
        )

    return Logger(cloud=cloud)


# ── Reporter ──────────────────────────────────────────────────────────────────

class PowerVSReporter:
    def __init__(self, logger: Logger):
        self.ibm_cli_path = "/usr/local/bin/ibmcloud"
        self.log = logger

    def run_command(self, cmd: List[str]) -> tuple[str, str, int]:
        """Run a command and return stdout, stderr, returncode."""
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            return result.stdout.strip(), result.stderr.strip(), result.returncode
        except subprocess.TimeoutExpired:
            return "", "Command timed out", 1
        except Exception as exc:
            return "", f"Error running command: {exc}", 1

    def ensure_logged_in(self) -> bool:
        if self.check_login_status():
            self.log.success("IBM Cloud CLI already logged in")
            return True

        api_key = os.getenv("IBMCLOUD_API_KEY")
        if not api_key:
            self.log.error("Not logged in and IBMCLOUD_API_KEY is not set")
            return False

        self.log.info("Logging in to IBM Cloud using API key")
        stdout, stderr, code = self.run_command([
            self.ibm_cli_path, "login",
            "--apikey", api_key,
            "--no-region",
        ])

        if code != 0:
            self.log.error("Failed to login to IBM Cloud", detail=stderr)
            return False

        self.log.success("Successfully logged in to IBM Cloud")
        return True

    def check_login_status(self) -> bool:
        stdout, _, code = self.run_command([self.ibm_cli_path, "target"])
        return code == 0 and "User:" in stdout

    def get_datacenter_data(self) -> Optional[Dict]:
        stdout, stderr, code = self.run_command([
            self.ibm_cli_path, "pi", "datacenter", "list", "--json"
        ])
        if code != 0:
            self.log.error("Failed to get datacenter data", detail=stderr)
            return None
        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            self.log.error("Failed to parse datacenter JSON", detail=str(exc))
            return None

    def format_system_list(self, systems: List[str]) -> str:
        return ", ".join(f"`{s}`" for s in systems)

    def generate_markdown_report(self, datacenter_data: Dict) -> str:
        """Generate complete markdown report from datacenter data."""
        datacenters = sorted(
            datacenter_data.get("datacenters", []),
            key=lambda x: x.get("location", {}).get("region", "")
        )
        timestamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")

        markdown = f"""# PowerVS Datacenter Locations - Complete Report

*Last Updated: {timestamp}*
*Generated automatically by IBM Cloud Code Engine*

## All Available PowerVS Datacenters

| Region | Status | Cloud Connections | Dedicated Hosts | Disaster Recovery | Network Security Groups | vPMEM Base | General Systems Available | Dedicated Systems |
|--------|--------|-------------------|-----------------|-------------------|------------------------|------------|--------------------------|------------------|
"""
        premium_systems   = {"s1122": [], "e1080": [], "e1050": []}
        capability_issues = {"no_nsg": [], "no_cc": [], "no_dr": [], "no_dh": []}
        geographic_counts = {"north_america": 0, "europe": 0, "asia_pacific": 0,
                             "south_america": 0, "other": 0}

        for dc in datacenters:
            region = dc.get("location", {}).get("region", "unknown")
            status = dc.get("status", "unknown")
            caps   = dc.get("capabilities", {})

            cloud_conn    = "✅" if caps.get("cloud-connections",      False) else "❌"
            dedicated_h   = "✅" if caps.get("dedicated-hosts",         False) else "❌"
            disaster_r    = "✅" if caps.get("disaster-recovery-site",  False) else "❌"
            network_sg    = "✅" if caps.get("network-security-groups", False) else "❌"
            vpmem         = "✅" if caps.get("vpmem-base",              False) else "❌"

            supported      = dc.get("capabilitiesDetails", {}).get("supportedSystems", {})
            general_sys    = supported.get("general", [])
            dedicated_sys  = supported.get("dedicated", [])

            markdown += (
                f"| **{region}** | {status} | {cloud_conn} | {dedicated_h} | "
                f"{disaster_r} | {network_sg} | {vpmem} | "
                f"{self.format_system_list(general_sys)} | "
                f"{self.format_system_list(dedicated_sys)} |\n"
            )

            for sys_type in ("s1122", "e1080", "e1050"):
                if sys_type in general_sys:
                    premium_systems[sys_type].append(region)

            if not caps.get("network-security-groups", False): capability_issues["no_nsg"].append(region)
            if not caps.get("cloud-connections",        False): capability_issues["no_cc"].append(region)
            if not caps.get("disaster-recovery-site",   False): capability_issues["no_dr"].append(region)
            if not caps.get("dedicated-hosts",          False): capability_issues["no_dh"].append(region)

            if   any(x in region for x in ["us-", "dal", "wdc", "mon", "tor"]): geographic_counts["north_america"] += 1
            elif any(x in region for x in ["eu-", "lon", "mad"]):               geographic_counts["europe"] += 1
            elif any(x in region for x in ["tok", "osa", "syd"]):               geographic_counts["asia_pacific"] += 1
            elif any(x in region for x in ["sao"]):                             geographic_counts["south_america"] += 1
            else:                                                                geographic_counts["other"] += 1

        markdown += f"""
## <span id="insights">Key Insights</span>

### **Premium System Availability:**
- **s1122** (Latest Premium): Available in {len(premium_systems["s1122"])} datacenters: `{", ".join(premium_systems["s1122"])}`
- **e1080** (High-End): Available in {len(premium_systems["e1080"])} datacenters: `{", ".join(premium_systems["e1080"])}`
- **e1050** (High-End): Available in {len(premium_systems["e1050"])} datacenters: `{", ".join(premium_systems["e1050"])}`

### **Geographic Distribution:**
- **North America**: {geographic_counts["north_america"]} datacenters
- **Europe**: {geographic_counts["europe"]} datacenters
- **Asia-Pacific**: {geographic_counts["asia_pacific"]} datacenters
- **South America**: {geographic_counts["south_america"]} datacenters
- **Other**: {geographic_counts["other"]} datacenters

### **Capability Limitations:**
- **No Network Security Groups**: `{", ".join(capability_issues["no_nsg"])}`
- **No Cloud Connections**: `{", ".join(capability_issues["no_cc"])}`
- **No Disaster Recovery**: `{", ".join(capability_issues["no_dr"])}`
- **No Dedicated Hosts**: `{", ".join(capability_issues["no_dh"])}`

### <span id="best-datacenters">**Best Overall Datacenters** (Full capabilities + premium systems):</span>
"""
        best = []
        for dc in datacenters:
            region = dc.get("location", {}).get("region", "")
            caps   = dc.get("capabilities", {})
            systems = dc.get("capabilitiesDetails", {}).get("supportedSystems", {}).get("general", [])
            all_caps = all([
                caps.get("cloud-connections",      False),
                caps.get("dedicated-hosts",        False),
                caps.get("disaster-recovery-site", False),
                caps.get("network-security-groups",False),
                caps.get("vpmem-base",             False),
            ])
            premium_count = sum(s in systems for s in ("s1122", "e1080", "e1050"))
            if all_caps and premium_count >= 2:
                best.append((region, premium_count, len(systems)))

        best.sort(key=lambda x: (-x[1], -x[2]))
        for i, (region, _, total) in enumerate(best[:5], 1):
            markdown += f"{i}. **{region}** - Full capabilities, {total} system types\n"

        markdown += """

---
*Report generated automatically by IBM Cloud Code Engine*
*Source: IBM Cloud PowerVS API via IBM Cloud CLI*
*Next update: Scheduled daily*
"""
        return markdown

    def generate_json_report(self, datacenter_data: Dict) -> str:
        """Generate structured JSON report for the interactive explorer UI."""
        datacenters = datacenter_data.get("datacenters", [])
        all_machine_types: set = set()
        report_datacenters = []

        for dc in sorted(datacenters, key=lambda x: x.get("location", {}).get("region", "")):
            region   = dc.get("location", {}).get("region", "unknown")
            status   = dc.get("status", "unknown")
            caps     = dc.get("capabilities", {})
            supported = dc.get("capabilitiesDetails", {}).get("supportedSystems", {})
            general   = supported.get("general", [])
            dedicated = supported.get("dedicated", [])

            all_machine_types.update(general)
            all_machine_types.update(dedicated)

            report_datacenters.append({
                "region": region,
                "status": status,
                "capabilities": {
                    "cloud_connections":       caps.get("cloud-connections",      False),
                    "dedicated_hosts":         caps.get("dedicated-hosts",        False),
                    "disaster_recovery":       caps.get("disaster-recovery-site", False),
                    "network_security_groups": caps.get("network-security-groups",False),
                    "vpmem":                   caps.get("vpmem-base",             False),
                },
                "systems": {"general": general, "dedicated": dedicated},
            })

        return json.dumps({
            "generated_at":    datetime.utcnow().isoformat() + "Z",
            "datacenter_count": len(report_datacenters),
            "all_machine_types": sorted(all_machine_types),
            "datacenters":     report_datacenters,
        }, indent=2)

    def markdown_to_html(self, markdown_content: str) -> str:
        """Convert markdown to HTML with proper formatting."""
        import re
        lines     = markdown_content.split('\n')
        html_lines = []
        in_table  = False

        for i, line in enumerate(lines):
            if not line.strip() and not html_lines:
                continue

            if '|' in line and '---' not in line and line.strip():
                if not in_table:
                    html_lines.append('<div class="table-container"><table>')
                    in_table = True
                    cells = [c.strip() for c in line.split('|')[1:-1]]
                    html_lines.append('<thead><tr>')
                    for cell in cells:
                        html_lines.append(f'<th>{self.process_inline_markdown(cell)}</th>')
                    html_lines.append('</tr></thead><tbody>')
                else:
                    cells = [c.strip() for c in line.split('|')[1:-1]]
                    html_lines.append('<tr>')
                    for cell in cells:
                        html_lines.append(f'<td>{self.process_inline_markdown(cell)}</td>')
                    html_lines.append('</tr>')
            elif '---' in line and '|' in line:
                continue
            else:
                if in_table:
                    html_lines.append('</tbody></table></div>')
                    in_table = False

                if   line.startswith('# '):   html_lines.append(f'<h1 id="top">{self.process_inline_markdown(line[2:])}</h1>')
                elif line.startswith('## '):  html_lines.append(f'<h2>{self.process_inline_markdown(line[3:])}</h2>')
                elif line.startswith('### '): html_lines.append(f'<h3>{self.process_inline_markdown(line[4:])}</h3>')
                elif line.startswith('- '):
                    if i == 0 or not lines[i-1].startswith('- '):
                        html_lines.append('<ul>')
                    html_lines.append(f'<li>{self.process_inline_markdown(line[2:])}</li>')
                    if i == len(lines)-1 or not lines[i+1].startswith('- '):
                        html_lines.append('</ul>')
                elif line.startswith('```'): continue
                elif line.strip():           html_lines.append(f'<p>{self.process_inline_markdown(line)}</p>')
                else:                        html_lines.append('<br>')

        if in_table:
            html_lines.append('</tbody></table></div>')

        html_body = '\n'.join(html_lines)
        return f"""<!DOCTYPE html>
<html>
<head>
    <title>PowerVS Datacenter Report</title>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body {{ font-family: Arial, sans-serif; margin: 0; padding: 0; line-height: 1.6; background-color: #f8f9fa; }}
        .header {{ background-color: #0f62fe; color: white; padding: 20px 40px; border-bottom: 3px solid #0353e9; }}
        .header h1 {{ margin: 0; color: white; border-bottom: none; }}
        .nav-links {{ margin-top: 10px; }}
        .nav-links a {{ color: white; text-decoration: none; margin-right: 20px; padding: 5px 10px; border-radius: 3px; background-color: rgba(255,255,255,0.2); }}
        .nav-links a:hover {{ background-color: rgba(255,255,255,0.3); }}
        .content {{ max-width: 1200px; margin: 0 auto; padding: 40px; background-color: white; min-height: 80vh; box-shadow: 0 0 10px rgba(0,0,0,0.1); }}
        .table-container {{ overflow-x: auto; margin: 20px 0; border: 1px solid #ddd; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }}
        table {{ width: 100%; border-collapse: collapse; min-width: 800px; margin: 0; }}
        th, td {{ text-align: left; padding: 12px 15px; border-bottom: 1px solid #ddd; white-space: nowrap; }}
        th {{ background-color: #f8f9fa; font-weight: bold; position: sticky; top: 0; z-index: 10; border-bottom: 2px solid #dee2e6; }}
        tbody tr:hover {{ background-color: #f1f3f4; }}
        h1 {{ color: #333; border-bottom: 2px solid #333; padding-bottom: 10px; }}
        h2 {{ color: #555; border-bottom: 1px solid #555; padding-bottom: 5px; margin-top: 30px; }}
        h3 {{ color: #777; margin-top: 25px; }}
        code {{ background-color: #f4f4f4; padding: 2px 6px; border-radius: 3px; font-family: 'Courier New', monospace; border: 1px solid #e1e5e9; }}
        .footer {{ background-color: #f8f9fa; padding: 20px 40px; text-align: center; border-top: 1px solid #dee2e6; color: #666; }}
        .back-to-top {{ position: fixed; bottom: 20px; right: 20px; background-color: #0f62fe; color: white; padding: 10px 15px; border-radius: 50px; text-decoration: none; box-shadow: 0 2px 10px rgba(0,0,0,0.2); }}
    </style>
</head>
<body>
    <div class="header">
        <h1>⚡ PowerVS Datacenter Report</h1>
        <div class="nav-links">
            <a href="/">🏠 Home</a>
            <a href="explorer.html">🔍 Explorer</a>
            <a href="datacenter-report.md">📝 Download Markdown</a>
            <a href="#insights">📊 Key Insights</a>
            <a href="#best-datacenters">⭐ Best Datacenters</a>
        </div>
    </div>
    <div class="content">
{html_body}
    </div>
    <div class="footer">
        <p><strong>IBM Cloud PowerVS Datacenter Report</strong></p>
        <p>Generated automatically by IBM Cloud Code Engine | Updated daily at 1 AM EST</p>
    </div>
    <a href="#top" class="back-to-top">↑</a>
</body>
</html>"""

    def process_inline_markdown(self, text: str) -> str:
        import re
        spans = []
        for match in re.finditer(r'(<span[^>]*>.*?</span>)', text):
            spans.append(match.group(1))
            text = text.replace(match.group(1), f'__SPAN_{len(spans)-1}__')
        text = re.sub(r'`([^`]+)`',         r'<code>\1</code>', text)
        text = re.sub(r'\*\*([^*]+)\*\*',   r'<strong>\1</strong>', text)
        text = re.sub(r'(?<!\*)\*([^*\n]+)\*(?!\*)', r'<em>\1</em>', text)
        for i, span in enumerate(spans):
            text = text.replace(f'__SPAN_{i}__', span)
        return text

    def upload_to_cos(self, content: str, bucket: str, object_name: str) -> bool:
        """Upload markdown + HTML to IBM Cloud Object Storage."""
        cos_crn = os.getenv("COS_CRN")
        if cos_crn:
            self.log.info("Configuring COS plugin", crn_prefix=cos_crn[:40])
            stdout, stderr, code = self.run_command([
                self.ibm_cli_path, "cos", "config", "crn", "--crn", cos_crn
            ])
            if code != 0:
                self.log.warning("Failed to configure COS CRN", detail=stderr)

        success = True
        temp_md = "/tmp/datacenter-report.md"
        try:
            with open(temp_md, 'w') as f:
                f.write(content)
        except Exception as exc:
            self.log.error("Failed to write markdown temp file", detail=str(exc))
            return False

        _, stderr, code = self.run_command([
            self.ibm_cli_path, "cos", "upload",
            "--bucket", bucket, "--key", object_name,
            "--file", temp_md, "--content-type", "text/markdown", "--region", "us-south"
        ])
        if code != 0:
            self.log.error("Failed to upload markdown to COS", detail=stderr)
            success = False
        else:
            self.log.success("Uploaded markdown to COS", bucket=bucket, key=object_name)

        html_content = self.markdown_to_html(content)
        html_key     = object_name.replace('.md', '.html')
        temp_html    = "/tmp/datacenter-report.html"
        try:
            with open(temp_html, 'w') as f:
                f.write(html_content)
        except Exception as exc:
            self.log.error("Failed to write HTML temp file", detail=str(exc))
            return False

        _, stderr, code = self.run_command([
            self.ibm_cli_path, "cos", "upload",
            "--bucket", bucket, "--key", html_key,
            "--file", temp_html, "--content-type", "text/html", "--region", "us-south"
        ])
        if code != 0:
            self.log.error("Failed to upload HTML to COS", detail=stderr)
            success = False
        else:
            self.log.success("Uploaded HTML to COS", bucket=bucket, key=html_key)

        return success


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    cos_bucket = os.getenv("COS_BUCKET",      "powervs-reports")
    cos_object = os.getenv("COS_OBJECT_NAME", "datacenter-report.md")
    json_key   = os.getenv("COS_JSON_OBJECT_NAME", "powervs-data.json")

    logger   = build_logger()
    reporter = PowerVSReporter(logger=logger)

    logger.info("Starting PowerVS Datacenter Report Generation",
                bucket=cos_bucket, object=cos_object)

    if not reporter.ensure_logged_in():
        logger.critical("Failed to authenticate with IBM Cloud")
        logger.close()
        sys.exit(1)

    logger.info("Fetching PowerVS datacenter information")
    datacenter_data = reporter.get_datacenter_data()
    if not datacenter_data:
        logger.critical("Failed to get datacenter data")
        logger.close()
        sys.exit(1)

    count = len(datacenter_data.get("datacenters", []))
    logger.success("Retrieved datacenter data", datacenter_count=count)

    logger.info("Generating markdown report")
    markdown_content = reporter.generate_markdown_report(datacenter_data)
    logger.success("Generated markdown report", chars=len(markdown_content))

    logger.info("Generating JSON report for explorer UI")
    json_content = reporter.generate_json_report(datacenter_data)
    logger.success("Generated JSON report", chars=len(json_content))

    logger.info("Uploading HTML and Markdown to Cloud Object Storage")
    if not reporter.upload_to_cos(markdown_content, cos_bucket, cos_object):
        logger.critical("Failed to upload markdown/HTML to COS")
        logger.close()
        sys.exit(1)

    # Upload JSON
    temp_json = "/tmp/powervs-data.json"
    with open(temp_json, "w") as f:
        f.write(json_content)

    _, stderr, code = reporter.run_command([
        reporter.ibm_cli_path, "cos", "upload",
        "--bucket", cos_bucket, "--key", json_key,
        "--file", temp_json, "--content-type", "application/json", "--region", "us-south"
    ])
    if code != 0:
        logger.critical("Failed to upload JSON to COS", detail=stderr)
        logger.close()
        sys.exit(1)
    logger.success("Uploaded JSON to COS", bucket=cos_bucket, key=json_key)

    # Upload explorer.html
    explorer_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "explorer.html")
    if os.path.exists(explorer_src):
        _, stderr, code = reporter.run_command([
            reporter.ibm_cli_path, "cos", "upload",
            "--bucket", cos_bucket, "--key", "explorer.html",
            "--file", explorer_src, "--content-type", "text/html", "--region", "us-south"
        ])
        if code != 0:
            logger.warning("Failed to upload explorer.html", detail=stderr)
        else:
            logger.success("Uploaded explorer.html to COS")

    logger.success("Report generation complete — HTML, Markdown, JSON, and Explorer uploaded")

    try:
        with open("/tmp/datacenter-report-debug.md", "w") as f:
            f.write(markdown_content)
        logger.debug("Debug copy saved", path="/tmp/datacenter-report-debug.md")
    except Exception as exc:
        logger.warning("Could not save debug copy", detail=str(exc))

    logger.close()


if __name__ == "__main__":
    main()
