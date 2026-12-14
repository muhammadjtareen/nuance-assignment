from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_lockfile_only_uses_the_public_npm_registry():
    """A lockfile that records an internal mirror can't be installed by Render or by a reviewer.

    This happened once already (npm on the dev machine defaults to a private mirror, and
    `npm install` writes those URLs into package-lock.json). Fix with:
        sed -i '' 's#https://npm.apple.com/#https://registry.npmjs.org/#g' frontend/package-lock.json
    """
    lock = (ROOT / "frontend" / "package-lock.json").read_text()
    assert "apple.com" not in lock
    assert "registry.npmjs.org" in lock


def test_secrets_and_logs_are_not_tracked():
    ignored = (ROOT / ".gitignore").read_text().split()
    for name in (".env", "node_modules/", "logs/", ".venv/"):
        assert name in ignored, f"{name} must be git-ignored"
