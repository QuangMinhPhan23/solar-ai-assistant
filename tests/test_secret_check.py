"""The secret check blocks API keys and private keys from being committed.

Fake keys are built at run time so this file does not trip the check itself.
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check", ROOT / "scripts" / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

FAKES = {
    "Anthropic key": "sk-" + "ant-api03-" + "a1B2" * 10,
    "OpenAI key": "sk-" + "proj-" + "Zx9_" * 10,
    "GitHub token": "gh" + "p_" + "Q" * 36,
    "AWS access key": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "Langfuse secret key": "sk-" + "lf-" + "1234abcd-" * 4,
    "private key": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
}


def test_each_kind_of_secret_is_found():
    for label, fake in FAKES.items():
        hits = check.find_secrets_in_text(f'KEY = "{fake}"\n')
        assert hits, f"{label} not detected"
        assert hits[0][0] == 1


def test_placeholders_and_empty_values_pass():
    text = "ANTHROPIC_API_KEY=\nLANGFUSE_SECRET_KEY=\nmodel = 'claude-opus-5-5'\nsk-ant-...\n"
    assert check.find_secrets_in_text(text) == []


def test_secret_messages_never_print_the_secret(tmp_path):
    fake = FAKES["Anthropic key"]
    path = tmp_path / "leak.py"
    path.write_text(f'key = "{fake}"\n', encoding="utf-8")
    messages = check.secret_check([path])
    assert len(messages) == 1
    assert fake not in messages[0]
    assert "Anthropic" in messages[0]


def test_repo_has_no_secrets():
    assert check.secret_check(check.project_text_files()) == []
