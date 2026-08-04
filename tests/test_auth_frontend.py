from __future__ import annotations

import shutil
import subprocess

import pytest
from pathlib import Path


def test_concurrent_401s_share_one_refresh_request():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the frontend auth contract test")
    completed = subprocess.run(
        [node, "tests/js/auth_singleflight.test.mjs"],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr


def test_credential_ui_never_binds_or_receives_plaintext_keys():
    root = Path(__file__).resolve().parents[1]
    settings_js = (root / "app/static/js/pages/settings.js").read_text(encoding="utf-8")
    settings_html = (root / "app/template/pages/settings_view.html").read_text(encoding="utf-8")
    diagnostics_js = (root / "app/static/js/pages/diagnostics.js").read_text(encoding="utf-8")
    assert "x-model=\"credentialForm.api_key\"" not in settings_html
    assert "encrypted_api_key" not in settings_js
    assert "/api/settings/seedance" not in settings_js + diagnostics_js
    assert 'x-ref="credentialKey"' in settings_html
