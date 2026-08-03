"""Run the reproducible security gate used by P9 and release checks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
EXCLUDED_PATHS = (
    r"(^|[\\/])(\.git|\.venv|node_modules|data|htmlcov|\.mypy_cache|\.pytest_cache|"
    r"\.ruff_cache|logs)([\\/]|$)|(^|[\\/])\.env$|"
    r"app[\\/]static[\\/]js[\\/]lib[\\/]tailwind\.js$"
)


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)  # noqa: S603


def run_with_retries(command: list[str], *, attempts: int = 3) -> subprocess.CompletedProcess[str]:
    result = run(command)
    for attempt in range(1, attempts):
        if result.returncode == 0:
            break
        print(f"[WARN] dependency audit attempt {attempt}/{attempts} failed; retrying")
        time.sleep(2**attempt)
        result = run(command)
    return result


def allowed_fixture(file_name: str, finding_type: str) -> bool:
    normalized = file_name.replace("\\", "/")
    if normalized.startswith("tests/"):
        return finding_type in {"Secret Keyword", "Basic Auth Credentials"}
    return (normalized, finding_type) in {
        ("PRODUCTION_UPGRADE_PLAN.md", "Basic Auth Credentials"),
        ("alembic.ini", "Basic Auth Credentials"),
    }


def main() -> int:
    checks = [
        (
            "dependency audit",
            [sys.executable, "-m", "pip_audit", "--progress-spinner", "off", "--vulnerability-service", "osv"],
            True,
        ),
        (
            "high-severity static analysis",
            [sys.executable, "-m", "bandit", "-q", "-lll", "-r", "app", "scripts"],
            False,
        ),
    ]
    failed = False
    for label, command, retry_network in checks:
        result = run_with_retries(command) if retry_network else run(command)
        if result.returncode:
            failed = True
            print(f"[FAIL] {label}")
            print((result.stdout + result.stderr).strip())
        else:
            print(f"[PASS] {label}")

    executable = Path(sys.executable).with_name("detect-secrets.exe" if os.name == "nt" else "detect-secrets")
    secret_scan = run([str(executable), "scan", "--all-files", "--exclude-files", EXCLUDED_PATHS])
    try:
        payload = json.loads(secret_scan.stdout)
    except json.JSONDecodeError:
        print("[FAIL] secret scan did not return valid JSON")
        print(secret_scan.stderr.strip())
        return 1

    unexpected: list[str] = []
    accepted = 0
    for file_name, findings in payload.get("results", {}).items():
        for finding in findings:
            finding_type = str(finding.get("type", "unknown"))
            if allowed_fixture(file_name, finding_type):
                accepted += 1
            else:
                unexpected.append(f"{file_name}:{finding.get('line_number', '?')} ({finding_type})")
    if unexpected:
        failed = True
        print("[FAIL] secret scan found unreviewed candidates:")
        for item in unexpected:
            print(f"  - {item}")
    else:
        print(f"[PASS] secret scan ({accepted} reviewed fixture/example findings; .env and generated assets excluded)")

    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
