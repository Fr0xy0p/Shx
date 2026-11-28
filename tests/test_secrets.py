"""Unit tests for secret and credential leak detection and masking."""

from shx.core.safety.secrets import (
    calculate_shannon_entropy,
    detect_secrets,
    mask_secrets,
    obscure_secret,
)


def test_obscure_secret():
    assert obscure_secret("sk-ant-api03-1234567890abcdef") == "sk-ant...***...cdef"
    assert obscure_secret("short") == "***"


def test_calculate_shannon_entropy():
    # Repetitive / low entropy string
    low_entropy = calculate_shannon_entropy("aaaaaaaaaaaaaaaaaaaa")
    assert low_entropy == 0.0

    # High entropy random base64 / token string
    high_entropy = calculate_shannon_entropy("dGhpc2lzYXZlcnlyYW5kb21zZWNyZXQxMjM0NQ==")
    assert high_entropy > 4.0


def test_detect_secrets_signatures():
    # OpenAI key
    cmd_openai = "curl https://api.openai.com -H 'Authorization: Bearer " + "sk-proj-1234567890abcdef1234567890'"
    secrets = detect_secrets(cmd_openai)
    assert len(secrets) == 1
    assert "OpenAI" in secrets[0].secret_type
    assert "sk-proj-" in secrets[0].raw_secret

    # Anthropic key
    cmd_anthropic = "export ANTHROPIC_API_KEY='" + "sk-ant-api03-abcdef12345678901234567890'"
    secrets = detect_secrets(cmd_anthropic)
    assert len(secrets) == 1
    assert "Anthropic" in secrets[0].secret_type
    assert "sk-ant" in secrets[0].raw_secret

    # AWS Key
    cmd_aws = "aws s3 ls --access-key AKIAIOSFODNN7EXAMPLE"
    secrets = detect_secrets(cmd_aws)
    assert len(secrets) == 1
    assert "AWS" in secrets[0].secret_type
    assert secrets[0].raw_secret == "AKIAIOSFODNN7EXAMPLE"

    # GitHub token
    cmd_github = "git clone https://" + "ghp_1234567890abcdefghijklmnopqrstuvwxyz" + "@github.com/repo.git"
    secrets = detect_secrets(cmd_github)
    assert len(secrets) == 1
    assert "GitHub" in secrets[0].secret_type

    # Stripe key
    cmd_stripe = "curl https://api.stripe.com -u " + "sk_test_mockdummykey1234567890abcdef:"
    secrets = detect_secrets(cmd_stripe)
    assert len(secrets) == 1
    assert "Stripe" in secrets[0].secret_type


def test_detect_secrets_private_key():
    cmd_key = 'echo "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA0...\n-----END RSA PRIVATE KEY-----" > key.pem'
    secrets = detect_secrets(cmd_key)
    assert len(secrets) == 1
    assert "Private Key" in secrets[0].secret_type


def test_mask_secrets_double_quotes():
    token = "sk-proj-1234567890abcdef1234567890"
    cmd = f'curl https://api.openai.com/v1 -H "Authorization: Bearer {token}"'
    masked_cmd, env_map = mask_secrets(cmd)

    assert "sk-proj-" not in masked_cmd
    assert "$SHX_SECRET_1" in masked_cmd
    assert env_map["SHX_SECRET_1"] == token


def test_mask_secrets_single_quotes():
    token = "sk-ant-api03-1234567890abcdef1234567890"
    cmd = f"curl https://api.anthropic.com -H 'x-api-key: {token}'"
    masked_cmd, env_map = mask_secrets(cmd)

    assert "sk-ant-" not in masked_cmd
    # Enclosed in single quotes, so interpolated via '"$VAR"'
    assert "$SHX_SECRET_1" in masked_cmd
    assert env_map["SHX_SECRET_1"] == token


def test_no_false_positives_for_normal_commands():
    normal_commands = [
        "ls -la /var/log",
        "docker system prune -af --volumes",
        "find . -name '*.py' -delete",
        "git commit -m 'feat: add authentication controller'",
        "cargo build --release",
        "npm run build --prefix frontend",
        "tar -xzvf archive.tar.gz -C /opt",
    ]
    for cmd in normal_commands:
        secrets = detect_secrets(cmd)
        assert len(secrets) == 0, f"False positive for command: {cmd}"
