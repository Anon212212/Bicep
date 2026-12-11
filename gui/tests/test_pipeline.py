import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_bootstrap_dry_run_matches_designer_command(cfg):
    cfg.github_repo = "contoso/landingzones"
    args = cfg.bootstrap_command().replace("\\\n", " ").split()[1:]
    proc = subprocess.run(["bash", str(ROOT / "scripts/bootstrap.sh"), "--dry-run", *args],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    trace = proc.stderr
    assert "repo:contoso/landingzones:pull_request" in trace
    assert "repo:contoso/landingzones:environment:production" in trace
    # connectivity, identity, shared services, production and AVD
    assert trace.count("--role Reader") == 5 and trace.count("User\\ Access\\ Administrator") == 5
    assert "deployments/whatIf/action" in trace
    assert "/subscriptions/66666666-6666-6666-6666-666666666666" in trace
    assert "/subscriptions/55555555-5555-5555-5555-555555555555" in trace
    assert "AZURE_APPLY_CLIENT_ID" in proc.stdout
    for variable in cfg.repository_variables():
        assert variable in proc.stdout, variable


def test_bootstrap_only_names_used_subscriptions(cfg):
    for sp in cfg.spokes:
        sp.subscription = "connectivity"
    cmd = cfg.bootstrap_command()
    assert "--shared-sub" not in cmd and "--prod-sub" not in cmd and "--avd-sub" not in cmd


def test_bootstrap_requires_arguments():
    proc = subprocess.run(["bash", str(ROOT / "scripts/bootstrap.sh"), "--dry-run"], capture_output=True, text=True)
    assert proc.returncode != 0 and "Usage" in proc.stdout + proc.stderr


def test_deploy_workflow_reads_the_designer_variables(cfg):
    wf = (ROOT / ".github/workflows/deploy.yml").read_text()
    for variable in cfg.repository_variables():
        assert f"vars.{variable}" in wf, variable
    assert "environments/${{ vars.LZ_ENVIRONMENT || 'production' }}.bicepparam" in wf
    assert "AZURE_PLAN_CLIENT_ID" in wf and "AZURE_APPLY_CLIENT_ID" in wf
    assert "environment: ${{ vars.LZ_ENVIRONMENT || 'production' }}" in wf
    assert 'USE_KEY_VAULT_SECRETS: "false"' in wf and "id-token: write" in wf
    assert "${{ secrets." not in wf      # OIDC only – no stored credentials


def test_param_file_follows_github_environment(cfg):
    cfg.github_environment = "staging"
    assert cfg.param_file == "environments/staging.bicepparam"
