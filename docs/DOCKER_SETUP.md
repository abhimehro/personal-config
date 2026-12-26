# Docker Setup for personal-config

This repository is now containerized with Docker for reproducible development,
testing, and CI/CD workflows.

## Files Generated

- **Dockerfile** - Multi-stage build with builder and runtime stages
- **docker-compose.yml** - Orchestrates dev, test, lint, and validation services
- **.dockerignore** - Optimizes build context (excludes git, logs, caches, etc.)

## Quick Start

### Development Environment

```bash
# Start interactive development shell
docker compose run --rm dev

# Or use the service
docker compose up dev

# Run a specific script
docker compose run --rm dev bash -c "bash scripts/network-mode-manager.sh status"
```

### Run Tests

```bash
# Quick smoke tests (fast validation)
docker compose run --rm validate

# Full shell test suite
docker compose run --rm test

# Python tests only
docker compose run --rm test-python

# All tests
docker compose run --rm dev make test-all
```

### Code Quality

```bash
# Shellcheck linting (correctness checks)
docker compose run --rm lint

# Run benchmarks
docker compose run --rm benchmark

# SSH configuration tests
docker compose run --rm ssh-test
```

## Image Details

- **Base**: Ubuntu 24.04 pinned to the official multi-platform image index.
  Update the digest in both Dockerfiles together after checking that the new
  index includes `linux/amd64` and `linux/arm64`:
  `docker buildx imagetools inspect ubuntu:24.04`.
- **Tools Included**:
  - Shell: bash, zsh, fish
  - Python 3 with pytest
  - Network utilities: curl, wget, dnsutils, ssh
  - Build tools: git, jq, yq, sudo

- **Size**: ~371MB compressed
- **User**: `scriptuser` (non-root for security)

Docker installs `requirements-docker.txt` (including `requirements.txt`) into
an isolated Python virtual environment. GitHub Actions uses
`requirements-ci.txt` as constraints for its Python scanners and linters, so
each job only installs the tools it needs. Ubuntu packages installed with
`apt` still track the distribution repositories.

The GitHub Actions test job verifies the Linux x86-64 Python 3.12 wheels
against the hashes in `requirements-ci-tests.txt`. The quality jobs use the
`lint` and `radon` locks. Scheduled jobs use Python 3.13 and install only the
`yaml`, `schema`, and `http` groups they need from `requirements-ci-*.txt`.
These platform-specific hashes do not apply to the multi-architecture Docker build.

When updating `requirements.txt`, check Python 3.10 compatibility and refresh
both the test and scheduled locks. Download the matching Linux wheels with
`pip download --only-binary=:all:` on each target interpreter, compare
`pip hash` output with the PyPI release digests, and run
`python -m unittest tests.test_dependency_pins` before committing.

## Volume Mounts

- `/app` - Project source (read-write for development)
- `/app/scripts`, `/app/tests`, `/app/configs` - Optional read-only mounts
- `logs` - Persistent logs volume
- `reports` - Test/benchmark reports volume

## Environment Variables

Compose uses `personal-config:dev` by default. To use a different local image
tag, set `IMAGE_TAG` when building and running the services:

```bash
export IMAGE_TAG=my-branch
docker compose build
docker compose run --rm dev
```

Container environment defaults in `docker-compose.yml`:

- `LOG_LEVEL=INFO` (dev), `DEBUG` (test)
- `PYTHONUNBUFFERED=1`

Override with:

```bash
docker compose run --rm -e LOG_LEVEL=DEBUG dev
```

## Build & Push

### Build locally

```bash
docker build --check .
docker build -t "personal-config:${IMAGE_TAG:-dev}" .
```

### Build for multiple platforms (requires buildx)

```bash
docker buildx build -t "personal-config:${IMAGE_TAG:-dev}" --platform linux/amd64,linux/arm64 .
```

### Push to registry

```bash
docker tag "personal-config:${IMAGE_TAG:-dev}" "myregistry/personal-config:${IMAGE_TAG:-dev}"
docker push "myregistry/personal-config:${IMAGE_TAG:-dev}"
```

## Best Practices Applied

✓ **Multi-stage builds** - Separate builder and runtime stages for minimal final
image ✓ **Non-root user** - Runs as `scriptuser` for security ✓ **Layer
caching** - Dependencies installed before source copy ✓ **Health checks** -
Container health verification ✓ **Volume management** - Persistent logs and
reports ✓ **Read-only mounts** - Scripts/tests mounted as read-only where
appropriate ✓ **.dockerignore** - Reduces build context by ~80% ✓ **Environment
isolation** - Separate services for dev/test/lint workflows

## Service Reference

| Service       | Purpose                            | Command                               |
| ------------- | ---------------------------------- | ------------------------------------- |
| `dev`         | Interactive development shell      | `docker compose up dev`               |
| `test`        | Run all shell tests                | `docker compose run --rm test`        |
| `validate`    | Quick validation checks            | `docker compose run --rm validate`    |
| `lint`        | Shellcheck linting (SC2155/SC2145) | `docker compose run --rm lint`        |
| `test-python` | Python unit tests                  | `docker compose run --rm test-python` |
| `benchmark`   | Performance benchmarks             | `docker compose run --rm benchmark`   |
| `ssh-test`    | SSH configuration tests            | `docker compose run --rm ssh-test`    |

## Tips

- Use `docker compose watch` for auto-rebuild on file changes (Docker v2.20+)
- Mount `.env.local` for environment overrides:
  `docker compose -f docker-compose.yml --env-file .env.local up dev`
- View logs: `docker compose logs -f dev`
- Stop all containers: `docker compose down`
- Clean up volumes: `docker compose down -v`
