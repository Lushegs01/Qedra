# Releases and published images

Pushing a version tag runs `.github/workflows/release.yml`: it checks that the tag matches the code's version,
runs lint, type checks and unit tests, then builds and pushes three images to GitHub Container Registry.

| Image | Contains |
|---|---|
| `ghcr.io/<owner>/qedra:<version>` | Guard gateway, REST API, scan worker, CLI jobs (retain, anchor) |
| `ghcr.io/<owner>/qedra-dashboard:<version>` | dashboard |
| `ghcr.io/<owner>/qedra-analyser:<version>` | scan sandbox (Foundry, solc, Halmos, Slither) |

Each image is also tagged `<major>.<minor>`. Nothing is tagged `latest`: a deployment names an exact version, so an
upgrade is always a deliberate change. `<owner>` is the GitHub owner in lower case (`lushegs01`).

## Cutting a release

1. Set the same version in `pyproject.toml` (`[project] version`) and `dashboard/package.json` (`version`), run
   `uv lock` and `cd dashboard && npm install --package-lock-only`, and merge that to `main`.
2. Tag the merge commit and push the tag:

```bash
git tag v0.1.0 && git push origin v0.1.0
```

3. The workflow's summary lists each image with its digest. Record the digests in the release notes; a customer who
   pins `image@sha256:...` gets exactly the bytes you tested.

The images are private by default, like the repository. To let a customer pull them, either make the packages
public (GitHub, Packages, package settings) or give the customer a GitHub account with read access and a personal
access token with `read:packages`.

## Deploying a published release (instead of building on the server)

In `deploy/.env` add:

```
QEDRA_REGISTRY=ghcr.io/lushegs01/
QEDRA_IMAGE_TAG=0.1.0
```

Log the server in once if the packages are private (the token needs only `read:packages`):

```bash
echo <token> | sudo docker login ghcr.io -u <github-user> --password-stdin
```

Then pull and start:

```bash
sudo docker compose -f deploy/compose.yml pull
```

```bash
sudo docker compose -f deploy/compose.yml up -d
```

To upgrade, change `QEDRA_IMAGE_TAG` and run the same two commands. To roll back, set the previous version and run
them again. Database schema changes are additive within a minor version; read the release notes before moving to a
new minor version.
