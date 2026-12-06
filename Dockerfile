FROM python:3.15-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install ".[server]" \
 && /opt/venv/bin/pip uninstall -y pip

FROM python:3.15-slim
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip
RUN useradd --system --uid 10001 --no-create-home drl
COPY --from=build /opt/venv /opt/venv
WORKDIR /srv
COPY --chown=drl examples ./examples
USER drl
EXPOSE 8000
CMD ["uvicorn", "examples.demo_app:app", "--host", "0.0.0.0", "--port", "8000"]
