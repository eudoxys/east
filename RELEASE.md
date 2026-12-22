## Release process
This project publishes Python distributions from GitHub Actions using PyPI trusted publishing. The package version is declared in pyproject.toml; the runtime tsgam.__version__ is read from installed package metadata.

### One-time PyPI setup

Do not use PyPI release process. Instead use Eudoxys `epm` release process.

- Version is 0.0.0 for releases hidden from `epm`
- Version is 0.X.Y for development releases. Increment X for release that break the API, otherwise increment Y.
- Version is YEAR.MONTH.X for production releases.

### Prepare a release

1. Update version in pyproject.toml.
2. Install and test with the locked environment:
```
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install . pytest pylint
python3 -m pytest
pylint --fail-under 0 *.py
# optional: install credentials if necessary
pytest --durations=10
```
3. Create and push a matching tag:
```
git tag MAJOR.MINOR.NUMBER
git push origin main MAJOR.MINOR.NUMBER
```
