import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lzdesigner.model import LandingZoneConfig  # noqa: E402

VALID_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f test-only"  # structurally valid, test-only


@pytest.fixture
def cfg() -> LandingZoneConfig:
    c = LandingZoneConfig(
        owner="platform-team@contoso.com",
        cost_center="CC-1234",
        subscription_id="00000000-0000-0000-0000-000000000000",
        identity_subscription_id="11111111-1111-1111-1111-111111111111",
        shared_services_subscription_id="44444444-4444-4444-4444-444444444444",
        production_subscription_id="55555555-5555-5555-5555-555555555555",
        avd_subscription_id="66666666-6666-6666-6666-666666666666",
        nva_admin_ssh_public_key=VALID_KEY,
    )
    c.derive_addresses()
    return c


# ── Bicep helpers (tests that need the Bicep CLI skip without it) ─────────────
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import uuid  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HAS_BICEP = bool(shutil.which("bicep") or shutil.which("az"))
needs_bicep = pytest.mark.skipif(not HAS_BICEP, reason="Bicep CLI not installed")


@pytest.fixture
def bicep_eval():
    """Evaluate Bicep `import`/`param` lines offline with scripts/bicep-eval.sh."""
    if not HAS_BICEP:
        pytest.skip("Bicep CLI not installed")

    def run(lines: list[str]) -> dict:
        proc = subprocess.run([str(ROOT / "scripts/bicep-eval.sh")], input="\n".join(lines) + "\n",
                              capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)
    return run


@pytest.fixture
def param_file():
    """Write designer output to environments/ (where `using '../main.bicep'` resolves); removed afterwards."""
    written: list[Path] = []

    def write(text: str) -> Path:
        path = ROOT / "environments" / f".designer-test-{uuid.uuid4().hex[:8]}.bicepparam"
        path.write_text(text)
        written.append(path)
        return path
    yield write
    for path in written:
        path.unlink(missing_ok=True)
