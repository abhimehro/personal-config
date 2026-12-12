# Multi-stage build for personal-config repository
# Optimized for shell scripting, testing, and configuration management

# Pin the image index, not an architecture-specific manifest.
# Stage 1: Builder - Install all dependencies
FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS builder

WORKDIR /workspace

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    # Shell scripting
    bash \
    zsh \
    fish \
    shellcheck \
    # Git and VCS
    git \
    # Python support
    python3 \
    python3-pip \
    python3-venv \
    pipx \
    # Network utilities
    curl \
    wget \
    net-tools \
    dnsutils \
    iputils-ping \
    # SSH support
    openssh-client \
    # Development tools
    build-essential \
    hyperfine \
    ca-certificates \
    # Utilities
    jq \
    yq \
    sudo \
    vim \
    nano \
    less \
    && rm -rf /var/lib/apt/lists/*

# Keep pip-managed tools out of Ubuntu's system Python and reject source builds.
COPY requirements.txt requirements-docker.txt ./
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --no-cache-dir --only-binary=:all: \
        -r requirements-docker.txt \
    && /opt/venv/bin/python -m pip check

# Stage 2: Runtime - Tools needed by the Compose services
FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS runtime

WORKDIR /app

# Install only runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    # Shell runtimes
    bash \
    zsh \
    fish \
    # Network utilities (for scripts)
    curl \
    wget \
    net-tools \
    dnsutils \
    iputils-ping \
    # SSH client (for remote operations)
    openssh-client \
    # Python runtime
    python3 \
    python3-pip \
    pipx \
    # System utilities
    jq \
    yq \
    sudo \
    # Tools invoked by the Compose test, lint, and benchmark services
    git \
    make \
    shellcheck \
    hyperfine \
    # Essential tools
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Both stages use the same Ubuntu base and Python ABI.
COPY --from=builder /opt/venv /opt/venv

# Copy entire project
COPY . /app/

# Create non-root user for running scripts
RUN useradd -m -s /bin/bash scriptuser

# Set proper permissions
RUN chown -R scriptuser:scriptuser /app && \
    chmod +x /app/scripts/*.sh 2>/dev/null || true && \
    chmod +x /app/tests/*.sh 2>/dev/null || true && \
    chmod +x /app/maintenance/bin/*.sh 2>/dev/null || true

# Create directories for logs and runtime data
RUN mkdir -p /app/logs /app/data /app/reports && \
    chown -R scriptuser:scriptuser /app/logs /app/data /app/reports

# Switch to non-root user
USER scriptuser

# Set environment variables
ENV PATH="/opt/venv/bin:/home/scriptuser/.local/bin:/app/scripts:/app/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    SHELL=/bin/bash

# Health check - verify basic shell functionality
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD test -x /app/scripts/network-mode-manager.sh

# Default command - interactive shell
CMD ["/bin/bash"]
